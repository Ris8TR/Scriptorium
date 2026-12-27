"""Names in requests, settings, jobs, line/audio pairing, saving and exports, on a throw-away copy of the app.

The app keeps its data next to its code, so app/ is copied to a temporary
folder and imported from there: no test touches the real books or settings.
Skipped when the web libraries are not installed. No GPU, model or LLM needed.
"""
import contextlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
import wave
import zipfile
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
            self.assertEqual(config_path(), os.path.join(os.path.dirname(APP), "data", "config.json"))
        finally:
            os.environ.pop("ALEXANDRIA_CONFIG_PATH", None)
            if old is not None:
                os.environ["ALEXANDRIA_CONFIG_PATH"] = old


class DebugLogTest(unittest.TestCase):
    """The answers of the LLM hold the text of the book: their logs must not grow forever."""

    def test_log_is_rotated(self):
        from utils import append_log
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "logs", "llm.log")
            for i in range(100):
                append_log(path, f"answer {i:03d} " + "\u00e8" * 500, max_bytes=5000, backups=2)
            names = sorted(os.listdir(os.path.dirname(path)))
            self.assertEqual(names, ["llm.log", "llm.log.1", "llm.log.2"])
            for name in names:
                self.assertLess(os.path.getsize(os.path.join(folder, "logs", name)), 7000)
            with open(path, encoding="utf-8") as f:
                self.assertIn("answer 099", f.read())

    def test_scripts_use_the_rotated_log(self):
        for script in ("generate_script.py", "review_script.py"):
            with open(os.path.join(APP, script), encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r'open\([^)]*"a"', script)


def page_sources():
    """index.html and all its scripts, as one text."""
    static = os.path.join(APP, "static")
    paths = [os.path.join(static, "index.html")]
    if os.path.isdir(os.path.join(static, "js")):
        paths += [os.path.join(static, "js", n) for n in sorted(os.listdir(os.path.join(static, "js")))]
    text = ""
    for path in paths:
        with open(path, encoding="utf-8") as f:
            text += f.read()
    return text


class PageFilesTest(unittest.TestCase):
    def test_every_file_of_the_page_is_loaded(self):
        with open(os.path.join(APP, "static", "index.html"), encoding="utf-8") as f:
            page = f.read()
        linked = set(re.findall(r'(?:src|href)="/static/([^"]+)"', page))
        there = set()
        for folder in ("js", "css", "locales"):
            there |= {f"{folder}/{n}" for n in os.listdir(os.path.join(APP, "static", folder))}
        self.assertEqual(linked, there | {"i18n.js"})

    def test_editor_draws_one_page_and_loads_no_audio(self):
        """Thousands of rows, each asking for its audio, froze the Editor for tens of seconds."""
        page = page_sources()
        self.assertEqual(page.count("+ chunkRowHtml(chunk)"), 1)
        self.assertIn("chunksOnPage(visible).map(chunk =>", page)
        self.assertNotRegex(page, r'<audio class="chunk-audio"(?![^>`]*preload="none")')

    def test_only_tabs_change_the_page(self):
        """The theme button looks like a tab: a click on it emptied the page."""
        self.assertNotIn("querySelectorAll('.nav-link')", page_sources())

    def test_setup_is_step_zero_and_the_app_opens_on_the_script(self):
        with open(os.path.join(APP, "static", "index.html"), encoding="utf-8") as f:
            page = f.read()
        bar = re.findall(r'data-tab="([\w-]+)"[^>]*><span class="nav-step"[^>]*>(\d)<', page)
        self.assertEqual(bar, [("setup", "0"), ("script", "1"), ("voices", "2"), ("editor", "3"), ("audio", "4")])
        tabs = re.split(r'<div id="([\w-]+)-tab" class="tab-content"', page)
        titles = {name: re.search(r'step-active">(\d)<', body) for name, body in zip(tabs[1::2], tabs[2::2])}
        self.assertEqual({n: m.group(1) for n, m in titles.items() if m}, dict(bar))
        self.assertEqual(re.findall(r'class="nav-link[^"]* active" data-tab="([\w-]+)"', page), ["script"])
        self.assertEqual(re.findall(r'<div id="([\w-]+)-tab" class="tab-content">', page), ["script"])

    def test_tour_points_at_things_that_exist_and_is_translated(self):
        def read(*parts):
            with open(os.path.join(APP, "static", *parts), encoding="utf-8") as f:
                return f.read()
        page, tour = read("index.html"), read("js", "tour.js")
        steps = re.findall(r'\{ tab: "([\w-]*)", target: "([^"]*)",\s*title: "([^"]+)",\s*text: "([^"]+)" \}', tour)
        self.assertEqual(len(steps), tour.count("title: \""))
        self.assertGreater(len(steps), 8)
        for tab, target, title, text in steps:
            if tab:
                self.assertIn(f'data-tab="{tab}"', page)
                self.assertIn(f'id="{target}"', page.split(f'<div id="{tab}-tab"', 1)[1].split('class="tab-content"', 2)[1])
            elif target:
                self.assertIn(f'id="{target}"', page)
            for language in ("it", "fr", "es", "de"):
                catalog = read("locales", f"{language}.js")
                for sentence in (title, text):
                    self.assertIn(json.dumps(sentence) + ": ", catalog, language)

    def test_tour_shows_an_invented_result_only_while_it_talks_about_it(self):
        with open(os.path.join(APP, "static", "index.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertRegex(page, r'<div id="tour-demo" class="[^"]*\bd-none\b')
        demo = page.split('<div id="tour-demo"', 1)[1].split("<!-- /tour-demo -->", 1)[0]
        self.assertIn(">Example<", demo)
        for real in ("href=", "/api/", "<audio"):
            self.assertNotIn(real, demo)
        with open(os.path.join(APP, "static", "js", "tour.js"), encoding="utf-8") as f:
            tour = f.read()
        self.assertIn('target: "tour-demo"', tour)
        self.assertIn("showTourDemo(false)", tour.split("function endTour()", 1)[1])
        texts = [x.strip() for x in re.findall(r">([^<>]*[A-Za-z]{3}[^<>]*)<", re.sub(r"<(\w+)[^>]*data-no-i18n.*?</\1>", "", demo))]
        self.assertGreater(len(texts), 8)
        for language in ("it", "fr", "es", "de"):
            with open(os.path.join(APP, "static", "locales", f"{language}.js"), encoding="utf-8") as f:
                catalog = f.read()
            self.assertEqual([x for x in texts if json.dumps(x) + ": " not in catalog], [], language)

    def test_language_picker_shows_the_code_and_lists_the_names(self):
        page = page_sources()
        self.assertRegex(page, r'<button[^>]*id="lang-button"[^>]*data-bs-toggle="dropdown"')
        with open(os.path.join(APP, "static", "i18n.js"), encoding="utf-8") as f:
            picker = f.read().split("function setupPicker(", 1)[1].split("function ", 1)[0]
        self.assertIn("button.textContent = lang.toUpperCase()", picker)
        self.assertIn("item.textContent = LANGUAGES[code].name", picker)

    def test_audio_is_never_dropped_without_asking(self):
        """These requests replace the chunks of the open book: a confirmation comes before each."""
        page = page_sources()
        for request in ("/api/scripts/load", "/load_book`", "'/api/generate_script'", "'/api/review_script'",
                        "'/api/review_script_contextual'", "/api/script_progress/apply"):
            places = [m.start() for m in re.finditer(re.escape(request), page)]
            self.assertTrue(places, request)
            for place in places:
                before = page[:place]
                function = before[max(before.rfind("\nasync function "), before.rfind("addEventListener('click'")):]
                self.assertIn("await confirmAudioLoss(", function, request)

    def test_buttons_call_functions_that_exist(self):
        page = page_sources()
        called = set(re.findall(r"""\bon[a-z]+="(?:event\.\w+\(\);\s*)?([A-Za-z_]\w*)\(""", page))
        self.assertGreater(len(called), 50)
        missing = [n for n in called - {"if"} if not re.search(rf"function {n}\b|window\.{n} = ", page)]
        self.assertEqual(missing, [])


class PageEscapingTest(unittest.TestCase):
    def test_values_from_books_and_llm_are_escaped(self):
        page = page_sources()
        raw = re.findall(r"""(?:value|src)="[^"$]*\$\{(?!escapeHtml)[^}]*"""
                         r"""(?:ref_text|ref_audio|description|character_style|audio_url|audio_path|emotion)\b[^}]*\}""", page)
        self.assertEqual(raw, [])
        self.assertNotRegex(page, r"on\w+='\w+\(\$\{JSON\.stringify")
        self.assertNotRegex(page, r">\$\{(?:v|m|p|file)\.name\}")


class FakeEngine:
    """Writes one second of sound per character, so the length tells which text was spoken."""
    mode = "fake"
    during = None  # called while the audio is "being generated"
    active = most_active = 0  # voice previews running at the same time

    def _write(self, path, text):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\1\2" * 8000 * len(text))
        if self.during:
            hook, self.during = self.during, None
            hook()

    def generate_voice(self, text, instruct_text, speaker, voice_config, output_path):
        self._write(output_path, text)
        return True

    def generate_voice_design(self, description, sample_text, language=None, seed=-1):
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        fd, path = tempfile.mkstemp(suffix=".wav", dir=self.previews)
        os.close(fd)
        time.sleep(0.05)
        self._write(path, sample_text)
        self.active -= 1
        return path, 8000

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
        shutil.copytree(os.path.join(APP, "prompts"), os.path.join(app_dir, "prompts"))
        # The other tests import some of these modules from the real app folder
        names = {n[:-3] for n in os.listdir(app_dir) if n.endswith(".py")}
        cls.saved = {n: sys.modules.pop(n) for n in names if n in sys.modules}
        cls.names = names
        cls.old_config = os.environ.pop("ALEXANDRIA_CONFIG_PATH", None)
        sys.path.insert(0, app_dir)
        cls.app = importlib.import_module("app")
        cls.core, cls.script, cls.training, cls.dataset = (
            sys.modules[n] for n in ("core", "routes_script", "routes_training", "routes_dataset"))
        assert cls.core.DATA_DIR == os.path.join(cls.root, "data") and cls.core.CONFIG_PATH.startswith(cls.root)
        cls.http = TestClient(cls.app.app, base_url="http://127.0.0.1:4200")
        cls.pm = cls.core.project_manager
        cls.output = os.path.join(cls.root, "output")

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
        self.pm.engine.previews = self.path("designed_voices")
        self.pm.save_chunks([
            {"id": i, "speaker": "NARRATOR", "text": "x" * (i + 1), "instruct": "", "status": "pending",
             "audio_path": None} for i in range(4)])
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def path(self, *parts):
        """A file of the user: they are all in data/."""
        return os.path.join(self.root, "data", *parts)

    def wait(self, *tasks):
        end = time.time() + 20
        while any(self.core.process_state[t]["running"] for t in tasks):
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

    def test_page_files_are_checked_again_at_every_load(self):
        """After an update the browser must not mix the new page with old scripts."""
        with open(os.path.join(self.root, "app", "static", "x.js"), "w") as f:
            f.write("1")
        r = self.http.get("/static/x.js")
        self.assertEqual((r.status_code, r.headers.get("cache-control")), (200, "no-cache"))
        again = self.http.get("/static/x.js", headers={"If-None-Match": r.headers["etag"]})
        self.assertEqual((again.status_code, again.headers.get("cache-control")), (304, "no-cache"))

    # ── chunks.json holds the whole book: written only when something changes ──

    def test_nothing_to_reset_writes_nothing(self):
        with mock.patch.object(sys.modules["project"], "atomic_json_write") as write:
            self.assertEqual(self.pm.reset_generating(), 0)
        write.assert_not_called()

    def test_reset_is_saved(self):
        self.pm._update_chunk_fields(1, status="generating")
        self.assertEqual(self.pm.reset_generating(), 1)
        self.assertEqual(self.pm.load_chunks()[1]["status"], "pending")

    def test_edit_of_a_missing_line_writes_nothing(self):
        with mock.patch.object(sys.modules["project"], "atomic_json_write") as write:
            self.assertIsNone(self.pm.update_chunk(99, {"text": "a"}))
        write.assert_not_called()

    # ── System status ────────────────────────────────────────────────────

    def system_stats(self, free=12 * 2 ** 30, smi="37, 61, 6144\n"):
        cuda = mock.Mock()
        cuda.is_available.return_value = True
        cuda.memory_allocated.return_value = cuda.memory_reserved.return_value = 0
        cuda.get_device_properties.return_value = mock.Mock(total_memory=16 * 2 ** 30, uuid="abc")
        cuda.get_device_properties.return_value.name = "RTX"
        cuda.mem_get_info.return_value = (free, 16 * 2 ** 30)
        if free is None:
            cuda.mem_get_info.side_effect = RuntimeError("not supported")
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=smi))
        if smi is None:
            run.side_effect = FileNotFoundError("nvidia-smi")
        setup = sys.modules["routes_setup"]
        with mock.patch.dict(sys.modules, torch=mock.Mock(cuda=cuda)), \
                mock.patch.object(setup.subprocess, "run", run):
            return self.http.get("/api/system/stats").json()

    def test_status_counts_the_memory_used_by_every_program(self):
        stats = self.system_stats()
        # from the driver: on Windows PyTorch does not see the memory of the other programs
        self.assertEqual(stats["gpu"]["used_gb"], 6)
        self.assertEqual(stats["gpu"]["total_gb"], 16)
        self.assertEqual(stats["gpu"]["used_percent"], 37.5)
        self.assertEqual((stats["gpu"]["utilization_percent"], stats["gpu"]["temperature_c"]), (37, 61))
        self.assertGreater(stats["disk"]["total_gb"], stats["disk"]["free_gb"])

    @unittest.skipUnless(importlib.util.find_spec("psutil"), "psutil not installed")
    def test_status_has_processor_and_memory(self):
        import psutil
        memory = mock.Mock(total=64 * 2 ** 30, available=48 * 2 ** 30)
        with mock.patch.object(psutil, "cpu_percent", return_value=12.6), \
                mock.patch.object(psutil, "virtual_memory", return_value=memory):
            stats = self.system_stats()
        self.assertEqual(stats["cpu"], {"percent": 13})
        self.assertEqual(stats["ram"], {"used_gb": 16, "total_gb": 64, "used_percent": 25})

    def test_status_without_psutil(self):
        with mock.patch.dict(sys.modules, psutil=None):
            stats = self.system_stats()
        self.assertEqual((stats["cpu"], stats["ram"]), (None, None))
        self.assertEqual(stats["gpu"]["total_gb"], 16)

    def test_status_without_the_driver_tools(self):
        self.assertEqual(self.system_stats(smi=None)["gpu"]["used_gb"], 4)
        gpu = self.system_stats(free=None, smi=None)["gpu"]
        self.assertEqual((gpu["used_gb"], gpu["total_gb"]), (0, 16))
        self.assertIsNone(gpu["utilization_percent"])
        self.assertIsNone(self.system_stats(smi="[N/A], [N/A], [N/A]\n")["gpu"]["temperature_c"])

    # ── Book series ──────────────────────────────────────────────────────

    def test_series_knows_the_open_book_and_its_audio(self):
        """Opening another book drops the audio of the open one: the page must be able to say so."""
        for book in ("Uno", "Due"):
            with open(self.path("scripts", f"{book}.json"), "w", encoding="utf-8") as f:
                json.dump([{"speaker": "ANNA", "text": book}], f)
            self.addCleanup(os.remove, self.path("scripts", f"{book}.json"))
        sid = self.http.post("/api/series", json={"name": "Saga di prova"}).json()["id"]
        self.addCleanup(self.http.delete, f"/api/series/{sid}")
        self.http.post(f"/api/series/{sid}/books", json={"books": ["Uno", "Due"]})
        self.assertEqual(self.http.post(f"/api/series/{sid}/load_book", json={"book": "Due"}).status_code, 200)
        self.make_lines(["ANNA", "BOB"], 0.1)
        self.assertEqual(self.http.get("/api/open_book").json(), {"name": "Due", "audio_lines": 2})
        cast = self.http.get(f"/api/series/{sid}/cast").json()
        self.assertEqual((cast["open_book"], cast["audio_lines"]), ("Due", 2))

        self.assertEqual(self.http.post(f"/api/series/{sid}/open_cast", json={}).status_code, 200)
        cast = self.http.get(f"/api/series/{sid}/cast").json()
        self.assertEqual((cast["open_book"], cast["audio_lines"]), (None, 0))
        self.http.post("/api/series/close_cast", json={})
        cast = self.http.get(f"/api/series/{sid}/cast").json()
        self.assertEqual((cast["open_book"], cast["audio_lines"]), ("Due", 2))

    # ── Names in requests ────────────────────────────────────────────────

    @unittest.skipUnless(importlib.util.find_spec("pypdfium2"), "pypdfium2 not installed")
    def test_upload_of_a_pdf(self):
        from test_pdf_chapters import make_pdf, prose
        self.addCleanup(self.http.post, "/api/upload", files={"file": ("Il libro.txt", b"text")})
        source = self.path("source.pdf")
        self.addCleanup(os.remove, source)

        def upload(pages):
            make_pdf(source, pages)
            with open(source, "rb") as f:
                return self.http.post("/api/upload", files={"file": ("Libro.pdf", f.read())})

        self.assertEqual(upload([[(70, 760, 11, f"Capitolo {i}")] + prose(720, 12, i) for i in (1, 2)]).status_code, 200)
        self.assertEqual([c["title"] for c in self.http.get("/api/chapters").json()["chapters"]],
                         ["Capitolo 1", "Capitolo 2"])
        with open(self.path("uploads", "Libro.txt"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("Capitolo 1\n\n"))
        self.assertEqual(upload([prose(760, 12, 1)]).status_code, 200)
        self.assertEqual(self.http.get("/api/chapters").json()["chapters"], [])
        scan = upload([[]])
        self.assertEqual(scan.status_code, 400)
        self.assertIn("OCR", scan.json()["detail"])

    def test_upload_stays_in_uploads(self):
        r = self.http.post("/api/upload", files={"file": ("../../pwned.py", b"x")})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(os.path.exists(self.path("pwned.py")))
        r = self.http.post("/api/upload", files={"file": ("Il libro.txt", b"text")})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(os.path.exists(self.path("uploads", "Il libro.txt")))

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
            with open(self.core.CONFIG_PATH, encoding="utf-8") as f:
                return json.load(f)["tts"]

        self.assertEqual(self.http.post("/api/config", json=body).status_code, 200)
        self.assertNotIn("chatterbox_python", saved())
        self.assertEqual(saved()["clone_language"], "Italian")
        # a value written by hand in the file survives
        with open(self.core.CONFIG_PATH, "w", encoding="utf-8") as f:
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
        kept = [n for n in os.listdir(self.path()) if n.startswith("chunks.json.corrupt-")]
        self.assertEqual(len(kept), 1)
        with open(self.path(kept[0])) as f:
            self.assertEqual(f.read(), "{bad")

    # ── Interrupted saves ────────────────────────────────────────────────

    def assert_survives_interrupted_save(self, path, save):
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"old": 1}')

        def disk_full(data, f, **kwargs):
            f.write('{"half')
            raise OSError(28, "No space left on device")

        # json.dump: a save made straight on the file; replace_file: the end of an atomic one
        with mock.patch("json.dump", disk_full), \
                mock.patch.object(sys.modules["utils"], "replace_file", side_effect=OSError(28, "No space left")), \
                self.assertRaises(OSError):
            save()
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"old": 1}')

    def test_interrupted_save_keeps_the_settings(self):
        self.addCleanup(os.remove, self.core.CONFIG_PATH)
        body = {"llm": {"base_url": "http://x/v1", "api_key": "k", "model_name": "m"}, "tts": {}}
        self.assert_survives_interrupted_save(
            self.core.CONFIG_PATH, lambda: self.http.post("/api/config", json=body))

    def test_interrupted_save_keeps_the_current_book(self):
        self.addCleanup(os.remove, self.path("state.json"))
        self.assert_survives_interrupted_save(self.path("state.json"), lambda: self.script._save_state({"a": 1}))

    def test_interrupted_save_keeps_the_dataset(self):
        os.makedirs(self.path("dataset_builder", "kept"), exist_ok=True)
        self.addCleanup(shutil.rmtree, self.path("dataset_builder", "kept"))
        self.assert_survives_interrupted_save(
            self.path("dataset_builder", "kept", "state.json"),
            lambda: self.dataset._save_builder_state("kept", {"samples": []}))

    def test_interrupted_save_keeps_the_script(self):
        generate_script = importlib.import_module("generate_script")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(os.path.join(self.root, "app"))  # the script is always started from there
        self.assert_survives_interrupted_save(
            self.core.SCRIPT_PATH, lambda: generate_script._write_script_output([{"text": "a"}], "b.txt"))

    def test_review_saves_the_script_atomically(self):
        with open(os.path.join(APP, "review_script.py"), encoding="utf-8") as f:
            self.assertNotIn("json.dump(", f.read())

    # ── Finished audiobook ───────────────────────────────────────────────

    def encoder(self, code):
        """Stands in for ffmpeg: writes something to the output file and exits with code."""
        def run(cmd, total_seconds, progress=None, timeout=None):
            with open(cmd[-1], "wb") as f:
                f.write(b"new")
            return code, "error"
        return mock.patch.object(self.pm, "_run_ffmpeg_with_progress", run)

    def exports(self):
        """(file in output/, function that makes it) of both audiobooks of the book "la19"."""
        day = time.strftime("%Y-%m-%d")
        os.makedirs(self.output, exist_ok=True)
        return ((f"la19_{day}.mp3", lambda: self.pm.merge_audio(name="la19")),
                (f"la19_{day}.m4b", lambda: self.pm.merge_m4b(name="la19")))

    def read(self, name):
        with open(os.path.join(self.output, name), "rb") as f:
            return f.read()

    def write_output(self, name, content):
        path = os.path.join(self.output, name)
        with open(path, "wb") as f:
            f.write(content)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def test_failed_merge_keeps_the_previous_audiobook(self):
        self.pm.generate_chunks_batch([0, 1])
        for name, merge in self.exports():
            with self.subTest(name=name), self.encoder(code=1):
                self.write_output(name, b"old")
                before = [sorted(os.listdir(d)) for d in (self.output, self.path())]
                self.assertFalse(merge()[0])
                self.assertEqual(self.read(name), b"old")
                self.assertEqual([sorted(os.listdir(d)) for d in (self.output, self.path())], before)

    def test_merge_replaces_an_audiobook_being_played(self):
        self.pm.generate_chunks_batch([0, 1])
        for name, merge in self.exports():
            path = self.write_output(name, b"old")
            with self.subTest(name=name), self.encoder(code=0), open(path, "rb"):
                self.assertEqual(merge(), (True, name))
                self.assertEqual(self.read(name), b"new")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_merge_with_the_real_encoder(self):
        self.pm.generate_chunks_batch([0, 1])
        for name, merge in self.exports():
            with self.subTest(name=name):
                self.assertEqual(merge(), (True, name))
                self.assertGreater(len(pydub.AudioSegment.from_file(os.path.join(self.output, name))), 3000)

    @unittest.skipUnless(shutil.which("ffprobe"), "ffmpeg not installed")
    def test_both_audiobooks_have_the_chapters_of_the_book(self):
        self.make_lines(["ANNA", "BOB", "ANNA"], 1)
        chunks = self.pm.load_chunks()
        for chunk, chapter in zip(chunks, (0, 0, 1)):
            chunk["chapter"] = chapter
        self.pm.save_chunks(chunks)
        titles = [{"index": 0, "title": "Casa; #1 = \u00e8"}, {"index": 1, "title": "Il fiume"}]
        with mock.patch("audio_chapters.titles", return_value={c["index"]: c["title"] for c in titles}), \
                mock.patch.object(self.pm, "ensure_chapters"):
            for name, merge in self.exports():
                with self.subTest(name=name):
                    self.assertEqual(merge(), (True, name))
                    found = json.loads(subprocess.run(
                        ["ffprobe", "-v", "error", "-show_chapters", "-of", "json", os.path.join(self.output, name)],
                        capture_output=True, check=True).stdout)["chapters"]
                    self.assertEqual([c["tags"]["title"] for c in found], [c["title"] for c in titles])
                    self.assertAlmostEqual(float(found[1]["start_time"]), 3.0, delta=0.1)

    def test_audiobook_takes_the_name_of_the_open_script(self):
        self.make_lines(["ANNA"], 1)
        script = [{"speaker": "ANNA", "text": "Ciao.", "instruct": "Calm."}]
        with open(self.core.SCRIPT_PATH, "w", encoding="utf-8") as f:
            json.dump(script, f)
        self.addCleanup(lambda: os.path.exists(self.path("state.json")) and os.remove(self.path("state.json")))
        name = self.http.post("/api/scripts/save", json={"name": "La Luna 19"}).json()["name"]
        self.addCleanup(self.http.delete, f"/api/scripts/{name}")
        day = time.strftime("%Y-%m-%d")
        self.assertEqual(name, "la_luna_19")
        # Another book is uploaded: the open script is still the same one
        self.http.post("/api/upload", files={"file": ("Altro.txt", b"Testo", "text/plain")})
        with self.encoder(code=0):
            for start, status, get, extension in (
                    ("/api/merge", "audio", "/api/audiobook", "mp3"),
                    ("/api/merge_m4b", "m4b_export", "/api/audiobook_m4b", "m4b"),
                    ("/api/export_audacity", "audacity_export", "/api/export_audacity", "zip")):
                with self.subTest(extension=extension):
                    self.assertEqual(self.http.post(start, json={}).status_code, 200)
                    for _ in range(100):
                        state = self.http.get(f"/api/status/{status}").json()
                        if not state["running"]:
                            break
                        time.sleep(0.05)
                    file = f"{name}_{day}.{extension}"
                    self.assertTrue(any(f"complete: output/{file}" in line for line in state["logs"]), state["logs"])
                    self.addCleanup(os.remove, os.path.join(self.output, file))
                    self.assertIn(file, self.http.get(get).headers["content-disposition"])

    def test_name_of_a_generated_script(self):
        script_name = sys.modules["script_name"]
        generate_script = importlib.import_module("generate_script")
        self.addCleanup(lambda: os.path.exists(self.path("state.json")) and os.remove(self.path("state.json")))
        generate_script._write_script_output([{"speaker": "A", "text": "a"}], self.path("uploads", "It (King.selection.txt"))
        self.assertEqual(script_name.current(self.path()), "It (King")

    def test_name_of_a_script_opened_with_an_older_version(self):
        script = [{"speaker": "ANNA", "text": "Unica.", "instruct": ""}]
        for path in (self.core.SCRIPT_PATH, self.path("scripts", "vecchio.json")):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(script, f)
        self.addCleanup(os.remove, self.path("scripts", "vecchio.json"))
        self.assertEqual(self.core._output_name(), "vecchio")

    # ── Audacity export ──────────────────────────────────────────────────

    def test_loaded_script_has_every_name_in_capitals(self):
        for name, data in (
                ("misto.json", [{"speaker": n, "text": "Ciao.", "instruct": "Calm."} for n in ("LENA", "Lena")]),
                ("misto.voice_config.json", {"Lena": {"voice": "v"}})):
            with open(self.path("scripts", name), "w", encoding="utf-8") as f:
                f.write(json.dumps(data))
            self.addCleanup(os.remove, self.path("scripts", name))
        self.assertEqual(self.http.post("/api/scripts/load", json={"name": "misto"}).status_code, 200)
        voices = self.http.get("/api/voices").json()
        self.assertEqual([(v["name"], v["config"].get("voice")) for v in voices], [("LENA", "v")])
        self.assertEqual(self.http.get("/api/open_book").json()["name"], "misto")

    def make_lines(self, speakers, seconds):
        """One line of WAV audio per speaker."""
        os.makedirs(self.path("voicelines"), exist_ok=True)
        chunks = []
        for i, speaker in enumerate(speakers):
            path = f"voicelines/line_{i}.wav"
            with wave.open(self.path(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                w.writeframes(b"\1\2" * int(8000 * seconds))
            chunks.append({"id": i, "speaker": speaker, "text": "t", "instruct": "", "status": "done",
                           "audio_path": path, "pause_after": 500})
        self.pm.save_chunks(chunks)

    def test_audacity_tracks_are_aligned(self):
        self.make_lines(["ANNA", "BOB", "ANNA"], 1)
        ok, name = self.pm.export_audacity()
        self.assertTrue(ok)
        path = os.path.join(self.output, name)
        self.addCleanup(os.remove, path)
        # 1 s per line and 0.5 s of pause: ANNA at 0 and 3 s, BOB at 1.5 s
        expected = {"anna": [(0, 1), (3, 4)], "bob": [(1.5, 2.5)]}
        with zipfile.ZipFile(path) as zf:
            self.assertIsNone(zf.testzip())
            names = {n.lower(): n for n in zf.namelist()}
            self.assertEqual(set(names), {"project.lof", "labels.txt", "anna.wav", "bob.wav"})
            for track, sounds in expected.items():
                with zf.open(names[track + ".wav"]) as f, wave.open(io.BytesIO(f.read())) as w:
                    self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 8000))
                    data = numpy.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
                wanted = numpy.zeros(4 * 8000, dtype="<i2")
                for start, end in sounds:
                    wanted[int(start * 8000):int(end * 8000)] = 0x0201
                self.assertTrue(numpy.array_equal(data, wanted), track)

    def test_audacity_memory_does_not_grow_with_the_speakers(self):
        self.make_lines([f"S{i}" for i in range(30)], 10)  # 5 MB of sound, 150 MB in 30 full tracks
        tracemalloc.start()
        try:
            self.assertTrue(self.pm.export_audacity()[0])
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak / 1e6, 30)

    def test_failed_audacity_export_keeps_the_previous_one(self):
        self.make_lines(["ANNA"], 1)
        name = f"la19_{time.strftime('%Y-%m-%d')}.zip"
        self.write_output(name, b"old")
        before = sorted(os.listdir(self.output))
        with mock.patch.object(zipfile.ZipFile, "writestr", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                self.pm.export_audacity(name="la19")
        self.assertEqual(self.read(name), b"old")
        self.assertEqual(sorted(os.listdir(self.output)), before)

    # ── Logs ─────────────────────────────────────────────────────────────

    def test_text_of_the_lines_is_not_logged(self):
        with self.assertLogs(self.core.logger, "INFO") as logs:
            r = self.http.post("/api/chunks/0", json={"text": "secret words", "instruct": "secret tone"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("secret", "\n".join(logs.output))

    # ── Voice previews ───────────────────────────────────────────────────

    def adapters(self):
        """One adapter of the user and one built-in adapter still to download."""
        os.makedirs(self.path("lora_models", "mine"), exist_ok=True)
        with open(self.training.LORA_MODELS_MANIFEST, "w") as f:
            json.dump([{"id": "mine", "name": "mine"}], f)
        self.addCleanup(os.remove, self.training.LORA_MODELS_MANIFEST)
        patch = mock.patch.object(self.training, "fetch_builtin_manifest", lambda folder: [{"id": "far", "name": "far"}])
        patch.start()
        self.addCleanup(patch.stop)

    PREVIEWS = {
        "design": ("/api/voice_design/preview", {"description": "d", "sample_text": "aa"}),
        "lora test": ("/api/lora/test", {"adapter_id": "mine", "text": "aa"}),
        "lora preview": ("/api/lora/preview/mine", {}),
        "dataset sample": ("/api/dataset_builder/generate_sample",
                           {"description": "", "text": "aa", "dataset_name": "previews", "sample_index": 0}),
        "download": ("/api/lora/download/far", {}),
    }

    def test_page_answers_during_a_preview(self):
        self.adapters()
        self.addCleanup(shutil.rmtree, self.path("dataset_builder", "previews"), True)
        with TestClient(self.app.app, base_url="http://127.0.0.1:4200") as http:  # one event loop, as in the server
            for name, (url, body) in self.PREVIEWS.items():
                with self.subTest(name=name):
                    gate, started, answered, codes = threading.Event(), threading.Event(), threading.Event(), []

                    def wait_for_gate(*_):
                        started.set()
                        gate.wait(10)

                    self.pm.engine.during = wait_for_gate
                    with mock.patch.object(self.training, "download_builtin_adapter", wait_for_gate):
                        threads = [threading.Thread(target=lambda: codes.append(http.post(url, json=body).status_code)),
                                   threading.Thread(target=lambda: (http.get("/api/status/audio"), answered.set()))]
                        threads[0].start()
                        self.assertTrue(started.wait(10))
                        threads[1].start()
                        in_time = answered.wait(2)
                        gate.set()
                        for t in threads:
                            t.join(10)
                    self.assertTrue(in_time, "the page was blocked")
                    self.assertEqual(codes, [200])

    def test_previews_run_one_at_a_time(self):
        codes = []
        with TestClient(self.app.app, base_url="http://127.0.0.1:4200") as http:
            url, body = self.PREVIEWS["design"]
            threads = [threading.Thread(target=lambda: codes.append(http.post(url, json=body).status_code))
                       for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual(codes, [200] * 4)
        self.assertEqual(self.pm.engine.most_active, 1)

    def sample(self, during):
        self.http.post("/api/dataset_builder/create", json={"name": "edited"})
        self.addCleanup(shutil.rmtree, self.path("dataset_builder", "edited"), True)
        self.http.post("/api/dataset_builder/update_rows", json={"name": "edited", "rows": [{"text": "aa"}]})
        self.pm.engine.during = during
        return self.http.post("/api/dataset_builder/generate_sample", json={
            "description": "", "text": "aa", "dataset_name": "edited", "sample_index": 0})

    def test_sample_row_edited_during_its_generation(self):
        r = self.sample(lambda: self.http.post(
            "/api/dataset_builder/update_rows", json={"name": "edited", "rows": [{"text": "bb"}]}))
        self.assertEqual(r.status_code, 409)
        row = self.dataset._load_builder_state("edited")["samples"][0]
        self.assertEqual((row["text"], row["status"]), ("bb", "pending"))

    def test_sample_row_first_saved_during_its_generation(self):
        self.http.post("/api/dataset_builder/create", json={"name": "unsaved"})
        self.addCleanup(shutil.rmtree, self.path("dataset_builder", "unsaved"), True)
        self.pm.engine.during = lambda: self.http.post(
            "/api/dataset_builder/update_rows", json={"name": "unsaved", "rows": [{"text": "aa"}]})
        r = self.http.post("/api/dataset_builder/generate_sample", json={
            "description": "", "text": "aa", "dataset_name": "unsaved", "sample_index": 0})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.dataset._load_builder_state("unsaved")["samples"][0]["status"], "done")

    def test_dataset_deleted_during_a_sample(self):
        r = self.sample(lambda: self.http.delete("/api/dataset_builder/edited"))
        self.assertEqual(r.status_code, 404)
        self.assertFalse(os.path.exists(self.path("dataset_builder", "edited")))

    def test_engine_is_created_once(self):
        created = []

        class SlowEngine(FakeEngine):
            def __init__(self, config):
                time.sleep(0.1)
                created.append(self)

        self.pm.engine = None
        with mock.patch.object(sys.modules["project"], "TTSEngine", SlowEngine):
            threads = [threading.Thread(target=self.pm.get_engine) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(created), 1)

    # ── Jobs ─────────────────────────────────────────────────────────────

    def test_same_job_cannot_start_twice(self):
        gate, runs = threading.Event(), []
        self.addCleanup(gate.set)
        with open(self.core.SCRIPT_PATH, "w") as f:
            f.write("[]")
        original = self.script.run_process
        self.addCleanup(setattr, self.script, "run_process", original)
        self.script.run_process = lambda cmd, name: (runs.append(name), gate.wait(10))
        self.assertEqual(self.http.post("/api/review_script").status_code, 200)
        self.assertEqual(self.http.post("/api/review_script").status_code, 400)
        gate.set()
        self.wait("review")
        self.assertEqual(runs, ["review"])

    def test_failed_job_does_not_stay_running(self):
        def fail():
            raise RuntimeError("boom")

        with self.assertLogs(self.core.logger, "ERROR"):
            self.core._start_job("review", fail, "busy")
            self.wait("review")
        self.assertIn("Error: boom", self.core.process_state["review"]["logs"])

    def test_subprocess_can_print_any_name(self):
        name = "\u0141ukasz \u5f20\u4f1f \u2500"
        state = {"logs": []}
        code = self.core._stream_subprocess_to_logs(
            [sys.executable, "-c", f"print({ascii(name)})"], self.root, state)
        self.assertEqual((code, state["logs"]), (0, [name]))


if __name__ == "__main__":
    unittest.main()
