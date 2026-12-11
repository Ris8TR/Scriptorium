"""Chapter parsing of EPUB files (app/epub_book.py). Stdlib only."""
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

from epub_book import (chapter_index, extract_epub_chapters, extract_epub_text,  # noqa: E402
                       select_text)

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def xhtml(body, title=""):
    head = f"<title>{title}</title>" if title else ""
    return (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
            f'<head>{head}</head><body>{body}</body></html>')


def make_epub(path, docs, nav=None, ncx=None):
    """docs: [(file name, xhtml)] in spine order."""
    items = "".join(f'<item id="d{i}" href="text/{n}" media-type="application/xhtml+xml"/>'
                    for i, (n, _) in enumerate(docs))
    spine_toc = ""
    if nav:
        items += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    if ncx:
        items += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        spine_toc = ' toc="ncx"'
    refs = "".join(f'<itemref idref="d{i}"/>' for i in range(len(docs)))
    opf = (f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
           f'<manifest>{items}</manifest><spine{spine_toc}>{refs}</spine></package>')
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", opf)
        for name, html in docs:
            zf.writestr(f"OEBPS/text/{name}", html)
        if nav:
            zf.writestr("OEBPS/nav.xhtml", nav)
        if ncx:
            zf.writestr("OEBPS/toc.ncx", ncx)


DOCS = [
    ("cover.xhtml", xhtml('<img src="cover.jpg"/>')),  # no text: not a chapter
    ("ch1.xhtml", xhtml("<h1>One</h1><p>First paragraph.</p><p>Second.</p>", "Book")),
    ("ch2.xhtml", xhtml("<h2>Two <em>B</em></h2><p>More text.</p>", "Book")),
    ("ch3.xhtml", xhtml("<p>No heading here.</p>", "Doc title")),
    ("ch4.xhtml", xhtml("<p>Nothing at all.</p>")),
]


class EpubChaptersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "book.epub")

    def tearDown(self):
        self.tmp.cleanup()

    def titles(self):
        return [(c["title"], c["title_source"]) for c in extract_epub_chapters(self.path)]

    def test_epub3_nav(self):
        nav = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
               '<nav epub:type="landmarks"><ol><li><a href="text/ch3.xhtml">Landmark</a></li></ol></nav>'
               '<nav epub:type="toc"><ol>'
               '<li><a href="text/ch1.xhtml">Chapter One</a></li>'
               '<li><a href="text/ch1.xhtml#part2">Ignored, same file</a></li>'
               '<li><a href="text/ch%202.xhtml">Wrong file</a></li>'
               '<li><a href="text/ch2.xhtml#start"><span>Chapter</span> Two</a></li>'
               '</ol></nav></body></html>')
        make_epub(self.path, DOCS, nav=nav)
        self.assertEqual(self.titles(), [
            ("Chapter One", "toc"), ("Chapter Two", "toc"),
            ("Doc title", "title"), ("Chapter 4", "number")])

    def test_epub2_ncx(self):
        ncx = ('<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>'
               '<navPoint id="p1"><navLabel><text>Prologue</text></navLabel><content src="text/ch1.xhtml"/>'
               '<navPoint id="p1b"><navLabel><text>Nested</text></navLabel><content src="text/ch3.xhtml#x"/></navPoint>'
               '</navPoint></navMap></ncx>')
        make_epub(self.path, DOCS, ncx=ncx)
        self.assertEqual(self.titles(), [
            ("Prologue", "toc"), ("Two B", "heading"), ("Nested", "toc"), ("Chapter 4", "number")])

    def test_headings_and_titles_without_toc(self):
        make_epub(self.path, DOCS)
        self.assertEqual(self.titles(), [
            ("One", "heading"), ("Two B", "heading"), ("Doc title", "title"), ("Chapter 4", "number")])

    def test_plain_text_unchanged(self):
        """Same text as the original converter: block tags become new lines, <title> text is kept."""
        make_epub(self.path, DOCS)
        self.assertEqual(extract_epub_text(self.path), "\n\n".join([
            "Book\nOne\nFirst paragraph.\nSecond.",
            "Book\nTwo B\nMore text.",
            "Doc title\nNo heading here.",
            "Nothing at all.",
        ]))

    def test_index_and_selection(self):
        make_epub(self.path, DOCS)
        chapters = extract_epub_chapters(self.path)
        text = extract_epub_text(self.path)
        index = chapter_index(chapters)
        for entry, ch in zip(index, chapters):
            self.assertEqual(text[entry["start"]:entry["end"]], ch["text"])
            self.assertEqual(entry["chars"], len(ch["text"]))
        self.assertEqual(select_text(text, index, [3, 1, 1]),
                         chapters[1]["text"] + "\n\n" + chapters[3]["text"])
        self.assertEqual(select_text(text, index, range(len(index))), text)


if __name__ == "__main__":
    unittest.main()
