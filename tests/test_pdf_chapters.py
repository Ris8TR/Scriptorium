"""Text and chapters of PDF files (app/pdf_book.py), on small PDFs written here."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

try:
    import pypdfium2  # noqa: F401
    MISSING = ""
except ImportError as e:
    MISSING = str(e)

from pdf_book import extract_pdf_chapters  # noqa: E402


def make_pdf(path, pages, outline=()):
    """pages: lists of (x, y, size, text); outline: (title, page number, level)."""
    objects = {}
    first_page = 4
    kids = " ".join(f"{first_page + 2 * i} 0 R" for i in range(len(pages)))
    objects[2] = f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>".encode()
    objects[3] = b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>"
    for i, lines in enumerate(pages):
        n = first_page + 2 * i
        objects[n] = (f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F 3 0 R>>>>"
                      f"/Contents {n + 1} 0 R>>").encode()
        body = b""
        for x, y, size, text in lines:
            raw = text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
            body += f"BT /F {size} Tf {x} {y} Td (".encode() + raw + b") Tj ET\n"
        objects[n + 1] = b"<</Length %d>>stream\n%s\nendstream" % (len(body), body)
    catalog = "<</Type/Catalog/Pages 2 0 R"
    if outline:
        root = first_page + 2 * len(pages)
        ids = [root + 1 + i for i in range(len(outline))]
        parents, stack = [], []
        for i, (_, _, level) in enumerate(outline):
            stack = stack[:level]
            parents.append(stack[-1] if stack else None)
            stack.append(i)
        def children(p):
            return [i for i, q in enumerate(parents) if q == p]
        for i, (title, page, _) in enumerate(outline):
            family, kids_ = children(parents[i]), children(i)
            k = family.index(i)
            d = f"<</Title({title})/Parent {root if parents[i] is None else ids[parents[i]]} 0 R/Dest[{first_page + 2 * page} 0 R/Fit]"
            d += f"/Prev {ids[family[k - 1]]} 0 R" if k else ""
            d += f"/Next {ids[family[k + 1]]} 0 R" if k + 1 < len(family) else ""
            d += f"/First {ids[kids_[0]]} 0 R/Last {ids[kids_[-1]]} 0 R/Count {len(kids_)}" if kids_ else ""
            objects[ids[i]] = (d + ">>").encode("cp1252")
        top = children(None)
        objects[root] = f"<</Type/Outlines/First {ids[top[0]]} 0 R/Last {ids[top[-1]]} 0 R/Count {len(top)}>>".encode()
        catalog += f"/Outlines {root} 0 R"
    objects[1] = (catalog + ">>").encode()
    out, offsets = b"%PDF-1.4\n", {}
    for n in sorted(objects):
        offsets[n] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (n, objects[n])
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offsets[n] for n in sorted(objects))
    out += b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    with open(path, "wb") as f:
        f.write(out)


FULL = "Questa riga arriva fino al margine destro della pagina stampata"  # 63 characters
WORDS = "alfa beta gamma delta epsilon zeta eta theta iota kappa".split()


def prose(y, n, seed):
    """n paragraphs of two full lines and a short one, as in a printed novel."""
    out = []
    for i in range(n):
        tag = f"{WORDS[seed % 10]} {WORDS[i % 10]}"
        out += [(82, y, 11, FULL), (70, y - 14, 11, FULL + " a"), (70, y - 28, 11, f"e qui finisce {tag}.")]
        y -= 42
    return out


@unittest.skipIf(MISSING, f"library not installed: {MISSING}")
class PdfChaptersTest(unittest.TestCase):
    def read(self, pages, outline=()):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "book.pdf")
            make_pdf(path, pages, outline)
            return extract_pdf_chapters(path)

    def test_lines_become_paragraphs(self):
        text = self.read([[(82, 700, 11, FULL), (70, 686, 11, "e continua con una parola spez-"), (70, 672, 11, "zata qui."),
                           (82, 658, 11, "\u2014 Perch\u00e9? \u2014 chiese."), (82, 644, 11, "Fine.")]])[0]["text"]
        self.assertEqual(text.split("\n\n"), [
            FULL + " e continua con una parola spezzata qui.", "\u2014 Perch\u00e9? \u2014 chiese.", "Fine."])

    def test_paragraph_goes_on_to_the_next_page(self):
        text = self.read([[(82, 700, 11, FULL), (70, 686, 11, FULL)], [(70, 780, 11, "e continua qui."), (82, 766, 11, "Nuovo.")]])
        self.assertEqual(text[0]["text"], f"{FULL} {FULL} e continua qui.\n\nNuovo.")

    def test_sentence_is_not_divided_by_the_layout(self):
        text = self.read([[(82, 700, 11, FULL), (70, 660, 11, "e continua piano"), (95, 646, 14, "fino in fondo."),
                           (82, 632, 11, "Nuovo.")] + prose(600, 10, 1)])[0]["text"]
        self.assertTrue(text.startswith(FULL + " e continua piano fino in fondo.\n\nNuovo.\n\n"), text[:160])

    def test_page_numbers_and_running_heads_are_dropped(self):
        pages = [[(200, 810, 9, "Il mio libro")] + prose(760, 5, i) + [(290, 30, 9, str(i + 7))] for i in range(6)]
        text = "\n".join(c["text"] for c in self.read(pages))
        self.assertNotIn("Il mio libro", text)
        self.assertNotRegex(text, r"\d")
        self.assertEqual(text.count("e qui finisce"), 30)

    def test_running_heads_with_the_chapter_name(self):
        pages = []
        for chapter in (1, 2):
            pages.append([(70, 700, 11, f"Capitolo {chapter}")] + prose(660, 10, chapter))
            pages += [[(220, 810, 9, f"Capitolo {chapter}")] + prose(760, 10, chapter + i) for i in range(1, 5)]
        got = self.read(pages)
        self.assertEqual([c["title"] for c in got], ["Capitolo 1", "Capitolo 2"])
        self.assertEqual([c["text"].count("e qui finisce") for c in got], [50, 50])

    def test_chapters_from_the_outline(self):
        pages = [prose(760, 12, i) for i in range(6)]
        got = self.read(pages, [("Parte prima", 1, 0), ("Casa", 1, 1), ("Il fiume", 3, 1), ("Parte seconda", 4, 0), ("Ombre", 4, 1)])
        self.assertEqual([c["title"] for c in got][1:], ["Parte prima - Casa", "Il fiume", "Parte seconda - Ombre"])
        self.assertEqual([c["text"].count("e qui finisce") for c in got], [12, 24, 12, 24])
        self.assertTrue(all(c["title_source"] == "toc" for c in got[1:]))

    def test_chapters_from_written_headings(self):
        pages = [[(70, 760, 11, "Parte prima."), (70, 740, 11, "CAPITOLO 1"), (70, 720, 11, "Dopo il festival")] + prose(690, 10, 1),
                 prose(760, 12, 2),
                 [(70, 760, 11, "CAPITOLO 2. Il ritorno")] + prose(720, 10, 3)
                 + [(70, 290, 11, FULL), (70, 276, 11, "Parte di loro resta a casa e non torna."), (70, 262, 11, "parte seconda.")],
                 [(70, 760, 11, "Epilogo")] + prose(720, 10, 4)]
        got = self.read(pages)
        self.assertEqual([c["title"] for c in got], ["Parte prima - CAPITOLO 1 - Dopo il festival", "CAPITOLO 2. Il ritorno", "Epilogo"])
        self.assertTrue(got[0]["text"].startswith("Parte prima.\n\nCAPITOLO 1\n\nDopo il festival\n\n"))

    def test_chapters_from_large_type(self):
        pages = [[(70, 700, 20, title)] + prose(640, 12, i) for i, title in enumerate(["Casa", "Il fiume", "Un inno"])]
        self.assertEqual([c["title"] for c in self.read(pages)], ["Casa", "Il fiume", "Un inno"])

    def test_printed_index_is_not_a_chapter(self):
        index = [(70, 760, 11, "Indice")] + [(70, 740 - 14 * i, 11, f"Capitolo {i + 1} ........ {i * 10 + 5}") for i in range(4)]
        index += [(70, 600 - 14 * i, 11, f"Capitolo {i + 1}") for i in range(4)]
        pages = [index] + [[(70, 760, 11, f"Capitolo {i + 1}")] + prose(720, 12, i) for i in range(4)]
        self.assertEqual([c["title"] for c in self.read(pages)][-4:], [f"Capitolo {i + 1}" for i in range(4)])
        self.assertLessEqual(len(self.read(pages)), 5)

    def test_book_without_chapters(self):
        got = self.read([prose(760, 12, 1), prose(760, 12, 2)])
        self.assertEqual(len(got), 1)

    def test_scanned_pdf_is_explained(self):
        with self.assertRaisesRegex(ValueError, "scan"):
            self.read([[], []])

    def test_not_a_pdf(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x.pdf")
            with open(path, "wb") as f:
                f.write(b"hello")
            with self.assertRaises(ValueError):
                extract_pdf_chapters(path)


if __name__ == "__main__":
    unittest.main()
