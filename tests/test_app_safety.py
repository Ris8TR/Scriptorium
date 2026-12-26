"""Names in requests, settings, jobs and line/audio pairing, on a throw-away copy of the app.

The app keeps its data next to its code, so app/ is copied to a temporary
folder and imported from there: no test touches the real books or settings.
Skipped when the web libraries are not installed. No GPU, model or LLM needed.
"""
import contextlib
import importlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import wave

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
sys.path.insert(0, APP)

from utils import config_path, safe_child  # noqa: E402

try:
    import aiofiles, fastapi, numpy, openai, pydub, soundfile  # noqa: E401,F401
    from fastapi.testclient import TestClient
    MISSING = ""
except (ImportError, RuntimeError) as e:
    MISSING = str(e)


class SafeChildTest(unittest.TestCase):
    def test_plain_names(self):
        for name in ("book.txt", "La 18ª luna.epub", "..hidden", "a..b"):
            self.assertEqual(safe_child("root", name), os.path.join(os.path.abspath("root"), name))

    def test_refused_names(self):
        bad = ["", None, ".", "..", "../x", "..\\x", "a/b", "a\\b", "/etc/passwd", "C:\\x", "a\0b", ".. ", "...", " "]
        if os.name == "nt":
            bad += ["C:x", "file.txt:stream", "NUL"]
        for name in bad:
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_child("root", name)


class ConfigPathTest(unittest.TestCase):
    def test_scripts_use_the_shared_path(self):
        """Docker keeps the settings elsewhere: no script may look for config.json by itself."""
        for script in ("generate_script.py", "review_script.py", "generate_personas.py"):
            with open(os.path.join(APP, script), encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r'__file__\), "config\.json"', script)

    def test_environment_variable(self):
        old = os.environ.get("ALEXANDRIA_CONFIG_PATH")
        try:
            os.environ["ALEXANDRIA_CONFIG_PATH"] = "/data/config.json"
            self.assertEqual(config_path(), "/data/config.json")
            del os.environ["ALEXANDRIA_CONFIG_PATH"]
            self.assertEqual(config_path(), os.path.join(APP, "config.json"))
        finally:
            os.environ.pop("ALEXANDRIA_CONFIG_PATH", None)
            if old is not None:
                os.environ["ALEXANDRIA_CONFIG_PATH"] = old


class PageEscapingTest(unittest.TestCase):
    def test_values_from_books_and_llm_are_escaped(self):
        with open(os.path.join(APP, "static", "index.html"), encoding="utf-8") as f:
            page = f.read()
        raw = re.findall(r"""(?:value|src)="[^"$]*\$\{(?!escapeHtml)[^}]*"""
                         r"""(?:ref_text|ref_audio|description|character_style|audio_url|audio_path|emotion)\b[^}]*\}""", page)
        self.assertEqual(raw, [])
        self.assertNotRegex(page, r"on\w+='\w+\(\$\{JSON\.stringify")
        self.assertNotRegex(page, r">\$\{(?:v|m|p|file)\.name\}")


class FakeEngine:
    """Writes one second of sound per character, so the length tells which text was spoken."""
    mode = "fake"
    during = None  # called while the audio is "being generated"

    def _write(self, path, text):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\1\2" * 8000 * len(text))
        if self.during:
            hook, self.during = self.during, None
            hook()

    def generate_voice(self, text, instruct, speaker, voice_config, path):
        self._write(path, text)
        return True

    def generate_batch(self, chunks, voice_config, root, seed):
        for c in chunks:
            self._write(os.path.join(root, f"temp_batch_{c['index']}.wav"), c["text"])
        return {"completed": [c["index"] for c in chunks], "failed": []}

    def unload_models(self):
        return []


@unittest.skipIf(MISSING, f"web libraries not installed: {MISSING}")
class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix="scriptorium_test_"))
        app_dir = os.path.join(cls.root, "app")
        os.makedirs(os.path.join(app_dir, "static"))
        for name in os.listdir(APP):
            if name.endswith(".py"):
                shutil.copy2(os.path.join(APP, name), app_dir)
        shutil.copytree(os.path.join(os.path.dirname(APP), "prompts"), os.path.join(cls.root, "prompts"))
        # The other tests import some of these modules from the real app folder
        names = {n[:-3] for n in os.listdir(app_dir) if n.endswith(".py")}
        cls.saved = {n: sys.modules.pop(n) for n in names if n in sys.modules}
        cls.names = names
        cls.old_config = os.environ.pop("ALEXANDRIA_CONFIG_PATH", None)
        sys.path.insert(0, app_dir)
        cls.app = importlib.import_module("app")
        assert cls.app.ROOT_DIR == cls.root and cls.app.CONFIG_PATH.startswith(cls.root)
        cls.http = TestClient(cls.app.app, base_url="http://127.0.0.1:4200")
        cls.pm = cls.app.project_manager

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(os.path.join(cls.root, "app"))
        for n in cls.names:
            sys.modules.pop(n, None)
        sys.modules.update(cls.saved)
        if cls.old_config is not None:
            os.environ["ALEXANDRIA_CONFIG_PATH"] = cls.old_config
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.pm.engine = FakeEngine()
        self.pm.save_chunks([
            {"id": i, "speaker": "NARRATOR", "text": "x" * (i + 1), "instruct": "", "status": "pending",
             "audio_path": None} for i in range(4)])
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def wait(self, *tasks):
        end = time.time() + 20
        while any(self.app.process_state[t]["running"] for t in tasks):
            self.assertLess(time.time(), end, "the job never ended")
            time.sleep(0.02)

    def assert_audio_matches(self):
        """Every finished line must sound like its own text."""
        done = 0
        for c in self.pm.load_chunks():
            if c["status"] == "done":
                sound = pydub.AudioSegment.from_file(self.path(c["audio_path"]))
                self.assertEqual(round(len(sound) / 1000), len(c["text"]), c)
                done += 1
        return done

    # ── Names in requests ────────────────────────────────────────────────

    def test_upload_stays_in_uploads(self):
        r = self.http.post("/api/upload", files={"file": ("../../pwned.py", b"x")})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(os.path.exists(self.path("pwned.py")))
        r = self.http.post("/api/upload", files={"file": ("Il libro.txt", b"text")})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(os.path.exists(self.path("app", "uploads", "Il libro.txt")))

    def test_deletes_stay_in_their_folder(self):
        os.makedirs(self.path("victim"), exist_ok=True)
        with open(self.path("victim.json"), "w") as f:
            f.write("{}")
        for url in ("/api/dataset_builder/", "/api/lora/datasets/", "/api/scripts/"):
            for up in ("..%5C", "%2e%2e%5C"):
                self.assertGreaterEqual(self.http.delete(url + up + "victim").status_code, 400)
        self.assertTrue(os.path.isdir(self.path("victim")))
        self.assertTrue(os.path.exists(self.path("victim.json")))

    def test_reads_stay_in_their_folder(self):
        with open(self.path("secret.json"), "w") as f:
            f.write("[]")
        os.makedirs(self.path("designed_voices", "previews"), exist_ok=True)
        r = self.http.post("/api/voice_design/save", json={
            "name": "x", "description": "", "sample_text": "", "preview_file": "../../secret.json"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.http.post("/api/scripts/load", json={"name": "../secret"}).status_code, 400)
        for body in ({"dataset_id": "../victim", "name": "x"},):
            self.assertEqual(self.http.post("/api/lora/train", json=body).status_code, 400)
        r = self.http.post("/api/dataset_builder/generate_sample", json={
            "description": "", "text": "a", "dataset_name": "../out", "sample_index": 0})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(os.path.exists(self.path("out")))

    def test_normal_projects_still_work(self):
        self.assertEqual(self.http.post("/api/dataset_builder/create", json={"name": "My Set"}).status_code, 200)
        self.assertEqual(self.http.get("/api/dataset_builder/status/my_set").status_code, 200)
        self.assertEqual(self.http.delete("/api/dataset_builder/my_set").status_code, 200)
        self.assertFalse(os.path.exists(self.path("dataset_builder", "my_set")))

    # ── Settings ─────────────────────────────────────────────────────────

    def test_request_cannot_choose_the_program(self):
        body = {"llm": {"base_url": "http://x/v1", "api_key": "k", "model_name": "m"},
                "tts": {"chatterbox_python": "evil.exe", "clone_language": "Italian"}}

        def saved():
            with open(self.app.CONFIG_PATH, encoding="utf-8") as f:
                return json.load(f)["tts"]

        self.assertEqual(self.http.post("/api/config", json=body).status_code, 200)
        self.assertNotIn("chatterbox_python", saved())
        self.assertEqual(saved()["clone_language"], "Italian")
        # a value written by hand in the file survives
        with open(self.app.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"tts": {"chatterbox_python": "mine"}}, f)
        self.http.post("/api/config", json=body)
        self.assertEqual(saved()["chatterbox_python"], "mine")

    # ── Lines and their audio ────────────────────────────────────────────

    def test_inserted_line_keeps_the_audio_of_the_others(self):
        self.pm.generate_chunks_batch([0, 1, 2, 3])
        self.pm.insert_chunk(0)
        self.pm.update_chunk(1, {"text": "n" * 7})
        self.pm.generate_chunk_audio(1)
        self.assertEqual(self.assert_audio_matches(), 5)

    def test_edit_during_batch(self):
        self.pm.engine.during = lambda: self.pm.update_chunk(2, {"text": "y" * 8})
        result = self.pm.generate_chunks_batch([0, 1, 2, 3])
        self.assertEqual(self.pm.load_chunks()[2]["status"], "pending")
        self.assertEqual([i for i, _ in result["failed"]], [2])
        self.assertEqual(self.assert_audio_matches(), 3)

    def test_edit_during_single_line(self):
        self.pm.engine.during = lambda: self.pm.update_chunk(0, {"text": "y" * 8})
        self.assertFalse(self.pm.generate_chunk_audio(0)[0])
        self.assertEqual(self.pm.load_chunks()[0]["status"], "pending")

    def test_regenerating_replaces_the_file(self):
        self.pm.generate_chunk_audio(0)
        old = self.pm.load_chunks()[0]["audio_path"]
        self.pm.generate_chunk_audio(0)
        new = self.pm.load_chunks()[0]["audio_path"]
        self.assertNotEqual(old, new)
        self.assertFalse(os.path.exists(self.path(old)))
        self.assertTrue(os.path.exists(self.path(new)))

    def test_lines_cannot_move_while_generating(self):
        gate, started = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        self.pm.engine.during = lambda: (started.set(), gate.wait(10))
        self.assertEqual(self.http.post("/api/generate_batch_fast", json={"indices": [0, 1]}).status_code, 200)
        self.assertTrue(started.wait(10))
        self.assertEqual(self.http.post("/api/chunks/0/insert").status_code, 409)
        self.assertEqual(self.http.delete("/api/chunks/0").status_code, 409)
        self.assertEqual(self.http.post("/api/chunks/restore", json={"chunk": {}, "at_index": 0}).status_code, 409)
        self.assertEqual(self.http.post("/api/merge").status_code, 409)
        gate.set()
        self.wait("audio")
        self.assertEqual(self.http.post("/api/chunks/0/insert").status_code, 200)

    def test_corrupted_chunks_are_kept(self):
        with open(self.pm.chunks_path, "w") as f:
            f.write("{bad")
        self.pm.load_chunks()
        kept = [n for n in os.listdir(self.root) if n.startswith("chunks.json.corrupt-")]
        self.assertEqual(len(kept), 1)
        with open(self.path(kept[0])) as f:
            self.assertEqual(f.read(), "{bad")

    # ── Jobs ─────────────────────────────────────────────────────────────

    def test_same_job_cannot_start_twice(self):
        gate, runs = threading.Event(), []
        self.addCleanup(gate.set)
        with open(self.app.SCRIPT_PATH, "w") as f:
            f.write("[]")
        original = self.app.run_process
        self.addCleanup(setattr, self.app, "run_process", original)
        self.app.run_process = lambda cmd, name: (runs.append(name), gate.wait(10))
        self.assertEqual(self.http.post("/api/review_script").status_code, 200)
        self.assertEqual(self.http.post("/api/review_script").status_code, 400)
        gate.set()
        self.wait("review")
        self.assertEqual(runs, ["review"])

    def test_failed_job_does_not_stay_running(self):
        def fail():
            raise RuntimeError("boom")

        with self.assertLogs(self.app.logger, "ERROR"):
            self.app._start_job("review", fail, "busy")
            self.wait("review")
        self.assertIn("Error: boom", self.app.process_state["review"]["logs"])

    def test_subprocess_can_print_any_name(self):
        name = "\u0141ukasz \u5f20\u4f1f \u2500"
        state = {"logs": []}
        code = self.app._stream_subprocess_to_logs(
            [sys.executable, "-c", f"print({ascii(name)})"], self.root, state)
        self.assertEqual((code, state["logs"]), (0, [name]))


if __name__ == "__main__":
    unittest.main()
