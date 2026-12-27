"""State and helpers shared by every group of endpoints: paths, jobs, locks, checks.

The routes_*.py files import from here and never from each other.
"""
import os
import old_layout
from paths import APP_DIR, DATA_DIR, OUTPUT_DIR, PROJECT_DIR

# Before any other module opens or creates files in the new folders
old_layout.migrate(PROJECT_DIR, int(os.environ.get("ALEXANDRIA_PORT", "4200")))

import gc
import json
import logging
from typing import List, Optional
import re
import queue
import threading
import subprocess
from fastapi import HTTPException
from pydantic import BaseModel
from utils import atomic_json_write, config_path, safe_child
from series import SeriesStore
import script_progress
from project import ProjectManager
from speakers import normalize_working_files
import script_name

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("AlexandriaUI")

# Paths
CONFIG_PATH = config_path()
VOICE_CONFIG_PATH = os.path.join(DATA_DIR, "voice_config.json")
SCRIPT_PATH = os.path.join(DATA_DIR, "annotated_script.json")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
SCRIPTS_DIR = os.path.join(DATA_DIR, "scripts")
CHUNKS_PATH = os.path.join(DATA_DIR, "chunks.json")
SCRIPT_PROGRESS_PATH = script_progress.progress_path(DATA_DIR)
DESIGNED_VOICES_DIR = os.path.join(DATA_DIR, "designed_voices")
CLONE_VOICES_DIR = os.path.join(DATA_DIR, "clone_voices")
# Voice actors: voice_actors/<actor>/<voice>/ref.wav (+ optional ref.txt with its
# transcript). Installs made before the folder was renamed keep using "Voci".
VOICE_ACTORS_NAME = "Voci" if (os.path.isdir(os.path.join(DATA_DIR, "Voci"))
                               and not os.path.isdir(os.path.join(DATA_DIR, "voice_actors"))) else "voice_actors"
VOICE_ACTORS_DIR = os.path.join(DATA_DIR, VOICE_ACTORS_NAME)
LORA_MODELS_DIR = os.path.join(DATA_DIR, "lora_models")
LORA_DATASETS_DIR = os.path.join(DATA_DIR, "lora_datasets")
BUILTIN_LORA_DIR = os.path.join(DATA_DIR, "builtin_lora")
DATASET_BUILDER_DIR = os.path.join(DATA_DIR, "dataset_builder")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(SCRIPTS_DIR, exist_ok=True)
os.makedirs(DESIGNED_VOICES_DIR, exist_ok=True)
os.makedirs(CLONE_VOICES_DIR, exist_ok=True)
os.makedirs(LORA_MODELS_DIR, exist_ok=True)
os.makedirs(LORA_DATASETS_DIR, exist_ok=True)
os.makedirs(DATASET_BUILDER_DIR, exist_ok=True)

STATIC_DIR = os.path.join(APP_DIR, "static")
os.makedirs(STATIC_DIR, exist_ok=True)

# Create voicelines directory if it doesn't exist to prevent startup error
VOICELINES_DIR = os.path.join(DATA_DIR, "voicelines")
os.makedirs(VOICELINES_DIR, exist_ok=True)

os.makedirs(VOICE_ACTORS_DIR, exist_ok=True)
os.makedirs(BUILTIN_LORA_DIR, exist_ok=True)

# A book opened with an older version may still have "LENA" and "Lena"
normalize_working_files(DATA_DIR)

# Initialize Project Manager
project_manager = ProjectManager(DATA_DIR)

# Reset any chunks stuck in "generating" from a prior interrupted session
if project_manager.load_chunks():
    _reset_count = project_manager.reset_generating()
    if _reset_count:
        print(f"Startup: reset {_reset_count} stuck 'generating' chunk(s) to 'pending'")
    del _reset_count

class VoiceConfigItem(BaseModel):
    type: str = "custom"
    voice: Optional[str] = "Ryan"
    character_style: Optional[str] = ""
    default_style: Optional[str] = ""  # backward compat, prefer character_style
    seed: Optional[str] = "-1"
    ref_audio: Optional[str] = None
    ref_text: Optional[str] = None
    adapter_id: Optional[str] = None
    adapter_path: Optional[str] = None
    description: Optional[str] = ""  # voice description (for design type)
    alias_of: Optional[str] = None  # speaker whose voice this one reuses
    actor: Optional[str] = None  # voice actor folder in voice_actors/ (clone type)
    actor_voice: Optional[str] = None  # voice folder inside the actor folder
    voice_id: Optional[str] = None  # MiniMax voice id (cloned or designed in the cloud)

class LoraDatasetSample(BaseModel):
    emotion: str = ""
    text: str

# Global state for process tracking
process_state = {
    "script": {"running": False, "logs": [], "cancel": False, "process": None},
    "persona": {"running": False, "logs": [], "cancel": False, "process": None},
    "audio": {"running": False, "logs": [], "cancel": False},
    "audacity_export": {"running": False, "logs": []},
    "m4b_export": {"running": False, "logs": []},
    "review": {"running": False, "logs": []},
    "lora_training": {"running": False, "logs": []},
    "dataset_gen": {"running": False, "logs": []},
    "dataset_builder": {"running": False, "logs": [], "cancel": False},
    "voice_assign": {"running": False, "logs": [], "cancel": False, "result": None, "error": None},
}

_jobs_lock = threading.Lock()
_single_lines_running = set()  # one token per line being generated on its own


def _start_job(task_name: str, job, busy_detail: str):
    """Run job() in a thread as the only job of process_state[task_name].

    "running" is set here, before answering the request, so that a second
    request cannot start the same job; it is cleared however the job ends.
    """
    state = process_state[task_name]
    with _jobs_lock:
        if state["running"]:
            raise HTTPException(status_code=400, detail=busy_detail)
        state["running"] = True
    state["logs"] = []
    if "cancel" in state:
        state["cancel"] = False

    def run():
        try:
            job()
        except Exception as e:
            logger.exception(f"Job {task_name} failed")
            state["logs"].append(f"Error: {e}")
        finally:
            state["running"] = False

    try:
        threading.Thread(target=run, daemon=True, name=f"job-{task_name}").start()
    except RuntimeError:
        state["running"] = False
        raise


# The endpoints that generate a preview or download an adapter are plain "def":
# FastAPI runs them in a thread and the page keeps answering. They could then
# overlap, so previews take turns on the GPU and downloads wait for each other.
_preview_lock = threading.Lock()
_download_lock = threading.Lock()
_builder_lock = threading.Lock()  # state.json of a dataset: read, change, save


def _unload_engine(reason: str):
    """Free the GPU for another program, once the preview in progress has finished."""
    with _preview_lock:
        if project_manager.engine is not None:
            logger.info(f"Unloading TTS engine for {reason}...")
            project_manager.engine = None
            gc.collect()


def _refuse_while_generating_audio():
    """Audio is stored by line number: no line may move while some are being generated."""
    if process_state["audio"]["running"] or _single_lines_running:
        raise HTTPException(status_code=409,
                            detail="Wait for the audio generation to finish, or stop it.")


def run_process(command: List[str], task_name: str):
    """Run a subprocess and stream its output into process_state logs."""
    state = process_state[task_name]

    logger.info(f"Starting task {task_name}: {' '.join(command)}")

    try:
        return_code = _stream_subprocess_to_logs(command, APP_DIR, state)

        if state.get("cancel"):
            state["logs"].append(f"Task {task_name} cancelled.")
        elif return_code == 0:
            state["logs"].append(f"Task {task_name} completed successfully.")
        else:
            state["logs"].append(f"Task {task_name} failed with return code {return_code}.")

    except Exception as e:
        logger.error(f"Error running {task_name}: {e}")
        state["logs"].append(f"Error: {str(e)}")
    finally:
        state["process"] = None


def _stream_subprocess_to_logs(command: List[str], cwd: str, state: dict, log_prefix: str = "", max_logs: int = 5000) -> int:
    """Run a subprocess, appending its merged stdout/stderr into state['logs'].

    Uses a reader thread + Queue so the drain loop can check state['cancel']
    between reads without any platform-specific I/O multiplexing (e.g. no
    select.select(), which does not work on Windows pipes).

    Returns the process exit code.
    """
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        # On Windows a pipe would use the ANSI code page: printing a name like
        # "Łukasz" would stop the script
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )

    if "process" in state:
        state["process"] = process

    log_queue: queue.Queue = queue.Queue()

    def _reader(stream, q):
        try:
            for line in stream:
                q.put(line)
        finally:
            q.put(None)

    reader = threading.Thread(target=_reader, args=(process.stdout, log_queue), daemon=True)
    reader.start()

    while True:
        try:
            line = log_queue.get(timeout=0.05)
        except queue.Empty:
            if state.get("cancel"):
                process.terminate()
            continue
        if line is None:
            break
        log_line = line.strip()
        if log_line:
            entry = f"{log_prefix}{log_line}" if log_prefix else log_line
            state["logs"].append(entry)
            if len(state["logs"]) > max_logs:
                state["logs"].pop(0)

    reader.join()
    process.wait()
    return process.returncode


def _child(root: str, name: str) -> str:
    """Path of a file or folder named by a request, which must be directly inside root."""
    try:
        return safe_child(root, name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid name.")

def _sanitize_name(name: str) -> str:
    """Make a string safe for use as a filename."""
    name = re.sub(r'[^\w\- ]', '', name).strip()
    name = re.sub(r'\s+', '_', name)
    return name.lower()

## ── Book series (several scripts sharing one cast of voices) ────

series_store = SeriesStore(DATA_DIR, SCRIPTS_DIR)


SERIES_OPEN_DETAIL = ("The voices of a book series are open for editing: "
                      "save or close them in the Book series tab first.")


def _output_name():
    """Name of the open script, for the files in output/; None if it has none."""
    name = script_name.current(DATA_DIR)
    if name:
        return name
    # Opened with a version that did not keep the name: look for the saved script
    saved = [f[:-5] for f in sorted(os.listdir(SCRIPTS_DIR)) if f.endswith(".json") and "." not in f[:-5]]
    return series_store.book_of_working_script(saved)


def _refuse_while_series_open():
    """While a series cast is open the working files hold the whole series: refuse per-book work."""
    if series_store.active():
        raise HTTPException(status_code=409, detail=SERIES_OPEN_DETAIL)


def _refuse_while_busy():
    for task in ("audio", "script", "persona", "review", "voice_assign"):
        if process_state[task]["running"]:
            raise HTTPException(status_code=409, detail="Wait for the running job to finish (script, voices or audio).")

def _load_manifest(path):
    """Load a JSON manifest file, returning [] on missing or corrupt file."""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, ValueError):
            pass
    return []

def _save_manifest(path, manifest):
    """Write a JSON manifest file."""
    atomic_json_write(manifest, path)
