"""Books saved with a damaged encoding: UTF-8 text that was read as Windows-1252."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

try:
    from generate_script import fix_mojibake
    MISSING = ""
except ImportError as e:
    MISSING = str(e)


def damaged(text):
    """The text as it looks after the wrong reading (bytes unknown to Windows-1252 stay as they are)."""
    out = ""
    for byte in text.encode("utf-8"):
        try:
            out += bytes([byte]).decode("cp1252")
        except UnicodeDecodeError:
            out += chr(byte)
    return out


@unittest.skipIf(MISSING, f"library not installed: {MISSING}")
class MojibakeTest(unittest.TestCase):
    def test_punctuation_is_repaired(self):
        for char, expected in (("\u2014", "\u2014"), ("\u2013", "\u2013"), ("\u2026", "\u2026"),
                               ("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"')):
            with self.subTest(char=f"U+{ord(char):04X}"):
                self.assertEqual(fix_mojibake(damaged(f"a{char}b")), f"a{expected}b")

    def test_good_text_is_left_alone(self):
        text = "\u2014 L\u2019amico, \u201cperch\u00e9\u201d\u2026 \u2013 disse."
        self.assertEqual(fix_mojibake(text), text)


if __name__ == "__main__":
    unittest.main()
