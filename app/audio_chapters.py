"""Chapters of the book carried over to the audio (Editor tab and M4B markers).

The chapters of an EPUB are known when it is uploaded (epub_book.py), but the
script is a flat list of lines: the LLM does not say which chapter a line comes
from. This module finds it again by comparing the lines with the text of every
chapter, so it also works for scripts generated, reviewed or edited before this
feature existed, and no audio has to be generated again.

How a line gets its chapter: every run of four words of the line votes for the
chapters that contain it; short lines ("7 Crossword") are compared with the
opening and closing words of the chapters. Then the best sequence of chapters
*in book order* is chosen for the whole script, which settles the lines with no
votes and skips the chapters that were not selected.

``script_chapters.json`` (project root, next to annotated_script.json) keeps the
chapters of the working script with their text and titles, so renamed titles
survive and a saved script can carry its chapters (scripts/<name>.chapters.json).
Each chunk of chunks.json stores the index of its chapter in "chapter".

Stdlib only.
"""
import json
import os
import re

import languages
from utils import atomic_json_write

SIDECAR_NAME = "script_chapters.json"
COMPANION_SUFFIX = ".chapters.json"

NGRAM = 4
# The lines must share at least this part of their four-word runs with the book,
# otherwise the script comes from another book.
MIN_MATCH = 0.5
EDGE_WORDS = 40        # opening / closing words of a chapter compared with short lines
SHORT_LINE_WORDS = 12

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_NUMBER_RE = re.compile(r"^(\d{1,3}|[IVXLC]{1,7})[.:)]?$")
# Chapter numbers written in words (the LLM may spell them out: "Eleven. Darker things")
_UNITS = ("one two three four five six seven eight nine "
          "uno due tre tré quattro cinque sei sette otto nove "
          "un deux trois quatre cinq sept huit neuf "
          "dos tres cuatro cinco seis siete ocho nueve "
          "eins zwei drei vier fünf sechs sieben acht neun").split()
_TEENS = ("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen "
          "dieci undici dodici tredici quattordici quindici sedici diciassette diciotto diciannove "
          "dix onze douze treize quatorze quinze seize "
          "diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve "
          "zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn").split()
_TENS = ("twenty thirty forty fifty sixty venti vent trenta trent quaranta quarant cinquanta cinquant sessanta "
         "vingt trente quarante cinquante soixante veinte veinti treinta cuarenta cincuenta sesenta "
         "zwanzig dreißig vierzig fünfzig sechzig").split()
_NUMBER_WORD = (
    r"(?:(?:ein|" + "|".join(_UNITS) + r")und)?(?:" + "|".join(sorted(_TENS, key=len, reverse=True)) + r")"
    r"(?:(?:[- ]| y | et )?(?:" + "|".join(_UNITS) + r"))?"
    r"|" + "|".join(_TEENS) + r"|" + "|".join(_UNITS))
_HEADING_RE = re.compile(
    r"^(?:(?:" + "|".join(re.escape(w) for w in languages.HEADING_WORDS) + r"|\d{1,3})\b"
    r"|(?:" + _NUMBER_WORD + r")(?:[.:]|$))", re.IGNORECASE)


def _words(text):
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def is_heading(text):
    """True for a line that starts like a chapter heading ("Chapter two", "7 Crossword", "Eleven. ...")."""
    text = (text or "").strip()
    return 0 < len(text) < 120 and bool(_HEADING_RE.match(text))


def chapter_title(title, text, title_source="toc"):
    """Title shown by audiobook players.

    Many books only number their chapters in the table of contents: the real
    title is the line below the number ("1" + "Home" -> "1. Home").
    """
    title = re.sub(r"\s+", " ", title or "").strip()
    if title_source != "number" and not _NUMBER_RE.match(title):
        return title
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "").split("\n")]
    lines = [ln for ln in lines if ln][:2]

    def is_title(line):
        if len(line) > 80 or line[0] in "—–-«":
            return False
        if line[0] in "\"“„":  # a quoted title is fine, a line of dialogue is not
            return line[-1] in "\"”“"
        return line[-1] not in ".,;:"

    if lines and _NUMBER_RE.match(lines[0]):
        number = lines[0].rstrip(".:)")
        if len(lines) > 1 and is_title(lines[1]):
            return f"{number}. {lines[1]}"
        return number
    if title_source == "number" and lines:
        # no title in the book: a short page (dedication, epigraph) is named by its first line
        first = lines[0].rstrip(".,;: ") if len(text) < 600 else lines[0]
        if first and is_title(first):
            return first
    return title


# ── Where the chapters come from ─────────────────────────────────────────────

def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_sidecar(path):
    """Chapters saved in a script_chapters.json (or companion) file, or []."""
    data = _read_json(path)
    chapters = data.get("chapters") if isinstance(data, dict) else None
    if not isinstance(chapters, list):
        return []
    return [c for c in chapters if isinstance(c, dict) and "index" in c and isinstance(c.get("text"), str)]


def save_sidecar(path, chapters):
    atomic_json_write({"version": 1, "chapters": chapters}, path)


def load_uploaded_book(root):
    """(all chapters, selected chapters) of the EPUB loaded in the Script tab, or ([], [])."""
    state = _read_json(os.path.join(root, "state.json"))
    if not isinstance(state, dict):
        return [], []
    text_path, index_path = state.get("input_file_path") or "", state.get("chapters_path") or ""
    index = _read_json(index_path) if index_path else None
    if not isinstance(index, dict) or index.get("text_file") != os.path.basename(text_path):
        return [], []
    try:
        with open(text_path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return [], []
    chapters = []
    for c in index.get("chapters") or []:
        body = text[c["start"]:c["end"]]
        chapters.append({"index": c["index"], "text": body,
                         "title": chapter_title(c.get("title"), body, c.get("title_source"))})
    selection = state.get("chapter_selection")
    selected = [c for c in chapters if c["index"] in set(selection)] if isinstance(selection, list) else []
    return chapters, selected


# ── Alignment ────────────────────────────────────────────────────────────────

def align(texts, chapters):
    """Chapter of every text, in book order. Returns (list of chapter indices, match 0-1)."""
    if not texts or not chapters:
        return [], 0.0
    n_ch = len(chapters)
    grams = {}
    heads, tails = [], []
    for ci, ch in enumerate(chapters):
        words = _words(ch["text"])
        heads.append(words[:EDGE_WORDS])
        tails.append(words[-EDGE_WORDS:])
        for i in range(len(words) - NGRAM + 1):
            grams.setdefault(tuple(words[i:i + NGRAM]), set()).add(ci)
    head_sets, tail_sets = [set(h) for h in heads], [set(t) for t in tails]
    head_text = [" " + " ".join(h) + " " for h in heads]
    tail_text = [" " + " ".join(t) + " " for t in tails]

    found = total = 0
    best = [0.0] * n_ch      # score of the best path ending in each chapter
    back = []                # for every text: chapter of the previous text on that path
    for text in texts:
        words = _words(text)
        votes = [0.0] * n_ch
        hits = 0
        for i in range(len(words) - NGRAM + 1):
            where = grams.get(tuple(words[i:i + NGRAM]))
            total += 1
            if where:
                hits += 1
                for ci in where:
                    votes[ci] += 1.0 / len(where)
        found += hits
        if words and len(words) <= SHORT_LINE_WORDS and hits <= 1:
            unique, joined = set(words), " " + " ".join(words) + " "
            for ci in range(n_ch):
                score = 0.0
                for edge, edge_text in ((head_sets[ci], head_text[ci]), (tail_sets[ci], tail_text[ci])):
                    share = len(unique & edge) / len(unique)
                    if share >= 0.5:
                        score = max(score, 0.3 * share + (0.2 if joined in edge_text else 0))
                votes[ci] += score

        # A chapter can only be followed by itself or by a later one; between equal
        # paths the change comes as late as possible, on the heading
        turn = 0.25 if is_heading(text) else 0.0
        new, origin = [0.0] * n_ch, [0] * n_ch
        top, top_ci = None, 0
        for ci in range(n_ch):
            stay = best[ci]
            if top is not None and top + turn >= stay:
                new[ci], origin[ci] = top + turn + votes[ci], top_ci
            else:
                new[ci], origin[ci] = stay + votes[ci], ci
            if top is None or best[ci] > top:
                top, top_ci = best[ci], ci
        best = new
        back.append(origin)

    ci = max(range(n_ch), key=lambda c: best[c])
    path = []
    for origin in reversed(back):
        path.append(ci)
        ci = origin[ci]
    path.reverse()
    return [chapters[c]["index"] for c in path], (found / total if total else 0.0)


def assign(root, texts):
    """Find the chapter of every text of the working script.

    Tries the chapters already saved for the script, then the book loaded in the
    Script tab. Returns a list of chapter indices and saves script_chapters.json,
    or returns None when the script has no known chapters (a .txt book, or a
    script of another book).
    """
    sidecar_path = os.path.join(root, SIDECAR_NAME)
    everything, selected = load_uploaded_book(root)
    best = None
    for chapters in (load_sidecar(sidecar_path), selected, everything):
        if len(chapters) < 2:
            continue
        path, match = align(texts, chapters)
        # an earlier source wins unless a later one is clearly better
        if match >= MIN_MATCH and (best is None or match > best[1] + 0.02):
            best = (path, match, chapters)
        if best and best[1] > 0.9:
            break
    if not best:
        return None
    save_sidecar(sidecar_path, best[2])
    return best[0]


def titles(root):
    """{chapter index: title} of the working script."""
    return {c["index"]: c.get("title") or "" for c in load_sidecar(os.path.join(root, SIDECAR_NAME))}


def rename(root, index, title):
    """Change the title of a chapter. Returns False when the chapter does not exist."""
    path = os.path.join(root, SIDECAR_NAME)
    chapters = load_sidecar(path)
    for c in chapters:
        if c["index"] == index:
            c["title"] = re.sub(r"\s+", " ", title or "").strip()[:200]
            save_sidecar(path, chapters)
            return True
    return False


def replace_file(source, target):
    """Copy the chapters that go with a script; without a source the old ones are removed."""
    if os.path.exists(source):
        data = _read_json(source)
        if data is not None:
            atomic_json_write(data, target)
            return
    if os.path.exists(target):
        os.remove(target)


# ── Markers ──────────────────────────────────────────────────────────────────

def markers(spans, chapter_titles):
    """M4B chapters from [(chapter index or None, start_ms, end_ms)] in playing order.

    Each chapter runs until the next one starts, so players show no gaps.
    A line without a chapter belongs to the chapter being read.
    """
    out = []
    current = object()
    for chapter, start, _ in spans:
        if not out or (chapter is not None and chapter != current):
            title = chapter_titles.get(chapter) or f"Chapter {len(out) + 1}"
            if out:
                out[-1][2] = start
            out.append([title, start if out else 0, start])
            current = chapter
    if out:
        out[-1][2] = spans[-1][2]
    return [tuple(c) for c in out]
