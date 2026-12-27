"""The LLM writes the same character as "LENA" and "Lena": it must be one character, in capitals."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

import script_progress  # noqa: E402
import speakers  # noqa: E402
from generate_script import sanitize_speakers  # noqa: E402
from project import ProjectManager  # noqa: E402
from series import SeriesStore  # noqa: E402


def line(speaker, text="Ciao."):
    return {"speaker": speaker, "text": text, "instruct": "Calm."}


def names(entries):
    return [e["speaker"] for e in entries]


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class NamesTest(unittest.TestCase):
    def test_capitals_and_spaces(self):
        self.assertEqual(speakers.speaker_name("  zio   Macon "), "ZIO MACON")
        self.assertEqual(speakers.speaker_name("Niccolò"), "NICCOLÒ")
        self.assertEqual(speakers.speaker_name(None), "")

    def test_german_name_is_still_found_in_the_book(self):
        entries = [line("Voß")]
        self.assertEqual(sanitize_speakers(entries, "da kam voß herein"), {})
        self.assertEqual(sanitize_speakers(entries, "da kam voß herein"), {})
        self.assertNotEqual(names(entries), ["NARRATOR"])

    def test_generation_and_review(self):
        entries = [line("LENA"), line("Lena"), line("narrator"), line("Marco")]
        self.assertEqual(sanitize_speakers(entries, "lena rise."), {"MARCO": 1})
        self.assertEqual(names(entries), ["LENA", "LENA", "NARRATOR", "NARRATOR"])

    def test_generation_saved_by_an_older_version(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.json")
            write(path, {"chunks": [{"index": 1, "status": "done", "entries": [line("Lena"), line("LENA")]},
                                    {"index": 2, "status": "pending", "entries": None}]})
            progress = script_progress.load_progress(path)
            self.assertEqual(names(script_progress.assembled_entries(progress)), ["LENA", "LENA"])


class VoicesTest(unittest.TestCase):
    def test_the_voice_in_capitals_wins(self):
        voices = speakers.normalize_voices({"Lena": {"voice": "a"}, "LENA": {"voice": "b"}, "Ridley": {"voice": "c"}})
        self.assertEqual(voices, {"LENA": {"voice": "b"}, "RIDLEY": {"voice": "c"}})

    def test_aliases(self):
        voices = speakers.normalize_voices({
            "Amma": {"voice": "x", "alias_of": "AMMA"}, "AMMA": {"voice": "a"},
            "JOHN": {"voice": "x", "alias_of": "John"}, "John": {"voice": "j"},
            "ZIO M": {"voice": "x", "alias_of": "Macon"}, "Solo": {"voice": "s", "alias_of": "SOLO"}})
        self.assertEqual(voices["AMMA"], {"voice": "a"})
        self.assertEqual(voices["JOHN"], {"voice": "j"})
        self.assertEqual(voices["ZIO M"]["alias_of"], "MACON")
        self.assertFalse(voices["SOLO"]["alias_of"])


class OpenBookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def test_book_already_open_keeps_its_audio(self):
        write(self.path("annotated_script.json"), [line("LENA"), line("Lena")])
        write(self.path("chunks.json"), [dict(line("Lena"), id=0, status="done", audio_path="voicelines/a.mp3")])
        write(self.path("voice_config.json"), {"Lena": {"voice": "v"}})
        speakers.normalize_working_files(self.root)
        self.assertEqual(names(read(self.path("annotated_script.json"))), ["LENA", "LENA"])
        chunk = read(self.path("chunks.json"))[0]
        self.assertEqual((chunk["speaker"], chunk["status"], chunk["audio_path"]),
                         ("LENA", "done", "voicelines/a.mp3"))
        self.assertEqual(read(self.path("voice_config.json")), {"LENA": {"voice": "v"}})

    def test_files_already_right_are_not_written(self):
        write(self.path("annotated_script.json"), [line("LENA")])
        with open(self.path("chunks.json"), "w") as f:
            f.write("{broken")
        before = os.stat(self.path("annotated_script.json")).st_mtime_ns
        speakers.normalize_working_files(self.root)
        self.assertEqual(os.stat(self.path("annotated_script.json")).st_mtime_ns, before)
        with open(self.path("chunks.json")) as f:
            self.assertEqual(f.read(), "{broken")

    def test_editor(self):
        write(self.path("annotated_script.json"), [line("Lena"), line("LENA")])
        pm = ProjectManager(self.root)
        self.assertEqual(names(pm.load_chunks()), ["LENA"])
        self.assertEqual(pm.update_chunk(0, {"speaker": "Ridley"})["speaker"], "RIDLEY")

    def test_series(self):
        store = SeriesStore(self.root, self.path("scripts"))
        book = [line("LENA"), line("Lena", "Vieni?")]
        write(self.path("scripts", "uno.json"), book)
        write(self.path("scripts", "uno.voice_config.json"), {"Lena": {"voice": "wrong"}, "LENA": {"voice": "right"}})
        sid = store.create("Saga")
        store.set_books(sid, ["uno"])
        self.assertEqual([(c["name"], c["total"], c["voice"]) for c in store.cast(sid)["characters"]],
                         [("LENA", 2, {"voice": "right"})])
        store.load_book(sid, "uno")
        self.assertEqual(names(read(self.path("annotated_script.json"))), ["LENA", "LENA"])
        self.assertEqual(read(self.path("voice_config.json")), {"LENA": {"voice": "right"}})
        # the saved script is as it was, and is still recognized as the open one
        self.assertEqual(read(self.path("scripts", "uno.json")), book)
        self.assertEqual(store.book_of_working_script(["uno"]), "uno")
        store.open_cast(sid)
        self.assertEqual(names(read(self.path("annotated_script.json"))), ["LENA", "LENA"])


if __name__ == "__main__":
    unittest.main()
