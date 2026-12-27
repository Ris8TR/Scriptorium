"""One spelling for every character: names are always in capitals.

The prompts ask the LLM for names in capitals, but now and then it writes "Lena"
instead of "LENA", which would be a second character with a voice of its own.
So names are put in capitals wherever a script, or the voices of its characters,
comes into the app: generation, review, saved scripts, series, open book.
"""
import json
import os

from utils import atomic_json_write


def speaker_name(name):
    """"  zio  Macon" -> "ZIO MACON"."""
    # str.upper() writes "ß" as "SS", and the name would no longer be found in the book
    return " ".join(str(name or "").split()).replace("ß", "ẞ").upper()


def normalize_entries(entries):
    """Put the speakers of script entries (or Editor lines) in capitals; True when any changed."""
    changed = False
    for e in entries if isinstance(entries, list) else ():
        if not isinstance(e, dict):
            continue
        key = "speaker" if e.get("speaker") else "type"  # old scripts use "type"
        if e.get(key) and e[key] != speaker_name(e[key]):
            e[key] = speaker_name(e[key])
            changed = True
    return changed


def normalize_voices(voices):
    """The voice config with every name in capitals.

    When "LENA" and "Lena" both have a voice, the one in capitals wins, unless
    it only says "use the voice of Lena".
    """
    if not isinstance(voices, dict):
        return {}
    groups = {}
    for name, entry in voices.items():
        groups.setdefault(speaker_name(name), []).append((name, entry))
    out = {}
    for upper, found in groups.items():
        best = None
        for name, entry in found:
            alias = speaker_name(entry.get("alias_of")) if isinstance(entry, dict) else ""
            # real voices first, then the ones that point to another spelling of the same name
            rank = (not entry, bool(alias) and alias == upper, name != upper)
            if best is None or rank < best[0]:
                if alias:
                    entry = dict(entry, alias_of=None if alias == upper else alias)
                best = (rank, entry)
        out[upper] = best[1]
    return out


def normalize_working_files(root):
    """Put the names of the open book in capitals: script, Editor lines (audio included), voices.

    A file that is already right, or cannot be read, is left alone.
    """
    for name in ("annotated_script.json", "chunks.json", "voice_config.json"):
        path = os.path.join(root, name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            voices = normalize_voices(data)
            if voices != data:
                atomic_json_write(voices, path)
        elif normalize_entries(data):
            atomic_json_write(data, path)
