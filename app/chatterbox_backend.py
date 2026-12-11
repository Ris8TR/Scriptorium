"""Chatterbox Multilingual (Resemble AI, MIT) as engine for cloned voices.

Chatterbox lives in its own virtual environment, app/env_chatterbox, because it
needs other versions of transformers and numpy than Qwen3-TTS. This module
starts chatterbox_worker.py with that environment's Python, keeps it running
(the model stays loaded) and sends it one line at a time.

Settings (config.json, "tts" section):
  clone_engine            "qwen" (default) or "chatterbox"
  chatterbox_python       Python of the Chatterbox environment (default: app/env_chatterbox)
  chatterbox_exaggeration 0.5   emotion intensity (0.25 - 2)
  chatterbox_cfg_weight   0.5   adherence to the reference voice / pacing (0 - 1)
  chatterbox_temperature  0.8
"""
import json
import os
import subprocess
import sys
import threading
import weakref

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(APP_DIR, "chatterbox_worker.py")
LOAD_TIMEOUT = 900  # first start downloads the model (~3 GB)

# Book language (Setup) -> Chatterbox language code
LANGUAGE_CODES = {
    "Arabic": "ar", "Danish": "da", "German": "de", "Greek": "el", "English": "en",
    "Spanish": "es", "Finnish": "fi", "French": "fr", "Hebrew": "he", "Hindi": "hi",
    "Italian": "it", "Japanese": "ja", "Korean": "ko", "Malay": "ms", "Dutch": "nl",
    "Norwegian": "no", "Polish": "pl", "Portuguese": "pt", "Russian": "ru",
    "Swedish": "sv", "Swahili": "sw", "Turkish": "tr", "Chinese": "zh",
}


def default_python():
    env = os.path.join(APP_DIR, "env_chatterbox")
    if os.name == "nt":
        return os.path.join(env, "Scripts", "python.exe")
    return os.path.join(env, "bin", "python")


def python_path(tts_config):
    return (tts_config or {}).get("chatterbox_python") or default_python()


def is_installed(tts_config=None):
    return os.path.exists(python_path(tts_config))


def language_code(language):
    return LANGUAGE_CODES.get(language or "", None)


class ChatterboxError(RuntimeError):
    pass


def _stop(proc):
    if proc and proc.poll() is None:
        try:
            proc.stdin.write('{"cmd": "quit"}\n')
            proc.stdin.flush()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


class ChatterboxWorker:
    """One worker process; requests are serialized (one GPU, one model)."""

    def __init__(self, python, device="auto"):
        self.python = python
        self.device = device
        self.proc = None
        self.info = {}
        self._lock = threading.Lock()
        self._next_id = 0
        self._finalizer = None

    def _start(self):
        if not os.path.exists(self.python):
            raise ChatterboxError(
                f"Chatterbox is not installed: {self.python} not found. "
                "Run install\\chatterbox.bat (Windows) or see the README, Chatterbox section.")
        env = dict(os.environ)
        env["CHATTERBOX_DEVICE"] = "auto" if self.device in ("", None, "auto") else self.device
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        print(f"Starting Chatterbox worker ({self.python})...")
        self.proc = subprocess.Popen(
            [self.python, "-u", WORKER], cwd=APP_DIR, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            text=True, encoding="utf-8", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._finalizer = weakref.finalize(self, _stop, self.proc)
        first = self._read_line(LOAD_TIMEOUT)
        if not first.get("ready"):
            self.close()
            raise ChatterboxError(f"Chatterbox could not start: {first.get('error', first)}")
        self.info = first
        print(f"Chatterbox ready on {first.get('device')} in {first.get('load_seconds')}s")

    def _read_line(self, timeout):
        result = {}

        def reader():
            line = self.proc.stdout.readline()
            result["line"] = line

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        t.join(timeout)
        line = result.get("line")
        if not line:
            code = self.proc.poll()
            self.close()
            raise ChatterboxError("Chatterbox worker stopped" + (f" (exit code {code})" if code is not None
                                                                  else " answering") +
                                  ": see the server console for details.")
        try:
            return json.loads(line)
        except ValueError:
            raise ChatterboxError(f"Unexpected answer from the Chatterbox worker: {line[:200]}")

    def generate(self, text, ref_audio, output_path, language=None, exaggeration=0.5,
                 cfg_weight=0.5, temperature=0.8, seed=-1, timeout=600):
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            self._next_id += 1
            req = {"id": self._next_id, "cmd": "generate", "text": text, "language": language,
                   "ref_audio": os.path.abspath(ref_audio), "output": os.path.abspath(output_path),
                   "exaggeration": exaggeration, "cfg_weight": cfg_weight,
                   "temperature": temperature, "seed": seed}
            self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            answer = self._read_line(timeout)
            if not answer.get("ok"):
                raise ChatterboxError(answer.get("error") or "generation failed")
            return answer

    def close(self):
        if self._finalizer is not None:
            self._finalizer()  # runs _stop once
            self._finalizer = None
        self.proc = None
