"""Incremental, resumable state for LLM script generation.

The book is split into source chunks; each chunk is sent to the LLM and its
result is saved to ``script_progress.json`` as soon as it arrives. This makes it
possible to:

* read the partial script while generation is still running;
* resume an interrupted run (crash, cancelled task, LLM connection lost)
  without redoing the chunks that already succeeded;
* see exactly which chunks failed, and which passages of the source text are
  probably missing from the generated script.

File layout (``script_progress.json`` in the project root)::

    {
      "version": 1,
      "status": "running" | "interrupted" | "completed",
      "stop_reason": "...",                 # why the last run stopped (optional)
      "source_file": "/abs/path/book.txt",
      "source_name": "book.txt",
      "source_hash": "sha256...",
      "chunk_size": 3000,
      "model_name": "...",
      "started_at": 1700000000.0,
      "updated_at": 1700000000.0,
      "chunks": [
        {
          "index": 1,                       # 1-based
          "status": "pending" | "done" | "warning" | "failed",
          "source_text": "...",
          "entries": [ {speaker, text, instruct}, ... ],
          "coverage": 0.97,                 # share of source words found in entries
          "missing_passages": [ {"text": "...", "coverage": 0.2} ],
          "warnings": [{"msg": "...", "params": {}}],   # see utils.msg
          "error": "..." | {"msg": "...", "params": {}},
          "attempts": 1,                    # how many runs processed this chunk
          "updated_at": 1700000000.0
        }
      ]
    }

Status meanings for a chunk:
  pending  never processed (or reset to be processed again)
  done     processed, no problems detected
  warning  processed, but output may be incomplete (truncated, salvaged JSON,
           low coverage of the source text)
  failed   processed, no usable entries (LLM error or unparseable response)
"""
import hashlib
import os
import re
import time
from collections import Counter

import languages
from speakers import normalize_entries
from utils import atomic_json_write, msg, msg_text

PROGRESS_VERSION = 1
PROGRESS_FILENAME = "script_progress.json"

# A chunk whose entries contain less than this share of the source words is
# flagged as possibly incomplete.
COVERAGE_WARNING_THRESHOLD = 0.85
# A source passage with less than this share of its words in the output is
# reported as probably missing.
PASSAGE_MISSING_THRESHOLD = 0.5
# Passages shorter than this (in words) are not reported individually: short
# fragments such as attribution tags ("he said") are dropped on purpose.
PASSAGE_MIN_WORDS = 4
# Long paragraphs are split into sentences so that a missing passage can be
# pinpointed more precisely.
PASSAGE_SPLIT_CHARS = 400
# A chunk whose narrator text differs from the source for more than this share
# of its characters is flagged: the LLM probably rewrote the narration (e.g. a
# first-person book turned into third person). Splitting dialogue tags into
# narration legitimately changes up to about a quarter of it.
NARRATION_CHANGED_THRESHOLD = 0.3
# Generic labels the LLM sometimes writes instead of a character's name.
PLACEHOLDER_NAMES = languages.PLACEHOLDER_SPEAKERS
# Inside narrator text only the unambiguous ones are looked for, as whole words.
_PLACEHOLDER_RE = re.compile(
    r"\b(PERSONAGGIO|PROTAGONISTA|PERSONNAGE|PROTAGONISTE|PERSONAJE|PROTAGONIST|CHARACTER)\b")

PROCESSED_STATUSES = ("done", "warning")

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def progress_path(root_dir):
    return os.path.join(root_dir, PROGRESS_FILENAME)


def hash_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_progress(path):
    """Return the progress dict, or None if the file is missing or unreadable."""
    import json
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("chunks"), list):
        return None
    for ch in data["chunks"]:
        normalize_entries(ch.get("entries"))
    return data


def save_progress(path, progress):
    progress["updated_at"] = time.time()
    atomic_json_write(progress, path)


def new_progress(source_file, source_text, chunk_texts, chunk_size, model_name=""):
    now = time.time()
    return {
        "version": PROGRESS_VERSION,
        "status": "running",
        "stop_reason": "",
        "source_file": os.path.abspath(source_file),
        "source_name": os.path.basename(source_file),
        "source_hash": hash_text(source_text),
        "chunk_size": chunk_size,
        "model_name": model_name,
        "started_at": now,
        "updated_at": now,
        "chunks": [
            {
                "index": i,
                "status": "pending",
                "source_text": text,
                "entries": [],
                "coverage": None,
                "missing_passages": [],
                "warnings": [],
                "error": "",
                "attempts": 0,
                "updated_at": None,
            }
            for i, text in enumerate(chunk_texts, 1)
        ],
    }


# ── Coverage analysis ────────────────────────────────────────────────────────

def _words(text):
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def _split_passages(source_text):
    passages = []
    for para in re.split(r"\n\s*\n", source_text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= PASSAGE_SPLIT_CHARS:
            passages.append(para)
        else:
            passages.extend(s.strip() for s in re.split(r"(?<=[.!?…»”])\s+", para) if s.strip())
    return passages


def analyze_coverage(source_text, entries):
    """Compare a source chunk with the generated entries.

    Returns (coverage, missing_passages): coverage is the share of source words
    that appear in the entries' text; missing_passages lists the source
    passages that are mostly absent from the output, in reading order.
    """
    src_words = _words(source_text)
    if not src_words:
        return 1.0, []

    remaining = Counter(_words(" ".join(str(e.get("text", "")) for e in entries)))
    found_total = 0
    missing = []
    for passage in _split_passages(source_text):
        words = _words(passage)
        if not words:
            continue
        found = 0
        for w in words:
            if remaining[w] > 0:
                remaining[w] -= 1
                found += 1
        found_total += found
        cov = found / len(words)
        if len(words) >= PASSAGE_MIN_WORDS and cov < PASSAGE_MISSING_THRESHOLD:
            missing.append({"text": passage[:400], "coverage": round(cov, 2)})

    return round(found_total / len(src_words), 3), missing


def _normalized(text):
    return " ".join(_words(text))


def analyze_narration(source_text, entries):
    """Check that the narrator lines keep the author's words.

    Returns (changed_share, placeholder_lines): the share of narrator
    characters whose line is not found word for word in the source, and how
    many lines carry a generic label (CHARACTER, PROTAGONIST...) as speaker or
    inside the narrator's text.
    """
    source = _normalized(source_text)
    changed = total = 0
    placeholder_lines = 0
    for e in entries:
        text = str(e.get("text", ""))
        speaker = str(e.get("speaker", "")).upper()
        if speaker in PLACEHOLDER_NAMES:
            placeholder_lines += 1
        if speaker != "NARRATOR":
            continue
        if _PLACEHOLDER_RE.search(text):
            placeholder_lines += 1
        total += len(text)
        if _normalized(text) not in source:
            changed += len(text)
    return (round(changed / total, 3) if total else 0.0), placeholder_lines


_REGEN_FAILED = "Last regeneration failed ({error}): previous version kept"
_REGEN_FAILED_LEGACY = "Ultima rigenerazione non riuscita"  # written by older versions


def _is_regen_failure(warning):
    if isinstance(warning, dict):
        return warning.get("msg") == _REGEN_FAILED
    return str(warning).startswith(_REGEN_FAILED_LEGACY)

_KEPT_FIELDS = ("status", "entries", "coverage", "missing_passages", "narration_changed", "warnings", "error")


def mark_for_regeneration(chunk):
    """Set a chunk back to pending, remembering a usable previous result.

    If the new attempt fails (e.g. the LLM is down) or the run stops before
    reaching the chunk, the previous result is put back instead of being lost.
    """
    if chunk.get("status") in PROCESSED_STATUSES and chunk.get("entries"):
        chunk["previous"] = {k: chunk.get(k) for k in _KEPT_FIELDS}
    chunk["status"] = "pending"


def restore_unprocessed(progress):
    """Put back the previous result of chunks still pending at the end of a run."""
    restored = []
    for ch in progress.get("chunks", []):
        prev = ch.pop("previous", None)
        if prev and ch.get("status") == "pending":
            ch.update(prev)
            restored.append(ch["index"])
    return restored


def record_chunk_result(chunk, entries, info):
    """Store the outcome of one LLM call in ``chunk`` and set its status.

    ``info`` is the dict filled by generate_script.process_chunk
    (error, error_type, finish_reason, salvaged).
    """
    chunk["attempts"] = chunk.get("attempts", 0) + 1
    chunk["updated_at"] = time.time()
    previous = chunk.pop("previous", None)

    if not entries and previous:
        # Regeneration failed: keep the result we already had.
        chunk.update(previous)
        error = msg_text(info.get("error")) or "no valid entries"
        kept = [w for w in (previous.get("warnings") or []) if not _is_regen_failure(w)]
        chunk["warnings"] = kept + [msg(_REGEN_FAILED, error=error)]
        if chunk["status"] == "done":
            chunk["status"] = "warning"
        return

    chunk["entries"] = entries or []
    chunk["warnings"] = []
    chunk["error"] = ""

    if not entries:
        chunk["status"] = "failed"
        chunk["coverage"] = 0.0
        chunk["missing_passages"] = [{"text": chunk["source_text"][:400], "coverage": 0.0}]
        chunk["error"] = info.get("error") or msg("No valid entries in the LLM response")
        return

    coverage, missing = analyze_coverage(chunk["source_text"], entries)
    chunk["coverage"] = coverage
    chunk["missing_passages"] = missing
    changed_share, placeholder_lines = analyze_narration(chunk["source_text"], entries)
    chunk["narration_changed"] = changed_share

    warnings = []
    if info.get("finish_reason") == "length":
        warnings.append(msg("Truncated response: the LLM hit the token limit (raise 'Max tokens')"))
    if info.get("salvaged"):
        warnings.append(msg("Invalid JSON: only the readable entries were recovered"))
    if coverage < COVERAGE_WARNING_THRESHOLD:
        warnings.append(msg("Low text coverage: {pct}% of the original words", pct=round(coverage * 100)))
    if missing:
        n = len(missing)
        warnings.append(msg("1 passage probably missing") if n == 1
                        else msg("{n} passages probably missing", n=n))
    if changed_share > NARRATION_CHANGED_THRESHOLD:
        warnings.append(msg("Narration rewritten: {pct}% of the narrator text does not match the original "
                            "(person or words changed)", pct=round(changed_share * 100)))
    if placeholder_lines:
        warnings.append(msg("{n} entries with generic names (CHARACTER, PROTAGONIST, VOICE) "
                            "instead of the character's name", n=placeholder_lines))

    chunk["warnings"] = warnings
    chunk["status"] = "warning" if warnings else "done"


# ── Queries ──────────────────────────────────────────────────────────────────

def counts(progress):
    c = {"total": 0, "pending": 0, "done": 0, "warning": 0, "failed": 0}
    for ch in progress.get("chunks", []):
        c["total"] += 1
        st = ch.get("status", "pending")
        c[st] = c.get(st, 0) + 1
    return c


def assembled_entries(progress, statuses=PROCESSED_STATUSES):
    """Entries of all processed chunks, in book order."""
    out = []
    for ch in progress.get("chunks", []):
        if ch.get("status") in statuses:
            out.extend(ch.get("entries") or [])
    return out


def previous_entries(progress, index):
    """Entries of processed chunks that come before chunk ``index`` (1-based)."""
    out = []
    for ch in progress.get("chunks", []):
        if ch["index"] >= index:
            break
        if ch.get("status") in PROCESSED_STATUSES:
            out.extend(ch.get("entries") or [])
    return out


def summary(progress, running=False):
    """Light-weight view for the UI (no source text, no entries)."""
    status = progress.get("status", "interrupted")
    if status == "running" and not running:
        # The process died without updating the file (crash, app restart...).
        status = "interrupted"
    chunks = []
    for ch in progress.get("chunks", []):
        src = ch.get("source_text", "")
        chunks.append({
            "index": ch["index"],
            "status": ch.get("status", "pending"),
            "chars": len(src),
            "preview": src[:140],
            "entry_count": len(ch.get("entries") or []),
            "coverage": ch.get("coverage"),
            "missing_count": len(ch.get("missing_passages") or []),
            "warnings": ch.get("warnings") or [],
            "error": ch.get("error", ""),
            "attempts": ch.get("attempts", 0),
        })
    return {
        "exists": True,
        "status": status,
        "running": running,
        "stop_reason": progress.get("stop_reason", ""),
        "source_file": progress.get("source_file", ""),
        "source_name": progress.get("source_name", ""),
        "chunk_size": progress.get("chunk_size"),
        "model_name": progress.get("model_name", ""),
        "started_at": progress.get("started_at"),
        "updated_at": progress.get("updated_at"),
        "counts": counts(progress),
        "chunks": chunks,
    }
