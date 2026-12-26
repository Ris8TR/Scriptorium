"""PDF reading: plain text in paragraphs, split into chapters.

A PDF has no paragraphs and often no chapters, only lines placed on pages:

* paragraphs are rebuilt from the position of the lines (indent, short last
  line, space above) and words divided at the end of a line are joined;
* page numbers and running heads are dropped, or they would be read aloud;
* chapters come from the outline (bookmarks) of the PDF. Without one, from the
  headings: lines such as "Chapter 2", "Parte prima", "Epilogo", or short lines
  in clearly larger type.

``extract_pdf_chapters`` returns the same structure as epub_book.py. The
position of the text comes from pypdfium2, imported only when a PDF is read.
"""
import collections
import re
import statistics
import threading

import audio_chapters
import languages

INSTALL_HINT = ("Reading PDF files needs the pypdfium2 library. Install it in the Python environment of "
                "Scriptorium: pip install pypdfium2")
MIN_CHAPTER_CHARS = 150     # less text than this under a heading: it goes with the next one
LONG_SECTION_CHARS = 60000  # about an hour of narration: look one level deeper in the outline
LARGE_TYPE = 1.2            # headings are at least this much larger than the text

Line = collections.namedtuple("Line", "page x0 x1 y size text")

_pdfium_lock = threading.Lock()  # PDFium cannot be used by two threads at once

_END = re.compile(r"[.!?\u2026:;][\"'\u201d\u2019\u00bb)\]]*$|[\u201d\u00bb\"]$")
_NUMBERED = ("chapter|part|book|volume|act|section|capitolo|parte|libro|atto|sezione|chapitre|partie|livre|acte|"
             "capítulo|acto|sección|kapitel|teil|buch|band|akt|abschnitt").split("|")
_ALONE = [w for w in languages.HEADING_WORDS if w not in _NUMBERED]
_ORDINAL = ("(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
            "prim[oa]|second[oa]|terz[oa]|quart[oa]|quint[oa]|sest[oa]|settim[oa]|ottav[oa]|non[oa]|decim[oa]|"
            "premi[eè]re?|deuxième|seconde?|troisième|quatrième|cinquième|sixième|septième|huitième|neuvième|dixième|"
            "primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|sext[oa]|séptim[oa]|octav[oa]|noven[oa]|décim[oa]|"
            "erste[rs]?|zweite[rs]?|dritte[rs]?|vierte[rs]?|fünfte[rs]?|sechste[rs]?|siebte[rs]?|achte[rs]?|neunte[rs]?|zehnte[rs]?)")
_KIND = "(?:" + "|".join(_NUMBERED) + ")"
_HEADING = re.compile(
    rf"^(?:{_KIND}\s+(?:\d{{1,3}}|[ivxlc]{{1,7}}|{_ORDINAL}|{audio_chapters._NUMBER_WORD})\b"
    rf"|(?:the\s+)?{_ORDINAL}\s+{_KIND}\b"
    rf"|(?:{'|'.join(map(re.escape, _ALONE))})(?=\s*(?:$|[.:\u2013\u2014-])))", re.IGNORECASE)
_INDEX_ENTRY = re.compile(r"(?:\.\s?){3,}\s*\d+\s*$|\S\s{2,}\d+\s*$")


# ── Lines ────────────────────────────────────────────────────────────────────

def _read_pdf(path):
    """(lines of the text, outline as [(level, title, page, y or None)])."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise ValueError(INSTALL_HINT)
    with _pdfium_lock:
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as e:
            raise ValueError("The PDF is protected by a password." if "password" in str(e).lower()
                             else f"The PDF cannot be opened ({e}).")
        try:
            lines = []
            for number in range(len(pdf)):
                page = pdf[number]
                textpage = page.get_textpage()
                text = textpage.get_text_range()
                exact = len(text) == textpage.count_chars()  # characters and positions match
                for m in re.finditer(r"[^\r\n]+", text):
                    raw = m.group()
                    if not raw.strip():
                        continue
                    x0 = x1 = y = size = 0.0
                    if exact:
                        first = m.start() + len(raw) - len(raw.lstrip())
                        last = m.start() + len(raw.rstrip()) - 1
                        left, bottom, _, top = textpage.get_charbox(first, loose=True)
                        x0, x1, y, size = left, textpage.get_charbox(last, loose=True)[2], bottom, top - bottom
                    # U+FFFE: hyphen of a divided word, already joined by PDFium
                    lines.append(Line(number, x0, x1, y, size, raw.replace("\ufffe", "").replace("\u00ad", "").strip()))
                textpage.close()
                page.close()
            return lines, _read_outline(pdf)
        finally:
            pdf.close()


def _read_outline(pdf):
    out = []
    try:
        for item in pdf.get_toc():
            title, dest = re.sub(r"\s+", " ", item.get_title() or "").strip(), item.get_dest()
            page = dest.get_index() if dest else None
            if not title or page is None:
                continue
            mode, view = dest.get_view()
            y = view[1] if len(view) == 3 else view[0] if len(view) == 1 else None  # XYZ, FitH
            out.append((item.level, title, page, y))
    except Exception:  # a broken outline must not block the book
        return []
    return out


def _drop_page_furniture(lines):
    """Remove page numbers and the lines repeated at the top or bottom of the pages."""
    pages = collections.defaultdict(list)
    for i, line in enumerate(lines):
        pages[line.page].append(i)
    edges = set()
    for found in pages.values():
        found = sorted(found, key=lambda i: lines[i].y)
        edges.update(found[:2] + found[-2:])

    # a number on the page is the page number when it grows with the pages
    offsets = collections.Counter()
    for i in edges:
        offsets.update({int(n) - lines[i].page for n in re.findall(r"\d{1,4}", lines[i].text)})
    offset, times = offsets.most_common(1)[0] if offsets else (0, 0)
    numbered = times >= max(3, len(pages) * 0.3)

    def key(i):
        text = lines[i].text
        if numbered and not _HEADING.match(text):  # "Chapter 2" is not a page number
            text = re.sub(rf"(?<!\d){lines[i].page + offset}(?!\d)", "#", text)
        return text, round(lines[i].y / 4)

    repeated = collections.Counter(key(i) for i in edges)
    drop = set()
    headings = set()
    for i in sorted(edges):
        text, place = key(i)
        times = sum(repeated[(text, place + d)] for d in (-1, 0, 1))
        if times >= 3 and _HEADING.match(text) and text not in headings:
            headings.add(text)  # a running head may be the only place with the name of the chapter
        elif times >= 3 or (numbered and "#" in text and not re.search(r"[^\W_]", text)):
            drop.add(i)
    return [line for i, line in enumerate(lines) if i not in drop]


# ── Paragraphs ───────────────────────────────────────────────────────────────

def _is_heading(text):
    return (len(text) < 80 and text[0].isupper() and bool(_HEADING.match(text)) and not _INDEX_ENTRY.search(text))


def _paragraphs(lines):
    """[(first Line, text, largest type)] from the lines in reading order."""
    margins = {}
    for side in (0, 1):  # left and right pages of a book have different margins
        own = [ln for ln in lines if ln.page % 2 == side] or lines
        left = collections.Counter(round(ln.x0) for ln in own).most_common(1)[0][0]
        ends = sorted(ln.x1 for ln in own)
        margins[side] = (left, ends[int(len(ends) * 0.9)])
    steps = [a.y - b.y for a, b in zip(lines, lines[1:]) if a.page == b.page and a.y > b.y]
    step = statistics.median(steps) if steps else 0

    out = []
    previous = None
    alone = False  # the previous line is a heading
    for line in lines:
        heading = _is_heading(line.text)
        if previous is None:
            new = True
        else:
            left, _ = margins[line.page % 2]
            _, right = margins[previous.page % 2]
            size = max(line.size, previous.size) or 1
            ended = bool(_END.search(previous.text))
            short = previous.x1 < right - 0.12 * (right - margins[previous.page % 2][0])
            indented = left + 0.6 * size < line.x0
            level = previous.x0 - margins[previous.page % 2][0] - (line.x0 - left)  # 0: same indent
            middle = not ended and line.text[0].islower()  # of a sentence, whatever the layout
            new = alone or (not middle and (
                abs(line.size - previous.size) > 0.12 * size
                or (heading and (ended or short))
                or (line.page == previous.page and step and previous.y - line.y > 1.6 * step)
                or (indented and (ended or abs(level) > 0.3 * size))
                or (short and ended)))
        if new:
            out.append([line, line.text, line.size])
        else:
            text = out[-1][1]
            if re.search(r"[^\W\d_][-\u2010]$", text) and line.text[:1].islower():
                out[-1][1] = text[:-1] + line.text
            else:
                out[-1][1] = f"{text} {line.text}"
            out[-1][2] = max(out[-1][2], line.size)
        alone = heading and new
        previous = line
    return [tuple(p) for p in out]


# ── Chapters ─────────────────────────────────────────────────────────────────

def _from_outline(outline, paragraphs, total):
    """{paragraph index: [titles]} from the bookmarks of the PDF."""
    if not outline:
        return {}
    levels = sorted({level for level, *_ in outline})
    use = 0
    while use + 1 < len(levels):
        chosen = [o for o in outline if o[0] <= levels[use]]
        parts = sum(bool(_HEADING.match(o[1])) and not re.match(r"(?i)chapter|capitolo|chapitre|capítulo|kapitel", o[1])
                    for o in chosen)
        if len(chosen) > 1 and total / len(chosen) < LONG_SECTION_CHARS and parts < len(chosen) / 2:
            break
        use += 1
    starts = {}
    for level, title, page, y in outline:
        if level > levels[use]:
            continue
        words = audio_chapters._words(title)
        same_page = [i for i, p in enumerate(paragraphs) if p[0].page == page]
        named = [i for i in same_page if words and audio_chapters._words(paragraphs[i][1])[:len(words)] == words]
        below = [i for i in same_page if y is not None and paragraphs[i][0].y <= y + 2]
        later = [i for i, p in enumerate(paragraphs) if p[0].page > page]
        at = (named or below or same_page or later or [None])[0]
        if at is not None:
            starts.setdefault(at, []).append(title)
    return starts


def _from_headings(paragraphs):
    """{paragraph index: [title]} from the text."""
    sizes = collections.Counter()
    for _, text, size in paragraphs:
        sizes[round(size, 1)] += len(text)
    body = sizes.most_common(1)[0][0]
    written = {i for i, p in enumerate(paragraphs) if _is_heading(p[1])}
    large = {i for i, (_, text, size) in enumerate(paragraphs)
             if body and size >= LARGE_TYPE * body and len(text) < 120 and re.search(r"\w", text)}
    total = sum(len(p[1]) for p in paragraphs)
    # large type used everywhere (scenes, boxes, signs) is not for chapters
    if large and total / len(large) < 1500:
        large = set()
    return {i: [_with_subtitle(i, paragraphs)] for i in sorted(written | large)}


def _with_subtitle(i, paragraphs):
    """"Chapter 1" and the title on the line below: "Chapter 1 - After the festival"."""
    title = paragraphs[i][1].strip(" .")
    below = paragraphs[i + 1][1] if i + 1 < len(paragraphs) else ""
    if (len(title.split()) <= 3 and _HEADING.match(title) and 0 < len(below) <= 70 and below[0].isupper()
            and not _is_heading(below) and not re.search(r"[.,;:!?\u2026\"\u201d\u00bb]$", below)):
        title += f" - {below}"
    return title


def _merge_short(starts, paragraphs):
    """Join headings with nothing between them ("Part one" + "Chapter 1") and drop a printed index."""
    def name(i):
        return " ".join(audio_chapters._words(" ".join(starts[i])))

    order = []
    for i in sorted(starts):
        if not order or name(i) != name(order[-1]):  # the name again on the following pages
            order.append(i)
    length = {}
    for k, i in enumerate(order):
        end = order[k + 1] if k + 1 < len(order) else len(paragraphs)
        length[i] = sum(len(p[1]) for p in paragraphs[i + 1:end])
    names = [name(i) for i in order]
    order = [i for k, i in enumerate(order)
             if not (length[i] < MIN_CHAPTER_CHARS and names[k] in names[k + 1:])]
    out, waiting = {}, None
    for i in order:
        at, titles = (waiting[0], waiting[1] + starts[i]) if waiting else (i, starts[i])
        if length[i] < MIN_CHAPTER_CHARS and i != order[-1]:
            waiting = (at, titles)
        else:
            out[at], waiting = titles, None
    return out


def extract_pdf_chapters(path):
    """Chapters of a PDF in reading order: [{"title", "text", "title_source"}].

    One chapter with the whole text when the book has none that can be recognised.
    Raises ValueError, with a message for the user, when the PDF cannot be read.
    """
    lines, outline = _read_pdf(path)
    if sum(len(ln.text) for ln in lines) < 20:
        raise ValueError("The PDF has no text: it is probably a scan, made of images. "
                         "Convert it with an OCR program first.")
    paragraphs = _paragraphs(_drop_page_furniture(lines))
    total = sum(len(p[1]) for p in paragraphs)

    source, starts = "toc", _merge_short(_from_outline(outline, paragraphs, total), paragraphs)
    if len(starts) < 2:
        source, starts = "heading", _merge_short(_from_headings(paragraphs), paragraphs)
    if len(starts) < 2:
        starts = {}

    def section(begin, end):
        return "\n\n".join(p[1] for p in paragraphs[begin:end])

    order = sorted(starts)
    chapters = []
    if not order or order[0] > 0:  # title page, dedication
        text = section(0, order[0] if order else len(paragraphs))
        first = paragraphs[0][1].strip(" .")
        chapters.append({"title": first if len(first) <= 80 else "Chapter 1", "text": text,
                         "title_source": "heading" if len(first) <= 80 else "number"})
    for k, i in enumerate(order):
        chapters.append({"title": " - ".join(starts[i])[:200], "title_source": source,
                         "text": section(i, order[k + 1] if k + 1 < len(order) else len(paragraphs))})
    return chapters
