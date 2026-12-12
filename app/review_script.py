import os
import sys
import json
import re
import argparse
from openai import OpenAI
import languages
import prompt_library
import time

import script_progress as sp
from utils import apply_llm_thinking, reasoning_text, atomic_json_write, msg, msg_text
from generate_script import clean_json_string, repair_json_array, salvage_json_entries, sanitize_speakers

# A reviewed batch must keep at least this share of the original words (the
# same words, not only as many of them).
REVIEW_MIN_COVERAGE = 0.90
# Narrator text not found in the original is tolerated up to this many characters:
# the review may rephrase the actions it extracts from dialogue tags.
REVIEW_MAX_REWRITTEN_CHARS = 200

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# Batch-by-batch state of the current/last review, read by the web UI.
REVIEW_PROGRESS_PATH = os.path.join(ROOT_DIR, "review_progress.json")


def _is_section_break(text):
    """Check if text looks like a chapter heading or section title."""
    stripped = text.strip()
    # "CHAPTER ONE", "Capitolo terzo", "Chapitre II", "Kapitel 3", "Prólogo", etc.
    if re.match(r'(?i)^(' + "|".join(re.escape(w) for w in languages.HEADING_WORDS) + r')\b', stripped):
        return True
    # All-caps short text = likely a title ("A SCANDAL IN BOHEMIA", "LA CITTÀ")
    # Besides plain ASCII, accept text with accented capitals (À, È, Ù...). Scripts without
    # letter case (e.g. CJK) are still excluded because they contain no uppercase letter.
    if (stripped == stripped.upper() and len(stripped) < 80
            and (stripped.isascii() or any(c.isalpha() and c.isupper() for c in stripped))):
        return True
    return False


def merge_consecutive_narrators(entries, max_merged_length=800):
    """Merge consecutive NARRATOR entries that share the same instruct value.

    Skips merging across section/chapter breaks. Caps merged text at
    max_merged_length characters to avoid creating overly long TTS entries.
    """
    if not entries:
        return entries, 0

    merged = []
    merges = 0
    i = 0
    while i < len(entries):
        entry = entries[i]

        if entry.get("speaker") != "NARRATOR" or _is_section_break(entry.get("text", "")):
            merged.append(entry)
            i += 1
            continue

        # Start a narrator run — accumulate consecutive NARRATORs with same instruct
        combined_text = entry["text"]
        instruct = entry.get("instruct", "")
        run_count = 1
        j = i + 1

        while j < len(entries):
            next_entry = entries[j]
            if next_entry.get("speaker") != "NARRATOR":
                break
            if next_entry.get("instruct", "") != instruct:
                break
            if _is_section_break(next_entry.get("text", "")):
                break
            candidate = combined_text + " " + next_entry["text"]
            if len(candidate) > max_merged_length:
                break
            combined_text = candidate
            run_count += 1
            j += 1

        merged.append({
            "speaker": "NARRATOR",
            "text": combined_text,
            "instruct": instruct
        })
        if run_count > 1:
            merges += run_count - 1
        i = j

    return merged, merges


def review_batch(client, model_name, batch_entries, batch_num, total_batches,
                 previous_tail=None, source_context=None, max_retries=2,
                 system_prompt=None, user_prompt_template=None,
                 max_tokens=8000, temperature=0.4, top_p=0.8, top_k=20,
                 min_p=0, presence_penalty=0.0, banned_tokens=None, language=None):
    """Send a batch of script entries through the LLM for review and correction.

    ``language`` is the book language: it picks the default prompts and the
    language of the context labels.
    """
    if not system_prompt or not user_prompt_template:
        default_sys, default_usr = prompt_library.load("review_prompts.txt", language)
        system_prompt = system_prompt or default_sys
        user_prompt_template = user_prompt_template or default_usr
    sys_prompt = system_prompt
    usr_template = user_prompt_template
    labels = languages.labels(language, "review")

    # Build context
    context_parts = []
    context_parts.append(labels["batch"].format(n=batch_num, total=total_batches))

    if previous_tail:
        context_parts.append(labels["previous_tail"])
        for entry in previous_tail:
            context_parts.append(json.dumps(entry, ensure_ascii=False))

    # Optional extra context (e.g. source snippet or surrounding entries)
    if source_context:
        context_parts.append(labels["extra"].format(context=source_context))

    context = "\n".join(context_parts)
    batch_json = json.dumps(batch_entries, indent=2, ensure_ascii=False)
    user_prompt = usr_template.format(context=context, batch=batch_json)

    for attempt in range(max_retries + 1):
        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=temperature,
                top_p=top_p,
                presence_penalty=presence_penalty,
                max_tokens=max_tokens,
                extra_body={
                    k: v for k, v in {
                        "top_k": top_k,
                        "min_p": min_p,
                        "banned_tokens": banned_tokens if banned_tokens else None,
                    }.items() if v is not None
                }
            )

            choice = response.choices[0]
            text = (choice.message.content or "").strip()
            reasoning = reasoning_text(choice.message)
            finish_reason = choice.finish_reason
            usage = getattr(response, 'usage', None)

            # Log raw response
            log_dir = os.path.join(os.path.dirname(__file__), "..", "logs")
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, "review_responses.log")
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"\n{'='*80}\n")
                lf.write(f"BATCH {batch_num}/{total_batches} | attempt {attempt + 1} | finish_reason={finish_reason}\n")
                if usage:
                    lf.write(f"tokens: prompt={getattr(usage, 'prompt_tokens', '?')} completion={getattr(usage, 'completion_tokens', '?')}\n")
                if reasoning:
                    lf.write(f"hidden reasoning: {len(reasoning)} chars\n")
                lf.write(f"{'─'*80}\n")
                lf.write(text)
                lf.write(f"\n{'='*80}\n")

            print(f"  finish_reason={finish_reason}", end="")
            if usage:
                print(f" | tokens: prompt={getattr(usage, 'prompt_tokens', '?')} completion={getattr(usage, 'completion_tokens', '?')}", end="")
            print()

            if finish_reason == "length":
                print(f"  WARNING: Response was truncated (hit max_tokens={max_tokens}). Consider increasing max_tokens or reducing batch size.")

        except Exception as e:
            print(f"Error calling LLM API (attempt {attempt + 1}): {e}")
            if attempt < max_retries:
                continue
            return None

        # Clean and parse JSON response
        json_text = clean_json_string(text)

        if not json_text:
            print(f"Warning: Could not find JSON array in batch {batch_num} response (attempt {attempt + 1})")
            if attempt < max_retries:
                print("Retrying...")
                continue
            print(f"Response preview: {text[:300]}...")
            return None

        entries = repair_json_array(json_text)

        if entries and len(entries) > 0:
            if attempt > 0:
                print(f"  Succeeded on retry {attempt + 1}")
            return entries

        print(f"Warning: Could not parse batch {batch_num} response as JSON (attempt {attempt + 1})")

        if attempt < max_retries:
            print("Retrying...")

        # Last resort
        salvaged = salvage_json_entries(json_text)
        if salvaged:
            print(f"Regex-salvaged {len(salvaged)} entries from malformed response")
            return salvaged

    return None


def normalize_text(text):
    """Normalize text for comparison: lowercase, collapse whitespace, strip punctuation."""
    text = text.lower()
    text = re.sub(r'[^\w\s]', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def check_text_loss(original_entries, corrected_entries, threshold=0.95, upper_bound=None):
    """Check if corrected entries lost or gained significant text.

    Returns (passed, original_text, corrected_text, ratio).
    passed is True if the corrected word count ratio falls within
    [threshold, upper_bound]. If upper_bound is None, it defaults to
    1.0 + (1.0 - threshold), i.e. symmetric around 1.0.
    """
    orig_words = []
    for e in original_entries:
        orig_words.extend(normalize_text(e.get("text", "")).split())

    corr_words = []
    for e in corrected_entries:
        corr_words.extend(normalize_text(e.get("text", "")).split())

    if not orig_words:
        return True, "", "", 1.0

    orig_joined = " ".join(orig_words)
    corr_joined = " ".join(corr_words)

    ratio = len(corr_words) / len(orig_words) if orig_words else 1.0

    if upper_bound is None:
        upper_bound = 1.0 + (1.0 - threshold)
    passed = threshold <= ratio <= upper_bound
    return passed, orig_joined, corr_joined, ratio


def load_book_text(root):
    """Lower-cased text of the book the script comes from, or None.

    Used to tell real characters from invented speaker names. Taken from the
    file loaded in the Script tab (state.json), else from script_progress.json.
    """
    try:
        with open(os.path.join(root, "state.json"), "r", encoding="utf-8") as f:
            path = json.load(f).get("input_file_path") or ""
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return f.read().lower()
    except (OSError, ValueError):
        pass
    progress = sp.load_progress(sp.progress_path(root))
    if progress:
        return "\n\n".join(ch.get("source_text", "") for ch in progress["chunks"]).lower()
    return None


def validate_batch(original, corrected, book_text_lower):
    """Apply the checks of script generation to a reviewed batch.

    Gives invented or generic speakers to NARRATOR, then refuses the batch when
    entries are malformed, original words are missing or the narrator text was
    rewritten. Returns (reason or None, replaced labels, coverage, narration
    changed share); the reason is a translatable message (utils.msg).
    """
    for e in corrected:
        if not isinstance(e, dict) or not str(e.get("text", "")).strip():
            return msg("An entry has no text"), {}, None, None
        e["speaker"] = str(e.get("speaker") or "NARRATOR").strip() or "NARRATOR"
        e["instruct"] = e.get("instruct") or "Neutral, even narration."
    replaced = sanitize_speakers(corrected, book_text_lower)
    original_text = "\n\n".join(str(e.get("text", "")) for e in original)
    coverage, _ = sp.analyze_coverage(original_text, corrected)
    changed_share, _ = sp.analyze_narration(original_text, corrected)
    if coverage < REVIEW_MIN_COVERAGE:
        return (msg("Only {pct}% of the original words are still there", pct=round(coverage * 100)),
                replaced, coverage, changed_share)
    narrator_chars = sum(len(str(e.get("text", ""))) for e in corrected if e["speaker"] == "NARRATOR")
    if changed_share > sp.NARRATION_CHANGED_THRESHOLD and changed_share * narrator_chars > REVIEW_MAX_REWRITTEN_CHARS:
        return (msg("Narration rewritten: {pct}% of the narrator text does not match the original "
                    "(person or words changed)", pct=round(changed_share * 100)),
                replaced, coverage, changed_share)
    return None, replaced, coverage, changed_share


class ReviewProgress:
    """review_progress.json: one record per batch, saved after every batch.

    Batch status: pending, done (corrections accepted), kept (the answer was
    refused by the checks, original entries kept), failed (no usable answer
    from the LLM, original entries kept).
    """

    def __init__(self, batches, mode, window):
        now = time.time()
        self.data = {
            "status": "running", "mode": mode, "context_window": window,
            "started_at": now, "updated_at": now,
            "entries_in": sum(len(b) for b in batches), "entries_out": None,
            "batches": [{"index": i, "status": "pending", "entries_in": len(b)} for i, b in enumerate(batches, 1)],
        }
        self.save()

    def save(self):
        self.data["updated_at"] = time.time()
        try:
            atomic_json_write(self.data, REVIEW_PROGRESS_PATH)
        except OSError as e:
            print(f"  (could not save review progress: {e})")

    def record(self, index, status, **fields):
        batch = self.data["batches"][index - 1]
        batch.update(status=status, **fields)
        self.save()

    def finish(self, status, entries_out=None):
        self.data["status"] = status
        self.data["entries_out"] = entries_out
        self.save()


def review_one_batch(batch_index, batch, corrected, book_text_lower, total_stats, progress, upper_bound):
    """Check one reviewed batch, update the stats and the progress file.

    Returns the entries to keep: the corrected ones, or the original batch when
    the LLM gave no usable answer or the answer failed a check.
    """
    if corrected is None:
        print(f"  FAILED — keeping original entries for batch {batch_index}")
        total_stats["batches_failed"] += 1
        progress.record(batch_index, "failed", reason=msg("No usable answer from the LLM"), entries_out=len(batch))
        return batch

    passed, orig_text, corr_text, ratio = check_text_loss(batch, corrected, threshold=0.95, upper_bound=upper_bound)
    if not passed:
        print(f"  WARNING: Text length mismatch (loss or gain)! Word ratio: {ratio:.2f} "
              f"(acceptable range: 0.95-{upper_bound:.2f})")
        print(f"  Original words: {len(orig_text.split())}, Corrected words: {len(corr_text.split())}")
        print(f"  Keeping original entries for batch {batch_index} to prevent data corruption.")
        total_stats["batches_failed"] += 1
        progress.record(batch_index, "kept", entries_out=len(batch), word_ratio=round(ratio, 3),
                        reason=msg("Text length changed too much: {pct}% of the original words",
                                   pct=round(ratio * 100)))
        return batch

    # Same checks as script generation (speakers, missing words, rewritten narration)
    problem, replaced, coverage, narration_changed = validate_batch(batch, corrected, book_text_lower)
    if problem:
        print(f"  WARNING: {msg_text(problem)}. Keeping original entries for batch {batch_index}.")
        total_stats["batches_failed"] += 1
        progress.record(batch_index, "kept", entries_out=len(batch), reason=problem, coverage=coverage,
                        narration_changed=narration_changed, word_ratio=round(ratio, 3))
        return batch
    report_replaced(replaced)

    stats = diff_entries(batch, corrected)
    entry_diff = len(corrected) - len(batch)
    if entry_diff > 0:
        total_stats["entries_added"] += entry_diff
    elif entry_diff < 0:
        total_stats["entries_removed"] += abs(entry_diff)
    total_stats["text_changed"] += stats["text_changed"]
    total_stats["speaker_changed"] += stats["speaker_changed"]
    total_stats["instruct_changed"] += stats["instruct_changed"]

    changes = stats["text_changed"] + stats["speaker_changed"] + stats["instruct_changed"]
    if changes > 0 or entry_diff != 0:
        print(f"  Changes: {stats['text_changed']} text, {stats['speaker_changed']} speaker, "
              f"{stats['instruct_changed']} instruct", end="")
        if entry_diff > 0:
            print(f", +{entry_diff} entries (splits)")
        elif entry_diff < 0:
            print(f", {entry_diff} entries (merges)")
        else:
            print()
    else:
        print("  No changes")
    progress.record(batch_index, "done", entries_out=len(corrected), coverage=coverage,
                    narration_changed=narration_changed, word_ratio=round(ratio, 3),
                    text_changed=stats["text_changed"], speaker_changed=stats["speaker_changed"],
                    instruct_changed=stats["instruct_changed"], replaced=replaced)
    return corrected


def report_replaced(replaced):
    if replaced:
        print("  Speakers that are not characters of the book, given to NARRATOR: "
              + ", ".join(f"{k} ({v})" for k, v in replaced.items()))


def diff_entries(original, corrected):
    """Compare original and corrected entries, return a summary dict."""
    stats = {
        "text_changed": 0,
        "speaker_changed": 0,
        "instruct_changed": 0,
        "entries_original": len(original),
        "entries_corrected": len(corrected),
    }

    # Compare entry-by-entry up to the shorter length
    compare_len = min(len(original), len(corrected))
    for i in range(compare_len):
        orig = original[i]
        corr = corrected[i]
        if orig.get("text") != corr.get("text"):
            stats["text_changed"] += 1
        if orig.get("speaker") != corr.get("speaker"):
            stats["speaker_changed"] += 1
        if orig.get("instruct") != corr.get("instruct"):
            stats["instruct_changed"] += 1

    return stats


def main():
    parser = argparse.ArgumentParser(description="Review and fix annotated audiobook script")
    parser.add_argument("--source", help="Path to original source text for comparison (mode 2, not yet implemented)")
    parser.add_argument("--context-window", type=int, default=0,
                        help="If > 0, review each entry with +/- N neighboring entries for better segmentation and speaker fixes")
    args = parser.parse_args()

    # Locate annotated_script.json
    script_path = os.path.join(os.path.dirname(__file__), "..", "annotated_script.json")
    if not os.path.exists(script_path):
        print("Error: annotated_script.json not found. Generate a script first.")
        sys.exit(1)

    with open(script_path, "r", encoding="utf-8") as f:
        entries = json.load(f)

    print(f"Loaded {len(entries)} script entries for review")

    # Load source text if provided (mode 2 prep)
    source_text = None
    if args.source:
        if os.path.exists(args.source):
            with open(args.source, "r", encoding="utf-8") as f:
                source_text = f.read()
            print(f"Loaded source text: {len(source_text)} chars")
        else:
            print(f"Warning: Source file not found: {args.source}")

    # Load config
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    config = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception as e:
            print(f"Warning: Failed to load config.json: {e}")
    else:
        print("Warning: config.json not found. Using defaults.")

    llm_config = config.get("llm", {})
    base_url = llm_config.get("base_url", "http://localhost:11434/v1")
    api_key = llm_config.get("api_key", "local")
    model_name = llm_config.get("model_name", "local-model")

    # The user's own review prompts, or the defaults of the book language
    language = languages.book_language(config)
    review_sys = prompt_library.resolve(config, "review_system_prompt")
    review_usr = prompt_library.resolve(config, "review_user_prompt")
    review_labels = languages.labels(language, "review")

    generation_config = config.get("generation", {})
    batch_size = generation_config.get("review_batch_size", 25)
    max_tokens = generation_config.get("max_tokens", 8000)
    temperature = generation_config.get("temperature", 0.4)
    top_p = generation_config.get("top_p", 0.8)
    top_k = generation_config.get("top_k", 20)
    min_p = generation_config.get("min_p", 0)
    presence_penalty = generation_config.get("presence_penalty", 0.0)
    banned_tokens = generation_config.get("banned_tokens", [])
    llm_thinking = bool(generation_config.get("llm_thinking", False))

    print(f"Connecting to: {base_url}")
    print(f"Using model: {model_name}")
    print(f"Batch size: {batch_size} entries, Max tokens: {max_tokens}")
    if banned_tokens:
        print(f"Banned tokens: {banned_tokens}")

    client = apply_llm_thinking(OpenAI(base_url=base_url, api_key=api_key), llm_thinking)
    print(f"LLM thinking: {'on' if llm_thinking else 'off'}")

    book_text_lower = load_book_text(os.path.join(os.path.dirname(__file__), ".."))
    if book_text_lower is None:
        print("Book text not found: only generic speaker labels (ME, PROTAGONIST...) will be checked")

    all_corrected = []
    total_stats = {
        "text_changed": 0,
        "speaker_changed": 0,
        "instruct_changed": 0,
        "entries_added": 0,
        "entries_removed": 0,
        "batches_failed": 0,
    }

    batches = [entries[i:i + batch_size] for i in range(0, len(entries), batch_size)]
    total_batches = max(1, len(batches))
    contextual = bool(args.context_window and args.context_window > 0)
    window = max(1, args.context_window) if contextual else 0
    progress = ReviewProgress(batches, "contextual" if contextual else "standard", window)
    if contextual:
        print(f"Contextual review mode enabled: batching ~{batch_size} entries per LLM call with +/-{window} neighbors")
    else:
        print(f"Split into {total_batches} batches of ~{batch_size} entries")

    previous_tail = None
    try:
        for batch_index, batch in enumerate(batches, 1):
            start = (batch_index - 1) * batch_size
            end = start + len(batch)
            print(f"\nReviewing batch {batch_index}/{total_batches} ({len(batch)} entries)...")

            source_context = None
            if contextual:
                before = entries[max(0, start - window):start]
                after = entries[end:min(len(entries), end + window)]
                contextual_lines = [review_labels["intro"], review_labels["target"], review_labels["only_target"]]
                if before:
                    contextual_lines.append(review_labels["before"])
                    contextual_lines.extend(json.dumps(e, ensure_ascii=False) for e in before)
                if after:
                    contextual_lines.append(review_labels["after"])
                    contextual_lines.extend(json.dumps(e, ensure_ascii=False) for e in after)
                source_context = "\n".join(contextual_lines)

            corrected = review_batch(
                client, model_name, batch, batch_index, total_batches,
                # contextual mode uses the explicit before/after window instead
                previous_tail=None if contextual else previous_tail,
                source_context=source_context,
                system_prompt=review_sys,
                user_prompt_template=review_usr,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                min_p=min_p,
                presence_penalty=presence_penalty,
                banned_tokens=banned_tokens,
                language=language,
            )
            kept = review_one_batch(batch_index, batch, corrected, book_text_lower, total_stats, progress,
                                    upper_bound=1.15 if contextual else 1.05)
            all_corrected.extend(kept)
            previous_tail = kept[-2:] if len(kept) >= 2 else kept
    except BaseException:
        progress.finish("interrupted")
        raise

    # Post-processing: merge consecutive NARRATOR entries with same instruct
    merge_narrators_enabled = generation_config.get("merge_narrators", False)
    narrator_merges = 0
    if merge_narrators_enabled:
        pre_merge_count = len(all_corrected)
        all_corrected, narrator_merges = merge_consecutive_narrators(all_corrected, max_merged_length=800)
        if narrator_merges > 0:
            print(f"\nPost-processing: merged {narrator_merges} consecutive narrator entries "
                  f"({pre_merge_count} -> {len(all_corrected)} entries)")
    else:
        print("\nNarrator merging: disabled (enable in Setup > Advanced)")

    # Write corrected script
    with open(script_path, "w", encoding="utf-8") as f:
        json.dump(all_corrected, f, indent=2, ensure_ascii=False)

    # Delete chunks.json so editor regenerates
    chunks_path = os.path.join(os.path.dirname(__file__), "..", "chunks.json")
    if os.path.exists(chunks_path):
        os.remove(chunks_path)
        print("Cleared old chunks.json")

    # Final summary
    total_changes = (total_stats["text_changed"] + total_stats["speaker_changed"] +
                     total_stats["instruct_changed"] + total_stats["entries_added"] +
                     total_stats["entries_removed"] + narrator_merges)

    print(f"\n{'='*60}")
    print(f"Review complete: {len(entries)} -> {len(all_corrected)} entries")
    print(f"  Text changed:    {total_stats['text_changed']}")
    print(f"  Speaker changed: {total_stats['speaker_changed']}")
    print(f"  Instruct changed:{total_stats['instruct_changed']}")
    print(f"  Entries added:   {total_stats['entries_added']}")
    print(f"  Entries removed: {total_stats['entries_removed']}")
    print(f"  Narrators merged:{narrator_merges}")
    if total_stats["batches_failed"] > 0:
        print(f"  Batches failed:  {total_stats['batches_failed']}")
    print(f"  Total changes:   {total_changes}")
    print(f"{'='*60}")

    if total_changes == 0:
        print("No issues found -- script looks clean.")
    else:
        print(f"Fixed {total_changes} issues across {total_batches} batches.")

    print(f"Output saved to: {script_path}")
    progress.finish("completed", entries_out=len(all_corrected))
    print("Task review completed successfully.")


if __name__ == "__main__":
    main()
