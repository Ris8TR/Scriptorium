"""EPUB reading: plain text in reading order, split into chapters.

Stdlib only. The book is read from its ZIP structure:
META-INF/container.xml -> .opf (manifest + spine) -> XHTML documents.

Every spine document with text is one chapter. Its title comes from, in order:
the EPUB 3 navigation document, the EPUB 2 NCX, the first heading of the
document, the document <title>, or "Chapter N".

``extract_epub_text`` returns exactly what the upload has always stored:
the chapter texts joined by a blank line.
"""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import unquote

# Average narration speed used for the time estimates (characters per minute,
# about 150 words per minute).
NARRATION_CHARS_PER_MINUTE = 900


class _HTMLTextExtractor(HTMLParser):
    """Strip HTML tags from EPUB content, preserving block-level structure.

    Also records the first heading and the <title> of the document.
    """
    BLOCK_TAGS = frozenset({
        'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
        'li', 'blockquote', 'br', 'hr', 'tr', 'section', 'article',
    })
    SKIP_TAGS = frozenset({'style', 'script'})
    HEADINGS = frozenset({'h1', 'h2', 'h3', 'h4', 'h5', 'h6'})

    def __init__(self):
        super().__init__()
        self.parts = []
        self._pending_newline = False
        self._skip_depth = 0
        self._in_title = False
        self._heading_depth = 0
        self.title = ''
        self.first_heading = ''
        self._heading_parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == 'title':
            self._in_title = True
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self.BLOCK_TAGS:
            self._pending_newline = True
        if tag in self.HEADINGS and not self.first_heading:
            self._heading_depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == 'title':
            self._in_title = False
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag in self.HEADINGS and self._heading_depth > 0:
            self._heading_depth -= 1
            if self._heading_depth == 0 and not self.first_heading:
                self.first_heading = _clean(' '.join(self._heading_parts))
                self._heading_parts = []

    def handle_data(self, data):
        if self._in_title:
            self.title += data  # and kept in the text too, as before
        if self._skip_depth > 0:
            return
        if self._heading_depth > 0:
            self._heading_parts.append(data)
        if self._pending_newline and self.parts:
            self.parts.append('\n')
            self._pending_newline = False
        self.parts.append(data)

    def get_text(self):
        return ''.join(self.parts)


def _clean(text):
    return re.sub(r'\s+', ' ', text or '').strip()


def _local(tag):
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _resolve(base_dir, href):
    """Path inside the ZIP of an href relative to base_dir, without the #fragment."""
    href = unquote(href.split('#', 1)[0])
    if not href:
        return ''
    return posixpath.normpath(posixpath.join(base_dir, href)) if base_dir else posixpath.normpath(href)


def _read_opf(zf):
    container = ET.fromstring(zf.read('META-INF/container.xml'))
    ns = {'c': 'urn:oasis:names:tc:opendocument:xmlns:container'}
    rootfile_el = container.find('.//c:rootfile', ns)
    if rootfile_el is None:
        raise ValueError("Invalid EPUB: no rootfile found in container.xml")
    opf_path = rootfile_el.get('full-path')
    opf = ET.fromstring(zf.read(opf_path))
    opf_ns = opf.tag.split('}')[0] + '}' if '}' in opf.tag else ''
    opf_dir = opf_path.rsplit('/', 1)[0] + '/' if '/' in opf_path else ''
    return opf, opf_ns, opf_dir


def _toc_titles(zf, opf, opf_ns, opf_dir):
    """{document path: title} from the EPUB 3 nav document, else the EPUB 2 NCX.

    When several entries point into the same document the first one wins.
    """
    items = opf.findall(f'.//{opf_ns}item')

    # EPUB 3: manifest item with properties="nav", <nav epub:type="toc">
    for item in items:
        if 'nav' not in (item.get('properties') or '').split():
            continue
        nav_path = opf_dir + item.get('href', '')
        try:
            root = ET.fromstring(zf.read(nav_path))
        except (KeyError, ET.ParseError):
            break
        nav_dir = posixpath.dirname(nav_path)
        navs = [n for n in root.iter() if _local(n.tag) == 'nav']
        toc = next((n for n in navs if any(
            _local(k) == 'type' and 'toc' in (v or '').split() for k, v in n.attrib.items())), None)
        toc = toc if toc is not None else (navs[0] if navs else None)
        titles = {}
        if toc is not None:
            for a in toc.iter():
                if _local(a.tag) != 'a' or not a.get('href'):
                    continue
                path = _resolve(nav_dir, a.get('href'))
                title = _clean(''.join(a.itertext()))
                if path and title and path not in titles:
                    titles[path] = title
        if titles:
            return titles
        break

    # EPUB 2: NCX file (spine toc="..." or media-type application/x-dtbncx+xml)
    spine = opf.find(f'.//{opf_ns}spine')
    toc_id = spine.get('toc') if spine is not None else None
    ncx_href = None
    for item in items:
        if (toc_id and item.get('id') == toc_id) or item.get('media-type') == 'application/x-dtbncx+xml':
            ncx_href = item.get('href')
            break
    if not ncx_href:
        return {}
    ncx_path = opf_dir + ncx_href
    try:
        root = ET.fromstring(zf.read(ncx_path))
    except (KeyError, ET.ParseError):
        return {}
    ncx_dir = posixpath.dirname(ncx_path)
    titles = {}
    for point in root.iter():
        if _local(point.tag) != 'navPoint':
            continue
        label = content = None
        for child in point:
            if _local(child.tag) == 'navLabel' and label is None:
                label = _clean(''.join(child.itertext()))
            elif _local(child.tag) == 'content' and content is None:
                content = child.get('src')
        if label and content:
            path = _resolve(ncx_dir, content)
            if path and path not in titles:
                titles[path] = label
    return titles


def extract_epub_chapters(epub_path):
    """Chapters of an EPUB in reading order: [{"title", "text", "title_source"}].

    Only spine documents with text are returned, so joining the texts with a
    blank line gives exactly ``extract_epub_text``.
    """
    with zipfile.ZipFile(epub_path, 'r') as zf:
        opf, opf_ns, opf_dir = _read_opf(zf)

        manifest = {}
        for item in opf.findall(f'.//{opf_ns}item'):
            item_id = item.get('id')
            href = item.get('href')
            media_type = item.get('media-type', '')
            if item_id and href and 'html' in media_type:
                manifest[item_id] = opf_dir + href

        spine_ids = [i.get('idref') for i in opf.findall(f'.//{opf_ns}itemref') if i.get('idref')]

        try:
            toc = _toc_titles(zf, opf, opf_ns, opf_dir)
        except Exception:  # a broken table of contents must not block the book
            toc = {}

        chapters = []
        for item_id in spine_ids:
            href = manifest.get(item_id)
            if href is None:
                continue
            try:
                html_bytes = zf.read(href)
            except KeyError:
                continue
            extractor = _HTMLTextExtractor()
            extractor.feed(html_bytes.decode('utf-8', errors='replace'))
            text = extractor.get_text().strip()
            if not text:
                continue
            title, source = toc.get(posixpath.normpath(unquote(href))), 'toc'
            if not title:
                title, source = extractor.first_heading, 'heading'
            if not title:
                title, source = _clean(extractor.title), 'title'
            if not title:
                title, source = f"Chapter {len(chapters) + 1}", 'number'
            chapters.append({"title": title[:200], "text": text, "title_source": source})
    return chapters


def extract_epub_text(epub_path):
    """Plain text of an EPUB in reading order (chapters separated by a blank line)."""
    return '\n\n'.join(ch["text"] for ch in extract_epub_chapters(epub_path))


def chapter_index(chapters):
    """Metadata saved next to the .txt: title, offsets in the text, length, time."""
    out = []
    pos = 0
    for i, ch in enumerate(chapters):
        n = len(ch["text"])
        out.append({
            "index": i,
            "title": ch["title"],
            "title_source": ch["title_source"],
            "start": pos,
            "end": pos + n,
            "chars": n,
            "minutes": round(n / NARRATION_CHARS_PER_MINUTE, 1),
        })
        pos += n + 2  # the blank line between chapters
    return out


def select_text(full_text, index, selected):
    """The text of the selected chapters only, in book order."""
    keep = sorted(set(selected))
    return '\n\n'.join(full_text[index[i]["start"]:index[i]["end"]] for i in keep)
