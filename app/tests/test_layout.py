"""Folders of the project: old installs are moved to data/ and output/ without losing anything."""
import json
import os
import re
import socket
import sys
import tempfile
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(APP)
sys.path.insert(0, APP)

import old_layout  # noqa: E402
import paths  # noqa: E402


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        with socket.socket() as s:  # a port nobody is listening on
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

    def write(self, path, content="x"):
        full = os.path.join(self.root, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return full

    def files(self):
        """{relative path: content} of every file."""
        found = {}
        for folder, _, names in os.walk(self.root):
            for name in names:
                full = os.path.join(folder, name)
                with open(full, encoding="utf-8") as f:
                    found[os.path.relpath(full, self.root).replace(os.sep, "/")] = f.read()
        return found

    def migrate(self):
        return old_layout.migrate(self.root, self.port)

    def test_everything_moves(self):
        moves = {
            "chunks.json": "data/chunks.json",
            "chunks.json.corrupt-12": "data/chunks.json.corrupt-12",
            "voice_config.json": "data/voice_config.json",
            "app/config.json": "data/config.json",
            "app/uploads/book.txt": "data/uploads/book.txt",
            "voicelines/line_1.mp3": "data/voicelines/line_1.mp3",
            "Voci/Mario/Woman1/ref.wav": "data/Voci/Mario/Woman1/ref.wav",
            "series/moon.json": "data/series/moon.json",
            "logs/crash.log": "data/logs/crash.log",
            "logs/llm_responses.log.1": "data/logs/llm_responses.log.1",
        }
        for i, old in enumerate(moves):
            self.write(old, str(i))
        for other in ("logs/api/start.js/latest", "app/app.py", "README_CN.md"):  # not ours to move
            self.write(other, "other")
        self.migrate()
        expected = {new: str(i) for i, new in enumerate(moves.values())}
        expected.update({n: "other" for n in ("logs/api/start.js/latest", "app/app.py", "README_CN.md")})
        self.assertEqual(self.files(), expected)
        self.assertFalse(os.path.exists(os.path.join(self.root, "voicelines")))
        self.assertEqual(self.migrate(), [])

    def test_old_empty_folders_go_away(self):
        for name in ("lora_models", "app/uploads", "logs", "my_folder"):
            os.makedirs(os.path.join(self.root, name))
        self.assertEqual(self.migrate(), [])
        self.assertEqual(sorted(os.listdir(self.root)), ["app", "my_folder"])
        self.assertEqual(os.listdir(os.path.join(self.root, "app")), [])

    def test_audiobooks_get_their_date(self):
        for name in ("cloned_audiobook.mp3", "audiobook.m4b", "audacity_export.zip"):
            os.utime(self.write(name, name), (1796300000, 1796300000))
        self.migrate()
        self.assertEqual(self.files(), {
            "output/audiobook_2026-12-03.mp3": "cloned_audiobook.mp3",
            "output/audiobook_2026-12-03.m4b": "audiobook.m4b",
            "output/audiobook_2026-12-03.zip": "audacity_export.zip"})

    def test_nothing_is_overwritten(self):
        self.write("scripts/a.json", "old")
        self.write("data/scripts/a.json", "new")
        self.write("chunks.json", "old")
        self.write("data/chunks.json", "new")
        before = self.files()
        self.migrate()
        self.assertEqual(self.files(), before)

    def test_empty_destination_folder(self):
        self.write("scripts/a.json", "old")
        os.makedirs(os.path.join(self.root, "data", "scripts"))
        self.migrate()
        self.assertEqual(self.files(), {"data/scripts/a.json": "old"})

    def test_saved_paths_of_the_uploaded_book(self):
        """state.json and script_progress.json hold absolute paths."""
        book = self.write("app/uploads/book.txt", "text")
        self.write("state.json", json.dumps({"input_file_path": book, "chapter_selection": [1]}))
        self.write("script_progress.json", json.dumps({"source_file": book, "chunks": []}))
        self.migrate()
        files = self.files()
        moved = os.path.join(self.root, "data", "uploads", "book.txt")
        self.assertEqual(json.loads(files["data/state.json"]), {"input_file_path": moved, "chapter_selection": [1]})
        self.assertEqual(json.loads(files["data/script_progress.json"])["source_file"], moved)

    def test_old_docker_folders(self):
        """The old docker-compose.yml kept the voicelines in data/output, the settings in data/config."""
        self.write("data/output/line_1.mp3", "line")
        self.write("data/config/config.json", "{}")
        self.migrate()
        self.assertEqual(self.files(), {"data/voicelines/line_1.mp3": "line", "data/config.json": "{}"})

    def test_locked_file_stops_the_start_and_the_next_one_goes_on(self):
        self.write("chunks.json", "lines")
        self.write("voice_config.json", "voices")
        real = os.rename

        def rename(old, new):
            if old.endswith("chunks.json"):
                raise PermissionError(13, "in use")
            real(old, new)

        with mock.patch.object(old_layout.os, "rename", rename), mock.patch.object(old_layout.time, "sleep"):
            with self.assertRaises(SystemExit):
                self.migrate()
        self.migrate()
        self.assertEqual(self.files(), {"data/chunks.json": "lines", "data/voice_config.json": "voices"})

    def test_running_server_keeps_its_files(self):
        self.write("chunks.json")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            with self.assertRaises(SystemExit):
                old_layout.migrate(self.root, s.getsockname()[1])
        self.assertEqual(list(self.files()), ["chunks.json"])


class OutputNameTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(paths, "OUTPUT_DIR", os.path.join(self.tmp.name, "output"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_name_and_date(self):
        path = paths.new_output("la19", ".mp3")
        self.assertRegex(os.path.basename(path), r"^la19_\d{4}-\d\d-\d\d\.mp3$")
        self.assertTrue(os.path.isdir(paths.OUTPUT_DIR))

    def test_names_that_are_not_file_names(self):
        for name, clean in (('Perché? "Sì" <1/2>: a\\b|c*', "Perché Sì 12 abc"), ("..", "audiobook"),
                            ("", "audiobook"), (None, "audiobook"), ("x" * 300, "x" * 100), ("It (King). ", "It (King)")):
            with self.subTest(name=name):
                found = os.path.basename(paths.new_output(name, ".m4b"))
                self.assertEqual(re.sub(r"_\d{4}-\d\d-\d\d\.m4b$", "", found), clean)

    def test_latest_output(self):
        self.assertIsNone(paths.latest_output(".mp3"))
        os.makedirs(paths.OUTPUT_DIR)
        for i, name in enumerate(("b_2026-01-01.mp3", "a_2026-01-02.mp3", "c.m4b", "a.tmp.mp3")):
            path = os.path.join(paths.OUTPUT_DIR, name)
            open(path, "w").close()
            os.utime(path, (1000 + i, 1000 + i))
        self.assertEqual(os.path.basename(paths.latest_output(".mp3")), "a_2026-01-02.mp3")


class ProjectFolderTest(unittest.TestCase):
    def test_the_launchers_point_to_existing_files(self):
        for launcher in ("install", "start"):
            with open(os.path.join(PROJECT, "pinokio", launcher + ".js"), encoding="utf-8") as f:
                for path in re.findall(r'path: "([^"]+)"', f.read()):
                    self.assertTrue(os.path.isfile(os.path.join(PROJECT, "pinokio", path, "app.py")), launcher)
        with open(os.path.join(PROJECT, "install", "requirements.txt"), encoding="utf-8") as f:
            included = re.search(r"^-r (\S+)", f.read(), re.M).group(1)
        self.assertTrue(os.path.isfile(os.path.join(PROJECT, "install", included)))
        for script in ("windows_cuda.bat", "windows_rocm.bat"):
            with open(os.path.join(PROJECT, "install", script), encoding="utf-8") as f:
                used = re.findall(r"-r (\S*requirements\.txt)", f.read())
            self.assertTrue(used)
            for path in used:
                self.assertTrue(os.path.isfile(os.path.join(APP, *path.split("\\"))), path)

    def test_docker_copies_existing_files(self):
        with open(os.path.join(PROJECT, "install", "docker", "Dockerfile"), encoding="utf-8") as f:
            for source in re.findall(r"^COPY (\S+)", f.read(), re.M):
                self.assertTrue(os.path.exists(os.path.join(PROJECT, source)), source)


if __name__ == "__main__":
    unittest.main()
