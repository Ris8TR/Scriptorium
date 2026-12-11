"""Chatterbox integration helpers (app/chatterbox_worker.py, app/chatterbox_backend.py). Stdlib only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import chatterbox_backend  # noqa: E402
from chatterbox_worker import MAX_CHARS, split_text  # noqa: E402


class SplitTextTest(unittest.TestCase):
    def test_short_text_is_kept(self):
        self.assertEqual(split_text("  Ciao,   Ethan.  "), ["Ciao, Ethan."])

    def test_long_text_splits_at_sentence_ends(self):
        text = " ".join(f"Frase numero {i}, abbastanza lunga da contare qualcosa." for i in range(20))
        parts = split_text(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= MAX_CHARS for p in parts), [len(p) for p in parts])
        self.assertTrue(all(p.endswith(".") for p in parts))
        self.assertEqual(" ".join(parts), text)

    def test_one_huge_sentence_is_cut(self):
        text = "parola, " * 120 + "fine."
        parts = split_text(text)
        self.assertTrue(all(len(p) <= MAX_CHARS for p in parts), [len(p) for p in parts])
        self.assertEqual(" ".join(parts).split(), text.split())

    def test_dialogue_marks(self):
        text = ("«Sei sicura che sia qui?» chiese lui. " * 10).strip()
        self.assertEqual(" ".join(split_text(text)), text)


class BackendTest(unittest.TestCase):
    def test_language_codes(self):
        self.assertEqual(chatterbox_backend.language_code("Italian"), "it")
        self.assertEqual(chatterbox_backend.language_code("German"), "de")
        self.assertIsNone(chatterbox_backend.language_code("Auto"))

    def test_python_path(self):
        self.assertEqual(chatterbox_backend.python_path({"chatterbox_python": "/x/python"}), "/x/python")
        self.assertTrue(chatterbox_backend.python_path({}).startswith(chatterbox_backend.APP_DIR))

    def test_missing_environment_is_reported(self):
        worker = chatterbox_backend.ChatterboxWorker("/nonexistent/python")
        with self.assertRaises(chatterbox_backend.ChatterboxError):
            worker.generate("Ciao.", "ref.wav", "out.wav")


if __name__ == "__main__":
    unittest.main()
