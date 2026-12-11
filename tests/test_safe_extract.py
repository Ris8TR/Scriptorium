"""Zip Slip protection of the LoRA dataset upload (app/utils.py safe_extract_zip). Stdlib only."""
import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

from utils import safe_extract_zip  # noqa: E402


def make_zip(entries):
    """entries: [(name, text)] -> open ZipFile in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in entries:
            zf.writestr(zipfile.ZipInfo(name), text)
    buf.seek(0)
    return zipfile.ZipFile(buf, "r")


class SafeExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = os.path.join(self.tmp.name, "dataset")
        os.makedirs(self.dest)

    def tearDown(self):
        self.tmp.cleanup()

    def listing(self):
        out = []
        for base, _dirs, files in os.walk(self.tmp.name):
            out += [os.path.relpath(os.path.join(base, f), self.tmp.name).replace("\\", "/") for f in files]
        return sorted(out)

    def test_normal_nested_zip(self):
        safe_extract_zip(make_zip([
            ("my_set/metadata.jsonl", "{}\n"),
            ("my_set/wavs/a.wav", "RIFF"),
            ("readme.txt", "hi"),
        ]), self.dest)
        self.assertEqual(self.listing(), [
            "dataset/my_set/metadata.jsonl", "dataset/my_set/wavs/a.wav", "dataset/readme.txt"])

    def test_dot_dot_traversal(self):
        for name in ("../../evil.py", "wavs/../../evil.py", "..\\evil.py"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    safe_extract_zip(make_zip([(name, "x")]), self.dest)
        self.assertEqual(self.listing(), [])

    def test_absolute_path(self):
        for name in ("/tmp/evil.py", "C:/Windows/evil.py", "C:evil.py", "\\\\server\\share\\evil.py"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    safe_extract_zip(make_zip([(name, "x")]), self.dest)
        self.assertEqual(self.listing(), [])

    def test_traversal_after_valid_entries(self):
        """Nothing is written when a bad entry comes after good ones."""
        with self.assertRaises(ValueError):
            safe_extract_zip(make_zip([
                ("metadata.jsonl", "{}\n"),
                ("wavs/a.wav", "RIFF"),
                ("../evil.py", "x"),
            ]), self.dest)
        self.assertEqual(self.listing(), [])

    def test_inner_dot_dot_that_stays_inside(self):
        safe_extract_zip(make_zip([("wavs/../metadata.jsonl", "{}\n")]), self.dest)
        files = self.listing()
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("dataset/"), files)


if __name__ == "__main__":
    unittest.main()
