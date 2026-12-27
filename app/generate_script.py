import os
import sys
import json
import re
import argparse
import signal
import time
from openai import OpenAI
import languages
import prompt_library
import script_name
import script_progress as sp
from paths import DATA_DIR
from speakers import normalize_entries, speaker_name
from utils import append_log, apply_llm_thinking, atomic_json_write, config_path as settings_path, loads_llm_json, reasoning_text, msg, msg_text

PROGRESS_PATH = sp.progress_path(DATA_DIR)

# Stop the run (keeping everything generated so far) after this many chunks in
# a row fail because the LLM API cannot be reached.
MAX_CONSECUTIVE_API_FAILURES = 3
# Wait before retrying a chunk after an API error (seconds, per attempt).
API_RETRY_DELAYS = (3, 10)

# Cap for single-speaker mode: entries at this size pass through
# group_into_chunks (MAX_CHUNK_CHARS=500) as-is without further splitting.
SINGLE_SPEAKER_MAX_CHARS = 500

def clean_json_string(text):
    """Clean and extract valid JSON array from LLM response."""
    # Remove thinking tags (various formats used by different models)
    # GLM, DeepSeek, Qwen, etc. use different thinking tag formats
    text = re.sub(r'<think>[\s\S]*?</think>', '', text)
    text = re.sub(r'<thinking>[\s\S]*?</thinking>', '', text)
    text = re.sub(r'<reflection>[\s\S]*?</reflection>', '', text)
    text = re.sub(r'<reasoning>[\s\S]*?</reasoning>', '', text)
    # Handle unclosed thinking tags (model started thinking but didn't close)
    text = re.sub(r'<think>[\s\S]*$', '', text)
    text = re.sub(r'<thinking>[\s\S]*$', '', text)

    # Remove markdown code blocks
    if "```" in text:
        # Find content between ```json and ``` or just ``` and ```
        match = re.search(r'```(?:json)?\s*([\s\S]*?)```', text)
        if match:
            text = match.group(1).strip()

    # Find the JSON array - match from first [ to its closing ]
    # Use a bracket counter to find the correct closing bracket
    start = text.find('[')
    if start == -1:
        return None

    bracket_count = 0
    end = -1
    in_string = False
    escape_next = False

    for i, char in enumerate(text[start:], start):
        if escape_next:
            escape_next = False
            continue
        if char == '\\':
            escape_next = True
            continue
        if char == '"' and not escape_next:
            in_string = not in_string
            continue
        if in_string:
            continue
        if char == '[':
            bracket_count += 1
        elif char == ']':
            bracket_count -= 1
            if bracket_count == 0:
                end = i + 1
                break

    if end == -1:
        # No closing bracket found, try to salvage
        last_complete = text.rfind('},')
        if last_complete > start:
            return text[start:last_complete+1] + ']'
        return None

    json_text = text[start:end]

    # Clean control characters inside strings (common LLM issue)
    # Replace literal newlines/tabs inside JSON strings with escaped versions
    def fix_control_chars(match):
        s = match.group(0)
        # Replace unescaped control characters
        s = s.replace('\n', '\\n')
        s = s.replace('\r', '\\r')
        s = s.replace('\t', '\\t')
        return s

    # Fix control characters inside string values
    json_text = re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"', fix_control_chars, json_text)

    return json_text


def repair_json_array(json_text):
    """Attempt to repair common JSON array issues from LLM output."""
    if not json_text:
        return None

    def _filter_entries(lst):
        """Keep only dict entries; LLMs sometimes emit bare strings in the array."""
        filtered = [e for e in lst if isinstance(e, dict)]
        if len(filtered) < len(lst):
            print(f"  Warning: Dropped {len(lst) - len(filtered)} non-object entries from LLM JSON array")
        return filtered if filtered else None

    # Try parsing as-is first
    try:
        result = loads_llm_json(json_text)
        if isinstance(result, list):
            return _filter_entries(result)
    except json.JSONDecodeError:
        pass

    # Fix 1: Add missing commas between objects (}\s*{" -> },\n{")
    fixed = re.sub(r'\}\s*\{', '},\n{', json_text)
    try:
        result = loads_llm_json(fixed)
        if isinstance(result, list):
            return _filter_entries(result)
    except json.JSONDecodeError:
        pass

    # Fix 2: Remove trailing commas before ]
    fixed = re.sub(r',\s*\]', ']', fixed)
    try:
        result = loads_llm_json(fixed)
        if isinstance(result, list):
            return _filter_entries(result)
    except json.JSONDecodeError:
        pass

    # Fix 3: Try to extract individual entries and rebuild
    entries = []
    # Match individual JSON objects
    pattern = r'\{\s*"speaker"\s*:\s*"[^"]*"\s*,\s*"text"\s*:\s*"(?:[^"\\]|\\.)*"\s*,\s*"instruct"\s*:\s*"(?:[^"\\]|\\.)*"\s*\}'
    matches = re.findall(pattern, json_text, re.DOTALL)

    for match in matches:
        try:
            entry = loads_llm_json(match)
            entries.append(entry)
        except json.JSONDecodeError:
            continue

    if entries:
        return entries

    # Fix 4: Last resort - find last complete entry and truncate
    last_complete = json_text.rfind('},')
    if last_complete > 0:
        try:
            truncated = json_text[:last_complete+1] + ']'
            # Ensure it starts with [
            if not truncated.strip().startswith('['):
                truncated = '[' + truncated
            result = loads_llm_json(truncated)
            if isinstance(result, list):
                return _filter_entries(result)
        except json.JSONDecodeError:
            pass

    return None

def salvage_json_entries(json_text):
    """Last resort: extract individual valid entries with regex."""
    entries = []
    # Match individual JSON objects with speaker, text, instruct fields
    pattern = r'\{\s*"speaker"\s*:\s*"([^"]*)"\s*,\s*"text"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"instruct"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
    matches = re.finditer(pattern, json_text, re.DOTALL)

    for match in matches:
        try:
            entry = {
                "speaker": match.group(1),
                "text": match.group(2).replace('\\"', '"').replace('\\n', '\n'),
                "instruct": match.group(3).replace('\\"', '"').replace('\\n', '\n')
            }
            entries.append(entry)
        except Exception:
            continue

    return entries if entries else None


def fix_mojibake(text):
    """Fix common mojibake characters resulting from CP1252-as-UTF8."""
    # Written as codes: the characters look like plain quotes and are easily mixed up
    replacements = {
        '\u00e2\u20ac\u2122': "'",       # Right single quote, apostrophe
        '\u00e2\u20ac\u02dc': "'",       # Left single quote
        '\u00e2\u20ac\u0153': '"',       # Left double quote
        '\u00e2\u20ac\x9d': '"',         # Right double quote
        '\u00e2\u20ac?': '"',            # Sometimes ? if undefined
        '\u00e2\u20ac\u201d': '\u2014',  # Em dash
        '\u00e2\u20ac\u201c': '\u2013',  # En dash
        '\u00e2\u20ac"': '\u2013',       # Dash whose last character became a plain quote
        '\u00e2\u20ac\u00a6': '\u2026',  # Ellipsis
    }

    for bad, good in replacements.items():
        text = text.replace(bad, good)

    return text

def split_into_chunks(text, max_size=3000):
    """Split text into chunks at paragraph/sentence boundaries."""
    paragraphs = re.split(r'\n\s*\n', text)

    chunks = []
    current_chunk = ""

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        if len(current_chunk) + len(para) + 2 > max_size:
            if current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = ""

            if len(para) > max_size:
                sentences = re.split(r'(?<=[.!?])\s+', para)
                for sentence in sentences:
                    if len(current_chunk) + len(sentence) + 1 > max_size:
                        if current_chunk:
                            chunks.append(current_chunk.strip())
                        current_chunk = sentence
                    else:
                        current_chunk += " " + sentence if current_chunk else sentence
            else:
                current_chunk = para
        else:
            current_chunk += "\n\n" + para if current_chunk else para

    if current_chunk:
        chunks.append(current_chunk.strip())

    return chunks

# Labels that never name a character: first-person stand-ins and generic roles.
UNNAMED_SPEAKERS = frozenset(languages.PLACEHOLDER_SPEAKERS) | {
    "ME", "IO", "I", "MYSELF", "MOI", "JE", "YO", "ICH", "NARRATORE", "NARRATEUR", "NARRADOR",
    "ERZÄHLER", "UNKNOWN", "SCONOSCIUTO", "INCONNU", "DESCONOCIDO", "UNBEKANNT", "?",
}


def sanitize_speakers(entries, book_text_lower):
    """Names in capitals, and to NARRATOR the lines whose speaker is not a real character of the book.

    A label is replaced when it is a generic or first-person stand-in ("ME",
    "PROTAGONIST"...) or when none of the words of the name appear anywhere in
    the book: the LLM made it up or copied it from the prompt examples (MARCO).
    Better a line read by the narrator than a line with the wrong voice.
    With ``book_text_lower`` None (book text not available) only the generic
    labels are replaced. Returns {replaced label: number of lines}.
    """
    replaced = {}
    verdicts = {}
    for e in entries:
        name = speaker_name(e.get("speaker"))
        if name:
            e["speaker"] = name
        if not name or name.upper() == "NARRATOR":
            continue
        if name not in verdicts:
            upper = name.upper()
            if upper in UNNAMED_SPEAKERS:
                verdicts[name] = False
            else:
                words = [w for w in re.findall(r"[^\W\d_]{3,}", name.lower())
                         if w not in languages.NAME_STOPWORDS]
                verdicts[name] = book_text_lower is None or not words or any(
                    re.search(r"\b" + re.escape(w) + r"\b", book_text_lower) for w in words)
        if not verdicts[name]:
            replaced[name] = replaced.get(name, 0) + 1
            e["speaker"] = "NARRATOR"
            e["instruct"] = "Neutral, even narration."
    return replaced


def process_chunk(client, model_name, chunk, chunk_num, total_chunks, previous_entries=None, max_retries=2, system_prompt=None, user_prompt_template=None, max_tokens=4096, temperature=0.6, top_p=0.8, top_k=0, min_p=0, presence_penalty=0.0, banned_tokens=None, info=None, claude=None, language=None):
    """Process a text chunk and return JSON script entries.

    If ``info`` is a dict it is filled with details about the outcome:
    error (message), error_type ("api" | "parse"), finish_reason, salvaged.

    With ``claude`` (dict with "client" and "cfg", see claude_backend) the
    chunk goes to the Claude API instead of the OpenAI-compatible ``client``.

    ``language`` is the book language: it picks the default prompts and the
    language of the context labels added before the chunk.
    """
    if info is None:
        info = {}
    # Use provided prompts or fall back to the defaults of the book language
    if not system_prompt or not user_prompt_template:
        default_sys, default_usr = prompt_library.load("default_prompts.txt", language)
        system_prompt = system_prompt or default_sys
        user_prompt_template = user_prompt_template or default_usr
    sys_prompt = system_prompt
    usr_template = user_prompt_template
    labels = languages.labels(language, "context")

    context_parts = []

    if chunk_num == 1:
        context_parts.append(labels["start"])
    elif chunk_num == total_chunks:
        context_parts.append(labels["end"])
    else:
        context_parts.append(labels["part"].format(n=chunk_num, total=total_chunks))

    if previous_entries and len(previous_entries) > 0:
        # Build character roster for name consistency across chunks
        characters_seen = sorted(set(
            entry.get("speaker", "") for entry in previous_entries
            if entry.get("speaker", "") and entry.get("speaker", "") != "NARRATOR"
        ))
        if characters_seen:
            context_parts.append(labels["characters"].format(names=', '.join(characters_seen)))

        # Include last few entries so the model can maintain style and tone continuity
        tail = previous_entries[-3:]
        context_parts.append(labels["previous"])
        for entry in tail:
            context_parts.append(json.dumps(entry, ensure_ascii=False))

    context = "\n".join(context_parts)
    user_prompt = usr_template.format(context=context, chunk=chunk)

    for attempt in range(max_retries + 1):
        try:
            refusal = ""
            if claude is not None:
                import claude_backend
                res = claude_backend.generate_chunk(claude["client"], claude["cfg"], sys_prompt, user_prompt)
                text = res["text"].strip()
                reasoning = ""
                finish_reason = res["finish_reason"]
                refusal = res["refusal"]
                usage_str = res["usage"]
                if res["cost"] is not None:
                    claude["spent"] = claude.get("spent", 0.0) + res["cost"]
                    usage_str += f" | cost ${res['cost']:.4f} (run total ${claude['spent']:.2f})"
                if res["model"] != claude["cfg"]["model"]:
                    usage_str += f" | answered by {res['model']}"
            else:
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
                            "top_k": top_k if top_k else None,
                            "min_p": min_p if min_p else None,
                            "banned_tokens": banned_tokens if banned_tokens else None,
                        }.items() if v is not None
                    }
                )

                choice = response.choices[0]
                text = (choice.message.content or "").strip()
                reasoning = reasoning_text(choice.message)
                finish_reason = choice.finish_reason
                usage = getattr(response, 'usage', None)
                usage_str = (f"prompt={getattr(usage, 'prompt_tokens', '?')} "
                             f"completion={getattr(usage, 'completion_tokens', '?')}") if usage else ""

            # Log raw response for debugging
            log = [f"CHUNK {chunk_num}/{total_chunks} | attempt {attempt + 1} | finish_reason={finish_reason}"]
            if usage_str:
                log.append(f"tokens: {usage_str}")
            if reasoning:
                log.append(f"hidden reasoning: {len(reasoning)} characters")
            append_log(os.path.join(DATA_DIR, "logs", "llm_responses.log"),
                       "\n".join(["", "=" * 80, *log, "─" * 80, text, "=" * 80, ""]))

            info["finish_reason"] = finish_reason
            print(f"  finish_reason={finish_reason}", end="")
            if usage_str:
                print(f" | tokens: {usage_str}", end="")
            print()

            if finish_reason == "refusal":
                # Fallback models already ran server-side: retrying would only repeat the refusal.
                print(f"  Claude refused chunk {chunk_num}: {refusal}")
                info["error"] = msg("Claude refused the chunk (category: {category})", category=refusal)
                info["error_type"] = "parse"
                return []

            if finish_reason == "length":
                if reasoning and not text:
                    print(f"  WARNING: the model spent all {max_tokens} tokens reasoning without answering. Turn off LLM thinking in Setup.")
                else:
                    print(f"  WARNING: response truncated (max_tokens={max_tokens} reached). Consider raising 'Max tokens'.")

        except Exception as e:
            print(f"LLM call failed (attempt {attempt + 1}): {e}")
            info["error"] = msg("LLM connection error: {error}", error=str(e))
            info["error_type"] = "api"
            if attempt < max_retries:
                delay = API_RETRY_DELAYS[min(attempt, len(API_RETRY_DELAYS) - 1)]
                print(f"  Retrying in {delay} seconds...")
                time.sleep(delay)
                continue
            return []

        # Clean and extract JSON from response
        json_text = clean_json_string(text)

        if not json_text:
            print(f"Warning: no JSON array in the response for chunk {chunk_num} (attempt {attempt + 1})")
            info["error"] = msg("The LLM response contains no JSON")
            info["error_type"] = "parse"
            if attempt < max_retries:
                print("Retrying...")
                continue
            print(f"Response preview: {text[:300]}...")
            return []

        # Try to parse, with repair attempts
        entries = repair_json_array(json_text)

        if entries and len(entries) > 0:
            if attempt > 0:
                print(f"  Succeeded on attempt {attempt + 1}")
            info.pop("error", None)
            info.pop("error_type", None)
            return entries

        # If repair failed, show warning
        print(f"Warning: could not parse the response for chunk {chunk_num} as JSON (attempt {attempt + 1})")
        print(f"JSON preview: {json_text[:300]}...")
        info["error"] = msg("Invalid JSON in the LLM response")
        info["error_type"] = "parse"

        if attempt < max_retries:
            print("Retrying...")

        # Last resort: extract individual valid entries with regex
        salvaged_entries = salvage_json_entries(json_text)
        if salvaged_entries:
            print(f"Salvaged {len(salvaged_entries)} entries from the invalid response")
            info["salvaged"] = True
            info.pop("error", None)
            info.pop("error_type", None)
            return salvaged_entries

    return []

def _write_script_output(all_entries, book_path):
    """Write annotated_script.json, the script of this book, and clear stale chunks.json."""
    normalize_entries(all_entries)
    output_path = os.path.join(DATA_DIR, "annotated_script.json")
    atomic_json_write(all_entries, output_path)
    script_name.remember(DATA_DIR, script_name.of_book(book_path))

    chunks_path = os.path.join(DATA_DIR, "chunks.json")
    if os.path.exists(chunks_path):
        os.remove(chunks_path)
        print("Removed the old chunks.json (the audio editor will start from the new script)")

    speakers = set(entry.get("speaker") or entry.get("type") or "UNKNOWN" for entry in all_entries)
    print(f"\nGenerated {len(all_entries)} entries")
    print(f"Speakers found: {', '.join(sorted(speakers))}")
    print(f"Script saved to: {output_path}")


def run_single_speaker(book_content, speaker_name, instruct, book_path):
    """Bypass the LLM and emit one entry per text segment, all attributed
    to a single speaker. Used for first-person memoirs, non-fiction, etc.,
    where character detection is unnecessary."""
    segments = split_into_chunks(book_content, max_size=SINGLE_SPEAKER_MAX_CHARS)
    print(f"Split into {len(segments)} narration segments")

    entries = [
        {"speaker": speaker_name, "text": segment, "instruct": instruct}
        for segment in segments
    ]

    if not entries:
        print("Error: no entries generated (is the text empty?)")
        sys.exit(1)

    _write_script_output(entries, book_path)


def _load_config():
    config_path = settings_path()
    if not os.path.exists(config_path):
        print("Warning: config.json not found, using default settings.")
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Warning: could not read config.json: {e}")
        return {}


def _parse_chunk_list(value, total):
    """Parse "3,5,8-10" into a sorted list of valid 1-based chunk indices."""
    indices = set()
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            indices.update(range(int(a), int(b) + 1))
        else:
            indices.add(int(part))
    bad = [i for i in indices if i < 1 or i > total]
    if bad:
        raise ValueError(f"no such chunks: {bad} (the book has {total} chunks)")
    return sorted(indices)


def _print_report(progress):
    c = sp.counts(progress)
    print("\n" + "=" * 60)
    print(f"SUMMARY: {c['done'] + c['warning']}/{c['total']} chunks generated "
          f"({c['done']} without problems, {c['warning']} with warnings, "
          f"{c['failed']} failed, {c['pending']} still to generate)")
    for ch in progress["chunks"]:
        if ch["status"] == "failed":
            print(f"  Chunk {ch['index']}: FAILED - {msg_text(ch.get('error', ''))}")
        elif ch["status"] == "warning":
            print(f"  Chunk {ch['index']}: WARNING - {'; '.join(msg_text(w) for w in ch.get('warnings', []))}")
    if c["failed"] or c["warning"]:
        print("Open 'Script progress' in the Script tab to read the chunks "
              "and regenerate the ones with problems.")
    print("=" * 60)


def _handle_sigterm(signum, frame):
    # Turn a termination request (Stop button) into SystemExit so that the
    # progress file is marked as interrupted before the process exits.
    # Further SIGTERMs (the app repeats them until the process ends) are
    # ignored so they cannot interrupt the final save.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


def main():
    parser = argparse.ArgumentParser(description="Generate annotated audiobook script.")
    parser.add_argument("input_file_path", nargs="?",
                        help="Path to the input text/markdown/EPUB text file (not needed with --resume).")
    parser.add_argument("--single-speaker", action="store_true",
                        help="Skip LLM and attribute the whole text to one speaker.")
    parser.add_argument("--speaker-name", default="NARRATOR",
                        help="Speaker name used in single-speaker mode (default: NARRATOR).")
    parser.add_argument("--instruct", default="Neutral narration.",
                        help="Voice direction used in single-speaker mode.")
    parser.add_argument("--resume", action="store_true",
                        help="Continue the run saved in script_progress.json: process pending "
                             "and failed chunks only.")
    parser.add_argument("--chunks", default="",
                        help="With --resume: (re)generate only these chunks, e.g. '3,5,8-10'.")
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, _handle_sigterm)

    if args.single_speaker:
        if not args.input_file_path or not os.path.exists(args.input_file_path):
            print(f"Error: input file not found: {args.input_file_path}")
            sys.exit(1)
        with open(args.input_file_path, 'r', encoding='utf-8') as f:
            book_content = fix_mojibake(f.read())
        print(f"Processing book: {args.input_file_path} ({len(book_content)} characters)")
        print(f"Single voice: the whole text is assigned to '{args.speaker_name}'")
        run_single_speaker(book_content, args.speaker_name, args.instruct, args.input_file_path)
        return

    config = _load_config()
    llm_config = config.get("llm", {})
    base_url = llm_config.get("base_url", "http://localhost:11434/v1")
    api_key = llm_config.get("api_key", "local")
    model_name = llm_config.get("model_name", "richardyoung/qwen3-14b-abliterated:Q8_0")
    provider = llm_config.get("provider", "local")
    claude = None
    if provider == "claude":
        import claude_backend
        claude_cfg = claude_backend.load_claude_config(config)
        claude = {"client": claude_backend.make_client(claude_cfg), "cfg": claude_cfg}
        model_name = claude_cfg["model"]

    # The user's own prompts, or the defaults of the book language (Setup > Language)
    language = languages.book_language(config)
    system_prompt = prompt_library.resolve(config, "system_prompt")
    user_prompt_template = prompt_library.resolve(config, "user_prompt")

    generation_config = config.get("generation", {})
    chunk_size = generation_config.get("chunk_size", 3000)
    max_tokens = generation_config.get("max_tokens", 4096)
    temperature = generation_config.get("temperature", 0.6)
    top_p = generation_config.get("top_p", 0.8)
    top_k = generation_config.get("top_k", 0)
    min_p = generation_config.get("min_p", 0)
    presence_penalty = generation_config.get("presence_penalty", 0.0)
    banned_tokens = generation_config.get("banned_tokens", [])
    llm_thinking = bool(generation_config.get("llm_thinking", False))

    # ── Build or load the progress file ──────────────────────────────────────
    if args.resume:
        progress = sp.load_progress(PROGRESS_PATH)
        if not progress:
            print("Error: there is no generation to resume (script_progress.json missing or unreadable).")
            sys.exit(1)
        total_chunks = len(progress["chunks"])
        book_text_lower = "\n\n".join(ch.get("source_text", "") for ch in progress["chunks"]).lower()
        # A previous run may have been killed while regenerating chunks: put
        # their earlier results back before deciding what to process.
        restored = sp.restore_unprocessed(progress)
        if restored:
            print(f"Restored the previous version of chunks: {', '.join(map(str, restored))}")
        print(f"Resuming generation of: {progress.get('source_name', '?')} ({total_chunks} chunks)")

        src = progress.get("source_file", "")
        if src and os.path.exists(src):
            with open(src, 'r', encoding='utf-8') as f:
                if sp.hash_text(fix_mojibake(f.read())) != progress.get("source_hash"):
                    print("Warning: the book file changed since the generation started. "
                          "Continuing with the text saved at the start.")
        if progress.get("chunk_size") != chunk_size:
            print(f"Note: keeping the original split into chunks of {progress.get('chunk_size')} characters "
                  f"(the current settings say {chunk_size}).")

        if args.chunks:
            try:
                wanted = _parse_chunk_list(args.chunks, total_chunks)
            except ValueError as e:
                print(f"Error: {e}")
                sys.exit(1)
            to_process = [progress["chunks"][i - 1] for i in wanted]
            for ch in to_process:
                sp.mark_for_regeneration(ch)
            print(f"Chunks to regenerate: {', '.join(str(i) for i in wanted)}")
        else:
            to_process = [ch for ch in progress["chunks"] if ch["status"] in ("pending", "failed")]
            # Mark them pending again so the UI shows them as "to do" until processed.
            for ch in to_process:
                ch["status"] = "pending"
    else:
        input_file_path = args.input_file_path
        if not input_file_path or not os.path.exists(input_file_path):
            print(f"Error: input file not found: {input_file_path}")
            sys.exit(1)
        print(f"Processing book: {input_file_path}")
        with open(input_file_path, 'r', encoding='utf-8') as f:
            book_content = fix_mojibake(f.read())
        print(f"Read {len(book_content)} characters")
        book_text_lower = book_content.lower()

        chunk_texts = split_into_chunks(book_content, max_size=chunk_size)
        total_chunks = len(chunk_texts)
        if not total_chunks:
            print("Error: the text is empty")
            sys.exit(1)
        progress = sp.new_progress(input_file_path, book_content, chunk_texts, chunk_size, model_name)
        to_process = list(progress["chunks"])
        print(f"Split into {total_chunks} chunks of about {chunk_size} characters")

    if claude is not None:
        print("LLM: Claude (API Anthropic)")
        print(f"Model: {model_name} | effort: {claude['cfg']['effort']}")
    else:
        print(f"LLM server: {base_url}")
        print(f"Model: {model_name}")
    print(f"Book language: {language or 'not set'}")
    print(f"Max tokens: {max_tokens}")
    if banned_tokens:
        print(f"Banned tokens: {banned_tokens}")

    progress["status"] = "running"
    progress["stop_reason"] = ""
    progress["model_name"] = model_name
    sp.save_progress(PROGRESS_PATH, progress)

    if not to_process:
        print("No chunks to generate: all of them have been processed already.")
    else:
        print(f"Chunks to process in this run: {len(to_process)}")

    client = None
    if claude is None:
        client = apply_llm_thinking(OpenAI(base_url=base_url, api_key=api_key), llm_thinking)
        print(f"LLM thinking: {'on' if llm_thinking else 'off'}")

    # ── Generate, saving after every chunk ───────────────────────────────────
    finished = False
    consecutive_api_failures = 0
    try:
        for n, chunk in enumerate(to_process, 1):
            i = chunk["index"]
            print(f"Processing chunk {i}/{total_chunks} ({len(chunk['source_text'])} characters) "
                  f"[{n}/{len(to_process)} in this run]...")

            info = {}
            entries = process_chunk(
                client, model_name, chunk["source_text"], i, total_chunks,
                previous_entries=sp.previous_entries(progress, i) or None,
                system_prompt=system_prompt,
                user_prompt_template=user_prompt_template,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=top_p,
                top_k=top_k,
                min_p=min_p,
                presence_penalty=presence_penalty,
                banned_tokens=banned_tokens,
                info=info,
                claude=claude,
                language=language,
            )
            replaced = sanitize_speakers(entries, book_text_lower)
            if replaced:
                print("  Speakers that are not characters of the book, given to NARRATOR: "
                      + ", ".join(f"{k} ({v})" for k, v in replaced.items()))
            sp.record_chunk_result(chunk, entries, info)
            sp.save_progress(PROGRESS_PATH, progress)

            if chunk["status"] == "failed":
                print(f"  Chunk {i} FAILED: {msg_text(chunk['error'])}")
            elif chunk["status"] == "warning":
                print(f"  {len(chunk['entries'])} entries - WARNING: {'; '.join(msg_text(w) for w in chunk['warnings'])}")
            else:
                print(f"  {len(chunk['entries'])} entries (text coverage {round(chunk['coverage'] * 100)}%)")

            # Count connection failures even when an older result was kept for the chunk
            if not entries and info.get("error_type") == "api":
                consecutive_api_failures += 1
            else:
                consecutive_api_failures = 0

            if consecutive_api_failures >= MAX_CONSECUTIVE_API_FAILURES:
                progress["stop_reason"] = msg(
                    "The LLM is not responding ({n} chunks in a row failed with connection errors). "
                    "Check the LLM server and press 'Resume'.", n=consecutive_api_failures)
                print(f"\nGENERATION PAUSED: {msg_text(progress['stop_reason'])}")
                break
        else:
            finished = True
    finally:
        restored = sp.restore_unprocessed(progress)
        if restored:
            print(f"Chunks not reprocessed, previous version kept: {', '.join(map(str, restored))}")
        if not finished:
            progress["status"] = "interrupted"
            if not progress.get("stop_reason"):
                progress["stop_reason"] = msg("Generation stopped before the end.")
            sp.save_progress(PROGRESS_PATH, progress)
            print("Progress saved: you can resume the generation where it stopped.")

    if not finished:
        _print_report(progress)
        sys.exit(2)

    c = sp.counts(progress)
    if c["pending"]:
        progress["status"] = "interrupted"
        progress["stop_reason"] = msg("{n} chunks still to generate.", n=c['pending'])
        sp.save_progress(PROGRESS_PATH, progress)
        _print_report(progress)
        print("The final script was not updated: press 'Resume' to complete it, "
              "or 'Use partial script'.")
        sys.exit(2)

    progress["status"] = "completed"
    sp.save_progress(PROGRESS_PATH, progress)
    _print_report(progress)

    all_entries = sp.assembled_entries(progress)
    if not all_entries:
        print("Error: no entries generated")
        sys.exit(1)
    _write_script_output(all_entries, progress.get("source_file"))


if __name__ == '__main__':
    main()
