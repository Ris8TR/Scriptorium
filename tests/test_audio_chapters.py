"""Chapters of the audio (app/audio_chapters.py). Stdlib only."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import audio_chapters as ac  # noqa: E402

BOOK = [
    ("Part one", "toc", "PART ONE"),
    ("1", "toc", "1\n\nThe old house\n\nThe house at the end of the road had been empty for years.\n\n"
                 "\"Nobody lives there any more,\" said Anna, looking at the broken windows. \"Nobody at all.\"\n\nYes."),
    ("2", "toc", "2\n\nA light in the window\n\nThat night a yellow light moved slowly behind the curtains.\n\n"
                 "Paul woke his sister and they watched it from the garden without saying a word.\n\nYes."),
    ("3", "toc", "3\n\nThe visitor\n\nIn the morning a tall stranger knocked three times at their door."),
]


def book(entries=BOOK):
    return [{"index": i, "title": ac.chapter_title(t, text, src), "text": text}
            for i, (t, src, text) in enumerate(entries)]


class Titles(unittest.TestCase):
    def test_number_gets_the_title_below(self):
        self.assertEqual([c["title"] for c in book()],
                         ["Part one", "1. The old house", "2. A light in the window", "3. The visitor"])

    def test_number_followed_by_prose_or_dialogue_stays_a_number(self):
        self.assertEqual(ac.chapter_title("4", "4\n\nShe opened the door."), "4")
        self.assertEqual(ac.chapter_title("4", "4\n\n— Who is there"), "4")
        self.assertEqual(ac.chapter_title("4", "4\n\n“Who is there?” she said"), "4")

    def test_quoted_title(self):
        self.assertEqual(ac.chapter_title("17", "17\n\n“The Book of Stars”\n\nText"), "17. “The Book of Stars”")

    def test_chapter_missing_from_the_toc(self):
        self.assertEqual(ac.chapter_title("Chapter 13", "3\n\nIn this life\n\nText", "number"), "3. In this life")
        self.assertEqual(ac.chapter_title("Chapter 7", "To our fathers,\n\nwith love", "number"), "To our fathers")

    def test_real_titles_are_kept(self):
        self.assertEqual(ac.chapter_title("Sugar and salt", "Sugar and salt\n\nText"), "Sugar and salt")


class Headings(unittest.TestCase):
    def test_numbers_in_digits_and_words(self):
        for text in ("Chapter two", "7 Crossword", "Eleven. Darker things", "Thirty-nine", "Trentanove",
                     "Ventitré", "Treinta y dos", "Einundzwanzig", "Kapitel 3"):
            self.assertTrue(ac.is_heading(text), text)

    def test_prose_is_not_a_heading(self):
        for text in ("One of them smiled", "Uno sprazzo di cielo", "Sei sicuro?", "", "She left."):
            self.assertFalse(ac.is_heading(text), text)


class Align(unittest.TestCase):
    LINES = [
        "PART ONE",
        "1 The old house",
        "The house at the end of the road had been empty for years.",
        "Nobody lives there any more.",
        "Nobody at all.",
        "Yes.",
        "Two. A light in the window",
        "That night a yellow light moved slowly behind the curtains.",
        "Paul woke his sister and they watched it from the garden without saying a word.",
        "Yes.",
        "3 The visitor",
        "In the morning a tall stranger knocked three times at their door.",
    ]

    def test_every_line_gets_its_chapter(self):
        path, match = ac.align(self.LINES, book())
        self.assertEqual(path, [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3])
        self.assertGreater(match, 0.9)

    def test_chapters_left_out_of_the_script_are_skipped(self):
        path, _ = ac.align(self.LINES[1:6] + self.LINES[10:], book())
        self.assertEqual(path, [1, 1, 1, 1, 1, 3, 3])

    def test_edited_and_empty_lines_follow_their_neighbours(self):
        lines = list(self.LINES)
        lines[4] = "Something the user wrote by hand here."
        lines.insert(8, "")
        path, _ = ac.align(lines, book())
        self.assertEqual(path, [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 3, 3])

    def test_another_book_does_not_match(self):
        _, match = ac.align(["Call me Ishmael, some years ago, never mind how long precisely."], book())
        self.assertLess(match, ac.MIN_MATCH)


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        text, index, pos = "", [], 0
        for i, (title, src, body) in enumerate(BOOK):
            index.append({"index": i, "title": title, "title_source": src, "start": pos, "end": pos + len(body)})
            text += ("\n\n" if i else "") + body
            pos += len(body) + 2
        self.txt = os.path.join(self.root, "book.txt")
        with open(self.txt, "w", encoding="utf-8") as f:
            f.write(text)
        chapters = os.path.join(self.root, "book.chapters.json")
        with open(chapters, "w", encoding="utf-8") as f:
            json.dump({"text_file": "book.txt", "chapters": index}, f)
        with open(os.path.join(self.root, "state.json"), "w", encoding="utf-8") as f:
            json.dump({"input_file_path": self.txt, "chapters_path": chapters}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def test_assign_saves_the_chapters_and_keeps_renamed_titles(self):
        self.assertEqual(ac.assign(self.root, Align.LINES), [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3])
        self.assertTrue(ac.rename(self.root, 1, "  The   house "))
        self.assertFalse(ac.rename(self.root, 99, "x"))
        ac.assign(self.root, Align.LINES)
        self.assertEqual(ac.titles(self.root)[1], "The house")

    def test_saved_chapters_work_without_the_uploaded_book(self):
        ac.assign(self.root, Align.LINES)
        os.remove(os.path.join(self.root, "state.json"))
        self.assertIsNotNone(ac.assign(self.root, Align.LINES))

    def test_script_of_another_book_has_no_chapters(self):
        self.assertIsNone(ac.assign(self.root, ["Call me Ishmael, some years ago, never mind how long."]))

    def test_replace_file(self):
        ac.assign(self.root, Align.LINES)
        side, other = os.path.join(self.root, ac.SIDECAR_NAME), os.path.join(self.root, "saved.chapters.json")
        ac.replace_file(side, other)
        self.assertEqual(len(ac.load_sidecar(other)), 4)
        ac.replace_file(os.path.join(self.root, "missing.json"), side)
        self.assertFalse(os.path.exists(side))


class Markers(unittest.TestCase):
    def test_chapters_are_contiguous(self):
        spans = [(1, 0, 900), (1, 1000, 1900), (None, 2000, 2500), (2, 3000, 3900), (3, 4000, 5000)]
        self.assertEqual(ac.markers(spans, {1: "One", 2: "Two", 3: ""}),
                         [("One", 0, 3000), ("Two", 3000, 4000), ("Chapter 3", 4000, 5000)])

    def test_no_audio(self):
        self.assertEqual(ac.markers([], {}), [])


if __name__ == "__main__":
    unittest.main()
