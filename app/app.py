import os
import sys
import gc
import json
import shutil
import logging
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from request_origin import get_request_refusal
from pydantic import BaseModel
from typing import List, Optional, Dict
import re
import time
import queue
import threading
import zipfile
import requests
import asyncio
import tempfile
import subprocess
import aiofiles
from utils import atomic_json_write, config_path, safe_child, safe_extract_zip
from series import SeriesStore, SeriesError
import script_progress
import audio_chapters
from epub_book import extract_epub_chapters, chapter_index, select_text
import xml.etree.ElementTree as ET
from math import ceil

# Import ProjectManager
from project import ProjectManager, LINE_CHANGED
import languages
import prompt_library
from hf_utils import fetch_builtin_manifest, download_builtin_adapter, is_adapter_downloaded

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("AlexandriaUI")

app = FastAPI(title="Scriptorium (Alexandria)")

# Paths
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
CONFIG_PATH = config_path()
VOICE_CONFIG_PATH = os.path.join(ROOT_DIR, "voice_config.json")
SCRIPT_PATH = os.path.join(ROOT_DIR, "annotated_script.json")
AUDIOBOOK_PATH = os.path.join(ROOT_DIR, "cloned_audiobook.mp3")
M4B_PATH = os.path.join(ROOT_DIR, "audiobook.m4b")
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
SCRIPTS_DIR = os.path.join(ROOT_DIR, "scripts")
CHUNKS_PATH = os.path.join(ROOT_DIR, "chunks.json")
SCRIPT_PROGRESS_PATH = script_progress.progress_path(ROOT_DIR)
DESIGNED_VOICES_DIR = os.path.join(ROOT_DIR, "designed_voices")
CLONE_VOICES_DIR = os.path.join(ROOT_DIR, "clone_voices")
# Voice actors: voice_actors/<actor>/<voice>/ref.wav (+ optional ref.txt with its
# transcript). Installs made before the folder was renamed keep using "Voci".
VOICE_ACTORS_NAME = "Voci" if (os.path.isdir(os.path.join(ROOT_DIR, "Voci"))
                               and not os.path.isdir(os.path.join(ROOT_DIR, "voice_actors"))) else "voice_actors"
VOICE_ACTORS_DIR = os.path.join(ROOT_DIR, VOICE_ACTORS_NAME)
LORA_MODELS_DIR = os.path.join(ROOT_DIR, "lora_models")
LORA_DATASETS_DIR = os.path.join(ROOT_DIR, "lora_datasets")
BUILTIN_LORA_DIR = os.path.join(ROOT_DIR, "builtin_lora")
DATASET_BUILDER_DIR = os.path.join(ROOT_DIR, "dataset_builder")
PREPARER_SCRIPT_PATH = os.path.join(BASE_DIR, "alexandria_preparer.py")
PREPARER_OUTPUT_DIR = os.path.join(ROOT_DIR, "preparer_output")

os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(SCRIPTS_DIR, exist_ok=True)
os.makedirs(DESIGNED_VOICES_DIR, exist_ok=True)
os.makedirs(CLONE_VOICES_DIR, exist_ok=True)
os.makedirs(LORA_MODELS_DIR, exist_ok=True)
os.makedirs(LORA_DATASETS_DIR, exist_ok=True)
os.makedirs(DATASET_BUILDER_DIR, exist_ok=True)
os.makedirs(PREPARER_OUTPUT_DIR, exist_ok=True)

# Mount static files with absolute path
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Create voicelines directory if it doesn't exist to prevent startup error
VOICELINES_DIR = os.path.join(ROOT_DIR, "voicelines")
os.makedirs(VOICELINES_DIR, exist_ok=True)
app.mount("/voicelines", StaticFiles(directory=VOICELINES_DIR), name="voicelines")

# Designed voices directory for voice designer feature
app.mount("/designed_voices", StaticFiles(directory=DESIGNED_VOICES_DIR), name="designed_voices")

# Clone voices directory for user-uploaded reference audio
app.mount("/clone_voices", StaticFiles(directory=CLONE_VOICES_DIR), name="clone_voices")

# Voice actors' reference audio (listened to from the Voices tab)
os.makedirs(VOICE_ACTORS_DIR, exist_ok=True)
app.mount(f"/{VOICE_ACTORS_NAME}", StaticFiles(directory=VOICE_ACTORS_DIR), name="voice_actors")

# LoRA models directory for trained adapter test audio
app.mount("/lora_models", StaticFiles(directory=LORA_MODELS_DIR), name="lora_models")

# Built-in LoRA adapters directory
os.makedirs(BUILTIN_LORA_DIR, exist_ok=True)
app.mount("/builtin_lora", StaticFiles(directory=BUILTIN_LORA_DIR), name="builtin_lora")

# Dataset builder directory for preview audio
app.mount("/dataset_builder", StaticFiles(directory=DATASET_BUILDER_DIR), name="dataset_builder")

# Initialize Project Manager
project_manager = ProjectManager(ROOT_DIR)

# Reset any chunks stuck in "generating" from a prior interrupted session
if project_manager.load_chunks():
    _reset_count = project_manager.reset_generating()
    if _reset_count:
        print(f"Startup: reset {_reset_count} stuck 'generating' chunk(s) to 'pending'")
    del _reset_count

# CORS - configurable through CORS_ORIGINS, localhost only by default
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "http://127.0.0.1:4200,http://localhost:4200").split(",") if o.strip()]

# Cross-site and DNS-rebinding refusal. CORS only stops a page READING a
# response; this stops a web page the owner visits from SENDING one (a form
# POST to the local server, or a rebinding hostname). Registered before CORS
# so CORS still answers preflights. See request_origin.py.
_allowed_origins = _cors_origins + [o.strip() for o in os.environ.get("ALEXANDRIA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
_allowed_hosts = [h.strip() for h in os.environ.get("ALEXANDRIA_ALLOWED_HOSTS", "").split(",") if h.strip()]


@app.middleware("http")
async def _request_origin_gate(request, call_next):
    refusal = get_request_refusal(request.method, request.headers.get("host"),
                                  request.headers.get("origin"), request.headers.get("referer"),
                                  _allowed_origins, _allowed_hosts)
    if refusal:
        kind, reason = refusal
        # Same shape as HTTPException, so the web UI shows the reason
        return JSONResponse({"detail": reason}, status_code=400 if kind == "host" else 403)
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- System Helpers ---

def get_gpu_stats():
    """Get current GPU memory and utilization stats."""
    try:
        import torch
    except ImportError:
        return None

    if not torch.cuda.is_available():
        return None

    stats = {}
    try:
        # Memory stats (works for both NVIDIA and AMD ROCm)
        allocated = torch.cuda.memory_allocated() / 1e9  # GB
        reserved = torch.cuda.memory_reserved() / 1e9    # GB
        total = torch.cuda.get_device_properties(0).total_memory / 1e9  # GB

        stats['allocated_gb'] = allocated
        stats['reserved_gb'] = reserved
        stats['total_gb'] = total
        stats['allocated_percent'] = (allocated / total * 100) if total > 0 else 0

        # Try to get utilization via rocm-smi for AMD GPUs
        try:
            result = subprocess.run(
                ['/opt/rocm/bin/rocm-smi', '--showuse', '--json'],
                capture_output=True,
                text=True,
                timeout=2
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                for card_key, card_data in data.items():
                    if not isinstance(card_data, dict):
                        continue
                    for key in ('GPU use (%)', 'GPU Use (%)', 'GPU Activity'):
                        gpu_use_str = card_data.get(key)
                        if gpu_use_str is not None and gpu_use_str != 'N/A':
                            stats['utilization_percent'] = float(gpu_use_str)
                            break
                    break
        except Exception:
            stats['utilization_percent'] = None

    except Exception as e:
        logger.debug(f"Could not get GPU stats: {e}")
        return None

    return stats

def check_disk_space(path, required_gb):
    """Check if disk has enough space. Returns (has_space, free_gb)."""
    try:
        stat = shutil.disk_usage(path)
        free_gb = stat.free / (1024 ** 3)
        return free_gb >= required_gb, free_gb
    except Exception:
        return True, 0

@app.get("/api/system/stats")
async def get_system_stats():
    """Return GPU and Disk statistics."""
    gpu = get_gpu_stats()
    # Check root dir for disk space
    has_space, free_gb = check_disk_space(ROOT_DIR, 1.0) # 1GB threshold for generic warning
    
    return {
        "gpu": gpu,
        "disk": {
            "free_gb": round(free_gb, 2),
            "low_space": not has_space
        }
    }

# Data Models
class LLMConfig(BaseModel):
    base_url: str
    api_key: str
    model_name: str
    provider: str = "local"  # "local" (OpenAI-compatible server) or "claude" (Anthropic API)

class ClaudeConfig(BaseModel):
    api_key: str = ""  # empty = ANTHROPIC_API_KEY or an `ant auth login` profile
    model: str = "claude-opus-5-5"
    effort: str = "low"  # low | medium | high: how much Claude thinks per chunk
    max_tokens: int = 32000

class TTSConfig(BaseModel):
    mode: str = "local"  # "local" or "external"
    url: str = "http://127.0.0.1:7860"  # external mode only
    device: str = "auto"  # local mode: "auto", "cuda:0", "cpu", etc.
    language: str = "English"  # TTS language, also the book language (picks the prompts)
    parallel_workers: int = 2  # concurrent TTS workers
    batch_seed: Optional[int] = None  # Single seed for batch mode, None/-1 = random
    compile_codec: bool = False  # torch.compile the codec for ~3-4x batch throughput (slow first run)
    sub_batch_enabled: bool = True  # split batch by text length to reduce padding waste
    sub_batch_min_size: int = 4  # minimum chunks per sub-batch before allowing a split
    sub_batch_ratio: float = 5.0  # max longest/shortest length ratio before splitting
    sub_batch_max_items: int = 0  # hard cap on sequences per sub-batch (0 = auto from VRAM estimate)
    batch_group_by_type: bool = False  # group chunks by voice type for efficient batching
    pause_between_speakers_ms: int = 500  # silence (ms) between different speakers during merge
    pause_same_speaker_ms: int = 250  # silence (ms) when same speaker continues during merge
    # Engine for clone voices: "qwen" (Qwen3-TTS) or "chatterbox" (Chatterbox Multilingual,
    # installed in app/env_chatterbox by install/chatterbox.bat)
    clone_engine: str = "qwen"
    chatterbox_exaggeration: float = 0.5  # emotion intensity, 0.25 - 2
    chatterbox_cfg_weight: float = 0.5  # adherence to the reference / pacing, 0 - 1
    chatterbox_temperature: float = 0.8
    # Settings edited by hand in config.json (clone_language, clone_temperature,
    # chatterbox_python...) are kept when the page saves the configuration.
    model_config = {"extra": "allow"}

class GenerationConfig(BaseModel):
    chunk_size: int = 3000
    max_tokens: int = 4096
    temperature: float = 0.6
    top_p: float = 0.8
    top_k: int = 0
    min_p: float = 0
    presence_penalty: float = 0.0
    banned_tokens: List[str] = []
    merge_narrators: bool = False
    llm_thinking: bool = False  # let reasoning models think before answering (slower, may never finish)

class PromptConfig(BaseModel):
    system_prompt: Optional[str] = None
    user_prompt: Optional[str] = None
    review_system_prompt: Optional[str] = None
    review_user_prompt: Optional[str] = None
    persona_system_prompt: Optional[str] = None
    persona_user_prompt: Optional[str] = None
    persona_advanced_prompt: Optional[str] = None

class MiniMaxConfig(BaseModel):
    provider: str = "none"  # "none" or "minimax": cloud voice cloning / design
    api_key: str = ""  # empty = MINIMAX_API_KEY environment variable
    region: str = "global"  # "global" (api.minimax.io) or "china" (api.minimaxi.com)
    voice_clone_model: str = "speech-2.8-hd"  # speech-2.8-hd, speech-2.6-hd, speech-02-hd, speech-01-hd

class AppConfig(BaseModel):
    llm: LLMConfig
    claude: Optional[ClaudeConfig] = None
    minimax: Optional[MiniMaxConfig] = None
    tts: TTSConfig
    prompts: Optional[PromptConfig] = None
    generation: Optional[GenerationConfig] = None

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


class AutoAssignRequest(BaseModel):
    actor: str
    reanalyze: bool = False  # ask the LLM again about every character, ignoring the cache


class AssignmentItem(BaseModel):
    name: str
    voice: str
    alias_of: Optional[str] = None


class ApplyAssignmentRequest(BaseModel):
    actor: str
    assignments: List[AssignmentItem]


class ActorRefTextRequest(BaseModel):
    actor: str
    voice: str
    text: str = ""

class ChunkUpdate(BaseModel):
    text: Optional[str] = None
    instruct: Optional[str] = None
    speaker: Optional[str] = None
    pause_after: Optional[int] = None

class BatchGenerateRequest(BaseModel):
    indices: List[int]

class VoiceDesignPreviewRequest(BaseModel):
    description: str
    sample_text: str
    language: Optional[str] = None

class VoiceDesignSaveRequest(BaseModel):
    name: str
    description: str
    sample_text: str
    preview_file: str

class LoraTrainingRequest(BaseModel):
    name: str
    dataset_id: str
    epochs: int = 5
    lr: float = 5e-6
    batch_size: int = 1
    lora_r: int = 32
    lora_alpha: int = 128
    gradient_accumulation_steps: int = 8
    language: str = "english"

class LoraTestRequest(BaseModel):
    adapter_id: str
    text: str
    instruct: str = ""

class LoraDatasetSample(BaseModel):
    emotion: str = ""
    text: str

class LoraGenerateDatasetRequest(BaseModel):
    name: str
    description: str  # root voice description
    samples: Optional[List[LoraDatasetSample]] = None  # emotion+text pairs
    texts: Optional[List[str]] = None  # legacy: flat text list (no emotions)
    language: Optional[str] = None

class DatasetSampleGenRequest(BaseModel):
    description: str      # full voice description (root + emotion already combined by frontend)
    text: str
    dataset_name: str     # working directory name
    sample_index: int     # row number
    seed: int = -1        # -1 = random, >= 0 = manual seed

class DatasetBatchGenRequest(BaseModel):
    name: str
    description: str      # root voice description
    samples: List[LoraDatasetSample]
    indices: Optional[List[int]] = None  # which rows to generate (None = all)
    global_seed: int = -1 # -1 = random, >= 0 = same seed for all lines
    seeds: Optional[List[int]] = None  # per-line seeds (overrides global_seed)

class DatasetSaveRequest(BaseModel):
    name: str
    ref_index: int = 0    # which sample to use as ref.wav

class DatasetBuilderCreateRequest(BaseModel):
    name: str

class DatasetBuilderUpdateMetaRequest(BaseModel):
    name: str
    description: str = ""
    global_seed: str = ""

class DatasetBuilderUpdateRowsRequest(BaseModel):
    name: str
    rows: List[dict]  # [{emotion, text, seed}]

class ContextualReviewRequest(BaseModel):
    window_size: int = 4

class GeneratePersonasRequest(BaseModel):
    advanced: bool = False
    batch_size: int = 40

class PreparerConfig(BaseModel):
    audio_filename: str
    output_filename: str = "alexandria_dataset.zip"
    lang: str = "en"
    min_confidence: float = 0.85
    min_snr: int = 25

class BatchPreparerTask(BaseModel):
    audio_filename: str
    output_filename: str

class BatchPreparerRequest(BaseModel):
    tasks: List[BatchPreparerTask]
    lang: str = "en"
    min_confidence: float = 0.85
    min_snr: int = 25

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
    "preparer": {"running": False, "logs": [], "cancel": False, "process": None, "status": "idle", "output_file": None},
    "batch_preparer": {"running": False, "logs": [], "cancel": False, "tasks": [], "current_task_idx": -1},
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
        return_code = _stream_subprocess_to_logs(command, BASE_DIR, state)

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


# Endpoints

@app.get("/")
async def read_index():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )

@app.get("/favicon.ico")
async def read_favicon():
    favicon_path = os.path.join(ROOT_DIR, "icon.png")
    if os.path.exists(favicon_path):
        return FileResponse(favicon_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Favicon not found")

@app.get("/api/config")
async def get_config():
    default_config = {
        "llm": {
            "base_url": "http://localhost:11434/v1",
            "api_key": "local",
            "model_name": "richardyoung/qwen3-14b-abliterated:Q8_0"
        },
        "tts": {
            "mode": "local",
            "url": "http://127.0.0.1:7860",
            "device": "auto",
            "language": "English"
        },
        "prompts": {
            "system_prompt": "",
            "user_prompt": ""
        }
    }

    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = default_config

    # Prompts the user has not edited show the defaults of the book language
    defaults = prompt_library.defaults(languages.book_language(config))
    prompts = config.get("prompts") or {}
    for key, default in defaults.items():
        if prompt_library.is_default(key, prompts.get(key)):
            prompts[key] = default
    config["prompts"] = prompts

    # Include current input file info if available
    state_path = os.path.join(ROOT_DIR, "state.json")
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as sf:
                state = json.load(sf)
            input_path = state.get("input_file_path", "")
            if input_path and os.path.exists(input_path):
                config["current_file"] = os.path.basename(input_path)
        except (json.JSONDecodeError, ValueError):
            pass

    return config

@app.get("/api/default_prompts")
async def get_default_prompts(language: Optional[str] = None):
    """Default prompts for a book language (the configured one when omitted)."""
    if language is None and os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            language = languages.book_language(json.load(f))
    return prompt_library.defaults(language)

@app.post("/api/config")
async def save_config(config: AppConfig):
    os.makedirs(os.path.dirname(CONFIG_PATH) or ".", exist_ok=True)
    data = config.model_dump()
    # The program started for Chatterbox is chosen only by editing config.json:
    # a request must not be able to pick an executable (the saved value is kept below)
    data["tts"].pop("chatterbox_python", None)
    # Sections the page did not send keep their saved values
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        for key in ("claude", "minimax"):
            if data.get(key) is None and saved.get(key) is not None:
                data[key] = saved[key]
        # TTS settings that only exist in config.json (clone_language, chatterbox_python...)
        for key, value in (saved.get("tts") or {}).items():
            data["tts"].setdefault(key, value)
    # A prompt equal to a shipped default is stored empty, so it keeps following
    # the book language; only real edits are saved.
    for key, value in (data.get("prompts") or {}).items():
        if key in prompt_library.CONFIG_KEYS and prompt_library.is_default(key, value):
            data["prompts"][key] = ""
    atomic_json_write(data, CONFIG_PATH)
    # Reset engine so it picks up new TTS settings on next use
    project_manager.engine = None
    return {"status": "saved"}

def _load_state():
    state_path = os.path.join(ROOT_DIR, "state.json")
    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except (json.JSONDecodeError, ValueError):
                pass
    return {}


def _save_state(state):
    atomic_json_write(state, os.path.join(ROOT_DIR, "state.json"))


def _chapters_path_for(txt_path: str) -> str:
    return txt_path.rsplit('.', 1)[0] + '.chapters.json'


def _selection_path_for(txt_path: str) -> str:
    """Text of the selected chapters, given to the script generator."""
    return txt_path.rsplit('.', 1)[0] + '.selection.txt'


def _current_chapters():
    """(chapter index, input text path) of the uploaded EPUB, or (None, path)."""
    state = _load_state()
    input_file = state.get("input_file_path") or ""
    path = state.get("chapters_path")
    if not input_file or not path or not os.path.exists(path):
        return None, input_file
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None, input_file
    if data.get("text_file") != os.path.basename(input_file):
        return None, input_file
    return data.get("chapters") or None, input_file


@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    _refuse_while_series_open()
    file_path = _child(UPLOADS_DIR, file.filename)
    async with aiofiles.open(file_path, 'wb') as out_file:
        content = await file.read()
        await out_file.write(content)

    # Convert EPUB to plain text (chapters joined by a blank line) and keep
    # the chapter list next to it, so the Script tab can pick chapters.
    chapters = None
    chapters_path = None
    if file.filename.lower().endswith('.epub'):
        try:
            epub_chapters = extract_epub_chapters(file_path)
        except Exception as e:
            os.remove(file_path)
            raise HTTPException(status_code=400, detail=f"Failed to process EPUB: {e}")
        text = '\n\n'.join(ch["text"] for ch in epub_chapters)
        if not text.strip():
            os.remove(file_path)
            raise HTTPException(status_code=400, detail="No readable text content found in EPUB.")
        txt_path = file_path.rsplit('.', 1)[0] + '.txt'
        with open(txt_path, 'w', encoding='utf-8') as f:
            f.write(text)
        file_path = txt_path
        chapters = chapter_index(epub_chapters)
        chapters_path = _chapters_path_for(txt_path)
        atomic_json_write({"text_file": os.path.basename(txt_path), "chapters": chapters}, chapters_path)

    # Save input path to state.json to be compatible with original scripts if needed
    state = _load_state()
    state["input_file_path"] = file_path
    state.pop("chapter_selection", None)
    if chapters_path:
        state["chapters_path"] = chapters_path
    else:
        state.pop("chapters_path", None)
    _save_state(state)

    return {"filename": file.filename, "path": file_path, "chapters": chapters}


@app.get("/api/chapters")
async def get_chapters():
    """Chapters of the uploaded EPUB (empty for plain text) and the last selection."""
    chapters, input_file = _current_chapters()
    selection = _load_state().get("chapter_selection")
    return {
        "input_name": os.path.basename(input_file) if input_file else "",
        "chapters": chapters or [],
        "selected": selection if chapters and selection is not None else None,
        "chars_per_minute": 900,
    }

class GenerateScriptRequest(BaseModel):
    single_speaker: bool = False
    speaker_name: str = "Narratore"
    instruct: str = "Neutral narration."
    # Continue the run saved in script_progress.json instead of starting over.
    resume: bool = False
    # With resume: (re)generate only these chunks (1-based). Empty = pending + failed.
    chunks: List[int] = []
    # EPUB only: indices (0-based) of the chapters to put in the script.
    # None = the whole book.
    chapters: Optional[List[int]] = None

@app.post("/api/generate_script")
async def generate_script(request: GenerateScriptRequest = GenerateScriptRequest()):
    _refuse_while_series_open()
    if process_state["script"]["running"]:
        raise HTTPException(status_code=400, detail="Script generation already running")

    if request.resume:
        progress = script_progress.load_progress(SCRIPT_PROGRESS_PATH)
        if not progress:
            raise HTTPException(status_code=400, detail="There is no generation to resume.")
        total = len(progress["chunks"])
        bad = [i for i in request.chunks if i < 1 or i > total]
        if bad:
            raise HTTPException(status_code=400, detail=f"No such chunks: {bad}")
        cmd = [sys.executable, "-u", "generate_script.py", "--resume"]
        if request.chunks:
            cmd += ["--chunks", ",".join(str(i) for i in sorted(set(request.chunks)))]
        _start_job("script", lambda: run_process(cmd, "script"), "Script generation already running")
        return {"status": "started", "resume": True}

    # Get input file from state.json
    state_path = os.path.join(ROOT_DIR, "state.json")
    if not os.path.exists(state_path):
        raise HTTPException(status_code=400, detail="No input file selected")

    with open(state_path, "r", encoding="utf-8") as f:
        state = json.load(f)
        input_file = state.get("input_file_path")

    if not input_file:
         raise HTTPException(status_code=400, detail="No input file found in state")

    # Only the selected chapters go into the generation input; the script,
    # and so the audio, contain nothing else.
    chapters, _ = _current_chapters()
    state = _load_state()
    if chapters and request.chapters is not None:
        selected = sorted({i for i in request.chapters if 0 <= i < len(chapters)})
        if not selected:
            raise HTTPException(status_code=400, detail="Select at least one chapter.")
        state["chapter_selection"] = selected
        if len(selected) < len(chapters):
            with open(input_file, "r", encoding="utf-8") as f:
                full_text = f.read()
            selection_file = _selection_path_for(input_file)
            with open(selection_file, "w", encoding="utf-8") as f:
                f.write(select_text(full_text, chapters, selected))
            logger.info(f"Script from {len(selected)} of {len(chapters)} chapters")
            input_file = selection_file
    else:
        state.pop("chapter_selection", None)
    state["generation_input_path"] = input_file
    _save_state(state)

    cmd = [sys.executable, "-u", "generate_script.py", input_file]
    if request.single_speaker:
        cmd += [
            "--single-speaker",
            "--speaker-name", request.speaker_name or "Narratore",
            "--instruct", request.instruct or "Neutral narration.",
        ]
    _start_job("script", lambda: run_process(cmd, "script"), "Script generation already running")
    return {"status": "started"}


@app.post("/api/cancel_script")
async def cancel_script():
    """Stop script generation. Chunks finished so far stay saved and can be resumed."""
    state = process_state["script"]
    if not state["running"]:
        return {"status": "not_running"}
    state["cancel"] = True
    state["logs"].append("Stop requested: saving progress...")
    return {"status": "cancelling"}


def _load_settled_progress():
    """Load script_progress.json; when no generation is running, chunks left
    half-regenerated by a killed run get their previous result back (in memory)."""
    progress = script_progress.load_progress(SCRIPT_PROGRESS_PATH)
    if progress and not process_state["script"]["running"]:
        script_progress.restore_unprocessed(progress)
    return progress


def _current_input_file():
    """The text the last generation was started from: the uploaded book or its chapter selection."""
    state = _load_state()
    input_file = state.get("input_file_path") or ""
    generated = state.get("generation_input_path") or ""
    if input_file and generated in (input_file, _selection_path_for(input_file)):
        return generated
    return input_file


@app.get("/api/script_progress")
async def get_script_progress():
    """Chunk-by-chunk state of the current/last LLM script generation (no texts)."""
    progress = _load_settled_progress()
    if not progress:
        return {"exists": False, "running": process_state["script"]["running"]}
    data = script_progress.summary(progress, running=process_state["script"]["running"])
    current = _current_input_file()
    data["current_input_name"] = os.path.basename(current) if current else ""
    data["matches_current_input"] = bool(current) and (
        os.path.abspath(current) == os.path.abspath(progress.get("source_file", "")))
    return data


@app.get("/api/review_progress")
async def get_review_progress():
    """Batch-by-batch state of the current/last script review (review_progress.json)."""
    running = process_state["review"]["running"]
    path = os.path.join(ROOT_DIR, "review_progress.json")
    if not os.path.exists(path):
        return {"exists": False, "running": running}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"exists": False, "running": running}
    if data.get("status") == "running" and not running:
        data["status"] = "interrupted"  # the process ended without saving its final state
    data["exists"] = True
    data["running"] = running
    return data


@app.get("/api/script_progress/chunk/{index}")
async def get_script_progress_chunk(index: int):
    """Full detail of one chunk: source text, generated entries, missing passages."""
    progress = _load_settled_progress()
    if not progress:
        raise HTTPException(status_code=404, detail="No saved generation.")
    if index < 1 or index > len(progress["chunks"]):
        raise HTTPException(status_code=404, detail="No such chunk.")
    return progress["chunks"][index - 1]


@app.get("/api/script_progress/entries")
async def get_script_progress_entries():
    """Partial script: entries of every chunk generated so far, in book order."""
    progress = _load_settled_progress()
    if not progress:
        raise HTTPException(status_code=404, detail="No saved generation.")
    return script_progress.assembled_entries(progress)


@app.post("/api/script_progress/apply")
async def apply_script_progress():
    """Use the partial script: write the chunks generated so far as the working script."""
    _refuse_while_series_open()
    if process_state["script"]["running"]:
        raise HTTPException(status_code=400, detail="Wait for the generation to finish, or stop it.")
    progress = _load_settled_progress()
    if not progress:
        raise HTTPException(status_code=404, detail="No saved generation.")
    entries = script_progress.assembled_entries(progress)
    if not entries:
        raise HTTPException(status_code=400, detail="No entries have been generated yet.")
    atomic_json_write(entries, SCRIPT_PATH)
    if os.path.exists(CHUNKS_PATH):
        os.remove(CHUNKS_PATH)
    counts = script_progress.counts(progress)
    missing = [ch["index"] for ch in progress["chunks"] if ch.get("status") in ("pending", "failed")]
    return {"status": "ok", "entries": len(entries), "counts": counts, "missing_chunks": missing}

@app.post("/api/review_script")
async def review_script():
    _refuse_while_series_open()
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=400, detail="No annotated script found. Generate a script first.")

    if process_state["review"]["running"]:
        raise HTTPException(status_code=400, detail="Script review already running")

    _start_job("review", lambda: run_process([sys.executable, "-u", "review_script.py"], "review"),
               "Script review already running")
    return {"status": "started"}

@app.post("/api/review_script_contextual")
async def review_script_contextual(request: ContextualReviewRequest):
    _refuse_while_series_open()
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=400, detail="No annotated script found. Generate a script first.")

    if process_state["review"]["running"]:
        raise HTTPException(status_code=400, detail="Script review already running")

    window_size = max(1, min(int(request.window_size or 4), 12))
    total_entries = 0
    try:
        with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
            total_entries = len(json.load(f))
    except (json.JSONDecodeError, ValueError, OSError):
        total_entries = 0

    review_batch_size = 25
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                review_batch_size = max(1, int(cfg.get("generation", {}).get("review_batch_size", 25)))
        except (json.JSONDecodeError, ValueError, TypeError, OSError):
            review_batch_size = 25

    estimated_calls = ceil(total_entries / review_batch_size) if total_entries else 0
    command = [sys.executable, "-u", "review_script.py", "--context-window", str(window_size)]
    _start_job("review", lambda: run_process(command, "review"), "Script review already running")
    return {
        "status": "started",
        "mode": "contextual",
        "window_size": window_size,
        "batch_size": review_batch_size,
        "total_entries": total_entries,
        "estimated_calls": estimated_calls,
    }

@app.get("/api/annotated_script")
async def get_annotated_script():
    """Return the current working annotated_script.json."""
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=404, detail="No annotated script found")
    with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

@app.get("/api/status/{task_name}")
async def get_status(task_name: str):
    if task_name not in process_state:
        raise HTTPException(status_code=404, detail="Task not found")
    state = dict(process_state[task_name])
    state.pop("process", None)
    return state

@app.get("/api/voices")
async def get_voices():
    # Parse voices directly from the current script (no stale cache)
    voices_list = []
    if os.path.exists(SCRIPT_PATH):
        try:
            with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
                script_data = json.load(f)
            voices_set = set()
            for entry in script_data:
                speaker = (entry.get("speaker") or entry.get("type") or "").strip()
                if speaker:
                    voices_set.add(speaker)
            voices_list = sorted(voices_set)
        except (json.JSONDecodeError, ValueError):
            pass

    if not voices_list:
        return []

    # Combine with config
    voice_config = {}
    if os.path.exists(VOICE_CONFIG_PATH):
        try:
            with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
                voice_config = json.load(f)
        except (json.JSONDecodeError, ValueError):
            voice_config = {}

    missing_speakers = {voice_name for voice_name in voices_list if voice_name not in voice_config}

    result = []
    for voice_name in voices_list:
        config = voice_config.get(voice_name, {})
        result.append({
            "name": voice_name,
            "config": config,
            "persona_pending": voice_name in missing_speakers
        })
    return result


@app.post("/api/generate_personas")
def generate_personas(request: GeneratePersonasRequest = GeneratePersonasRequest()):
    """Generate LLM-derived voice persona descriptions and VoiceDesign previews.

    This runs `app/generate_personas.py` which:
    - reads `annotated_script.json`,
    - asks the configured LLM to produce a short `description` and `ref_text` for each character,
    - uses the VoiceDesign model to synthesize a preview and saves it,
    - updates `voice_config.json` with a clone-style reference for each character.
    """
    if process_state["persona"]["running"]:
        raise HTTPException(status_code=400, detail="Persona generation already running")

    # Unload TTS engine to free GPU for the subprocess
    _unload_engine("persona generation")

    command = [sys.executable, "-u", "generate_personas.py"]
    if request.advanced:
        batch_size = max(1, min(int(request.batch_size or 40), 200))
        command.extend(["--advanced", "--batch-size", str(batch_size)])
    _start_job("persona", lambda: run_process(command, "persona"), "Persona generation already running")
    return {"status": "started", "advanced": request.advanced}


@app.post("/api/cancel_persona")
async def cancel_persona():
    if not process_state["persona"]["running"]:
        return {"status": "idle"}

    process_state["persona"]["cancel"] = True
    process_state["persona"]["logs"].append("[CANCEL] Cancellation requested")

    proc = process_state["persona"].get("process")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception as e:
            logger.warning(f"Failed to terminate persona process cleanly: {e}")

    return {"status": "cancelling"}

@app.post("/api/save_voice_config")
async def save_voice_config(config_data: Dict[str, VoiceConfigItem]):
    # Read existing to preserve any fields not sent?
    # For now, we assume frontend sends full config or we just overwrite specific keys

    current_config = {}
    if os.path.exists(VOICE_CONFIG_PATH):
        with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
            try:
                current_config = json.load(f)
            except (json.JSONDecodeError, ValueError):
                pass

    # Update current config with new data
    for voice_name, config in config_data.items():
        # Convert Pydantic model to dict
        current_config[voice_name] = config.model_dump()

    atomic_json_write(current_config, VOICE_CONFIG_PATH)

    return {"status": "saved"}

@app.get("/api/audiobook")
async def get_audiobook():
    if not os.path.exists(AUDIOBOOK_PATH):
        raise HTTPException(status_code=404, detail="Audiobook not found")
    return FileResponse(AUDIOBOOK_PATH, filename="audiobook.mp3", media_type="audio/mpeg")

# --- Chunk Management Endpoints ---

_chunks_body_cache = {"key": None, "body": None}

@app.get("/api/chunks")
async def get_chunks():
    # chunks.json is already valid JSON (written atomically): send it as it is,
    # cached on its modification time. Re-reading and re-serializing ~7000 chunks
    # with jsonable_encoder on the main thread for every request used to take the
    # GIL away from audio generation while the page was open.
    from starlette.responses import Response
    path = project_manager.chunks_path
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key is not None:
        if _chunks_body_cache["key"] != key:
            with open(path, "rb") as f:
                body = f.read()
            try:
                json.loads(body)
            except ValueError:
                body = None  # corrupted file: let load_chunks() handle it
            if body is not None:
                _chunks_body_cache["key"] = key
                _chunks_body_cache["body"] = body
        if _chunks_body_cache["key"] == key:
            return Response(content=_chunks_body_cache["body"], media_type="application/json")
    chunks = project_manager.load_chunks()
    return Response(content=json.dumps(chunks, ensure_ascii=False).encode("utf-8"),
                    media_type="application/json")

class ChapterRenameRequest(BaseModel):
    title: str


@app.get("/api/audio_chapters")
def get_audio_chapters():
    """Chapters of the working script with the progress of their audio ([] when unknown)."""
    return {"chapters": project_manager.chapter_summary()}


@app.post("/api/audio_chapters/{index}")
def rename_audio_chapter(index: int, request: ChapterRenameRequest):
    """Change the title of a chapter (the one shown by audiobook players)."""
    if not request.title.strip():
        raise HTTPException(status_code=400, detail="Enter a title for the chapter.")
    if not audio_chapters.rename(ROOT_DIR, index, request.title):
        raise HTTPException(status_code=404, detail="Chapter not found")
    return {"status": "saved"}


class ChunkRestoreRequest(BaseModel):
    chunk: dict
    at_index: int

@app.post("/api/chunks/restore")
async def restore_chunk(request: ChunkRestoreRequest):
    """Re-insert a previously deleted chunk at a specific index."""
    _refuse_while_generating_audio()
    chunks = project_manager.restore_chunk(request.at_index, request.chunk)
    if chunks is None:
        raise HTTPException(status_code=400, detail="Failed to restore chunk")
    return {"status": "ok", "total": len(chunks)}

@app.post("/api/chunks/{index}")
async def update_chunk(index: int, update: ChunkUpdate):
    data = update.model_dump(exclude_unset=True)
    chunk = project_manager.update_chunk(index, data)
    if not chunk:
        raise HTTPException(status_code=404, detail="Chunk not found")
    logger.info(f"Chunk {index} updated: {', '.join(data)}")  # never the text of the book
    return chunk

@app.post("/api/chunks/{index}/insert")
async def insert_chunk(index: int):
    """Insert an empty chunk after the given index."""
    _refuse_while_generating_audio()
    chunks = project_manager.insert_chunk(index)
    if chunks is None:
        raise HTTPException(status_code=404, detail="Invalid chunk index")
    return {"status": "ok", "total": len(chunks)}

@app.delete("/api/chunks/{index}")
async def delete_chunk(index: int):
    """Delete a chunk at the given index."""
    _refuse_while_generating_audio()
    result = project_manager.delete_chunk(index)
    if result is None:
        raise HTTPException(status_code=400, detail="Cannot delete chunk (invalid index or last remaining chunk)")
    deleted, chunks = result
    return {"status": "ok", "deleted": deleted, "total": len(chunks)}

@app.post("/api/chunks/{index}/generate")
async def generate_chunk_endpoint(index: int):
    _refuse_while_series_open()
    chunks = project_manager.load_chunks()
    if not (0 <= index < len(chunks)):
        raise HTTPException(status_code=404, detail="Invalid chunk index")
    if not chunks[index].get("text", "").strip():
        raise HTTPException(status_code=400, detail="Cannot generate audio for an empty line")

    token = object()

    def task():
        try:
            project_manager.generate_chunk_audio(index)
        finally:
            _single_lines_running.discard(token)

    _single_lines_running.add(token)
    try:
        threading.Thread(target=task, daemon=True, name=f"line-{index}").start()
    except RuntimeError:
        _single_lines_running.discard(token)
        raise
    return {"status": "started"}

_MERGE_PHASES = {
    # phase: (label, start %, end % of the whole job)
    "load": ("Phase 1/3 · loading files", 0.0, 45.0),
    "combine": ("Phase 2/3 · joining", 45.0, 55.0),
    "export": ("Phase 3/3 · final encoding", 55.0, 100.0),
}


def _fmt_hms(seconds):
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _make_merge_progress(state):
    """Progress callback(phase, done, total) for merge/M4B jobs.

    Keeps state["progress"] (read by /api/status/...) and rewrites the last
    log line instead of appending one line per update.
    """
    t_start = time.time()
    phase_start = {}

    def cb(phase, done, total):
        label, lo, hi = _MERGE_PHASES.get(phase, (phase, 0.0, 100.0))
        now = time.time()
        phase_start.setdefault(phase, now)
        frac = (done / total) if total else 1.0
        frac = max(0.0, min(1.0, frac))
        percent = lo + (hi - lo) * frac
        elapsed_phase = now - phase_start[phase]
        eta = (elapsed_phase / frac - elapsed_phase) if 0.02 < frac < 1.0 and elapsed_phase > 2 else None
        if phase == "export":
            detail = f"{_fmt_hms(done)} / {_fmt_hms(total)} of audio"
        else:
            detail = f"{int(done)}/{int(total)}"
        line = f"[{percent:5.1f}%] {label}: {detail}"
        if eta is not None:
            line += f" — about {_fmt_hms(eta)} to finish this phase"
        state["progress"] = {
            "phase": phase, "label": label, "done": done, "total": total,
            "percent": round(percent, 1), "eta_phase_s": None if eta is None else int(eta),
            "elapsed_s": int(now - t_start), "detail": detail,
        }
        logs = state["logs"]
        if logs and logs[-1].startswith("[") and "%]" in logs[-1][:9]:
            logs[-1] = line
        else:
            logs.append(line)

    return cb


@app.post("/api/merge")
async def merge_audio_endpoint():
    _refuse_while_series_open()
    # The merge shares the state of the audio generation and unloads the TTS
    # models at the end: the two never run together
    _refuse_while_generating_audio()

    def task():
        process_state["audio"]["logs"] = ["Starting merge..."]
        process_state["audio"]["progress"] = None
        t0 = time.time()
        try:
            success, msg = project_manager.merge_audio(
                progress=_make_merge_progress(process_state["audio"]))
            process_state["audio"]["logs"].append(f"Total time: {_fmt_hms(time.time() - t0)}")
            if success:
                process_state["audio"]["logs"].append(f"Merge complete: {msg}")
            else:
                process_state["audio"]["logs"].append(f"Merge failed: {msg}")
        except Exception as e:
            process_state["audio"]["logs"].append(f"Merge error: {e}")
        finally:
            # Full conversion is done — free TTS models from VRAM
            engine = project_manager.engine
            if engine is not None:
                try:
                    engine.unload_models()
                except Exception as e:
                    process_state["audio"]["logs"].append(f"Model unload warning: {e}")
            process_state["audio"]["progress"] = None

    _start_job("audio", task, "Audio generation already running")
    return {"status": "started"}

@app.post("/api/unload")
def unload_models_endpoint():
    """Manually free cached TTS models from VRAM."""
    engine = project_manager.engine
    if engine is None:
        return {"status": "noop", "unloaded": []}
    with _preview_lock:
        unloaded = engine.unload_models()
    return {"status": "ok", "unloaded": unloaded}

@app.post("/api/export_audacity")
async def export_audacity_endpoint():
    _refuse_while_series_open()
    if process_state["audacity_export"]["running"]:
        raise HTTPException(status_code=400, detail="Audacity export already running")

    def task():
        process_state["audacity_export"]["logs"] = ["Starting Audacity export..."]
        try:
            success, msg = project_manager.export_audacity()
            if success:
                process_state["audacity_export"]["logs"].append(f"Export complete: {msg}")
            else:
                process_state["audacity_export"]["logs"].append(f"Export failed: {msg}")
        except Exception as e:
            process_state["audacity_export"]["logs"].append(f"Export error: {e}")

    _start_job("audacity_export", task, "Audacity export already running")
    return {"status": "started"}

@app.get("/api/export_audacity")
async def get_audacity_export():
    zip_path = os.path.join(ROOT_DIR, "audacity_export.zip")
    if not os.path.exists(zip_path):
        raise HTTPException(status_code=404, detail="Audacity export not found. Generate it first.")
    return FileResponse(zip_path, filename="audacity_export.zip", media_type="application/zip")

class M4bExportRequest(BaseModel):
    per_chunk_chapters: bool = False
    title: str = ""
    author: str = ""
    narrator: str = ""
    year: str = ""
    description: str = ""

@app.post("/api/merge_m4b")
async def merge_m4b_endpoint(request: M4bExportRequest):
    _refuse_while_series_open()
    if process_state["m4b_export"]["running"]:
        raise HTTPException(status_code=400, detail="M4B export already running")

    def task():
        process_state["m4b_export"]["logs"] = ["Starting M4B export..."]
        process_state["m4b_export"]["progress"] = None
        try:
            meta = {
                "title": request.title,
                "author": request.author,
                "narrator": request.narrator,
                "year": request.year,
                "description": request.description,
                "cover_path": os.path.join(ROOT_DIR, "m4b_cover.jpg") if os.path.exists(os.path.join(ROOT_DIR, "m4b_cover.jpg")) else "",
            }
            success, msg = project_manager.merge_m4b(
                per_chunk_chapters=request.per_chunk_chapters, metadata=meta,
                progress=_make_merge_progress(process_state["m4b_export"]))
            if success:
                process_state["m4b_export"]["logs"].append(f"Export complete: {msg}")
            else:
                process_state["m4b_export"]["logs"].append(f"Export failed: {msg}")
        except Exception as e:
            process_state["m4b_export"]["logs"].append(f"Export error: {e}")
        finally:
            process_state["m4b_export"]["progress"] = None

    _start_job("m4b_export", task, "M4B export already running")
    return {"status": "started"}

@app.get("/api/audiobook_m4b")
async def get_audiobook_m4b():
    if not os.path.exists(M4B_PATH):
        raise HTTPException(status_code=404, detail="M4B audiobook not found. Export it first.")
    return FileResponse(M4B_PATH, filename="audiobook.m4b", media_type="audio/mp4")

@app.post("/api/m4b_cover")
async def upload_m4b_cover(file: UploadFile = File(...)):
    """Upload a cover image for M4B export."""
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")
    cover_path = os.path.join(ROOT_DIR, "m4b_cover.jpg")
    content = await file.read()
    with open(cover_path, "wb") as f:
        f.write(content)
    return {"status": "uploaded", "path": cover_path}

@app.delete("/api/m4b_cover")
async def delete_m4b_cover():
    """Remove the uploaded cover image."""
    cover_path = os.path.join(ROOT_DIR, "m4b_cover.jpg")
    if os.path.exists(cover_path):
        os.remove(cover_path)
    return {"status": "removed"}

@app.post("/api/generate_batch")
async def generate_batch_endpoint(request: BatchGenerateRequest):
    """Generate multiple chunks in parallel using configured worker count."""
    _refuse_while_series_open()
    if process_state["audio"]["running"]:
        raise HTTPException(status_code=400, detail="Audio generation already running")

    # Load worker count from config
    workers = 2
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                workers = max(1, cfg.get("tts", {}).get("parallel_workers", 2))
        except (json.JSONDecodeError, ValueError):
            pass

    indices = request.indices
    total = len(indices)

    def progress_callback(completed, failed, total):
        """Update logs with progress."""
        process_state["audio"]["logs"].append(
            f"Progress: {completed + failed}/{total} ({completed} done, {failed} failed)"
        )

    def cancel_check():
        return process_state["audio"]["cancel"]

    def task():
        process_state["audio"]["logs"] = [
            f"Starting parallel generation of {total} chunks with {workers} workers..."
        ]
        try:
            results = project_manager.generate_chunks_parallel(
                indices, workers, progress_callback, cancel_check=cancel_check
            )
            completed = len(results["completed"])
            failed = len(results["failed"])
            cancelled = results.get("cancelled", 0)
            msg = f"Batch generation complete: {completed} succeeded, {failed} failed"
            if cancelled:
                msg += f", {cancelled} cancelled"
            process_state["audio"]["logs"].append(msg)
            if results["failed"]:
                for idx, err in results["failed"]:
                    process_state["audio"]["logs"].append(f"  Chunk {idx} failed: {err}")
        except Exception as e:
            logger.error(f"Batch generation error: {e}")
            process_state["audio"]["logs"].append(f"Batch generation error: {e}")

    _start_job("audio", task, "Audio generation already running")
    return {"status": "started", "workers": workers, "total_chunks": total}

@app.post("/api/generate_batch_fast")
async def generate_batch_fast_endpoint(request: BatchGenerateRequest):
    """Generate multiple chunks using batch TTS API with single seed. Faster but less flexible.
    Requires custom Qwen3-TTS with /generate_batch endpoint."""
    _refuse_while_series_open()
    if process_state["audio"]["running"]:
        raise HTTPException(status_code=400, detail="Audio generation already running")

    # Load batch_seed and batch_size from config
    batch_seed = -1
    batch_size = 4
    batch_group_by_type = False
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                tts_cfg = cfg.get("tts", {})
                seed_val = tts_cfg.get("batch_seed")
                if seed_val is not None and seed_val != "":
                    batch_seed = int(seed_val)
                batch_size = max(1, tts_cfg.get("parallel_workers", 4))
                batch_group_by_type = tts_cfg.get("batch_group_by_type", False)
        except (json.JSONDecodeError, ValueError):
            pass

    indices = request.indices
    total = len(indices)

    def progress_callback(completed, failed, total):
        process_state["audio"]["logs"].append(
            f"Progress: {completed + failed}/{total} ({completed} done, {failed} failed)"
        )

    def cancel_check():
        return process_state["audio"]["cancel"]

    def task():
        process_state["audio"]["logs"] = [
            f"Starting batch generation of {total} chunks (batch_size={batch_size}, seed={batch_seed})..."
        ]
        try:
            results = project_manager.generate_chunks_batch(
                indices, batch_seed, batch_size, progress_callback,
                batch_group_by_type=batch_group_by_type,
                cancel_check=cancel_check,
            )
            completed = len(results["completed"])
            failed = len(results["failed"])
            cancelled = results.get("cancelled", 0)
            msg = f"Batch generation complete: {completed} succeeded, {failed} failed"
            if cancelled:
                msg += f", {cancelled} cancelled"
            process_state["audio"]["logs"].append(msg)
            if results["failed"]:
                for idx, err in results["failed"]:
                    process_state["audio"]["logs"].append(f"  Chunk {idx} failed: {err}")
        except Exception as e:
            logger.error(f"Batch generation error: {e}")
            process_state["audio"]["logs"].append(f"Batch generation error: {e}")

    _start_job("audio", task, "Audio generation already running")
    return {"status": "started", "batch_seed": batch_seed, "batch_size": batch_size, "total_chunks": total}

@app.post("/api/cancel_audio")
async def cancel_audio():
    """Cancel ongoing audio generation and reset in-progress chunks."""
    if process_state["audio"]["running"]:
        process_state["audio"]["cancel"] = True
        process_state["audio"]["logs"].append("[CANCEL] Cancellation requested")
        return {"status": "cancelling"}
    
    reset_count = 0
    if not _single_lines_running and project_manager.load_chunks():
        reset_count = project_manager.reset_generating()
    return {"status": "not_running", "reset_chunks": reset_count}

## ── Saved Scripts ──────────────────────────────────────────────

SCRIPT_CHAPTERS_PATH = os.path.join(ROOT_DIR, audio_chapters.SIDECAR_NAME)


def _saved_chapters_path(name: str) -> str:
    """Chapters saved together with a script (see audio_chapters.py)."""
    return os.path.join(SCRIPTS_DIR, name + audio_chapters.COMPANION_SUFFIX)


def _save_script_chapters(name: str):
    """Store the chapters of the working script next to the saved script."""
    target = _saved_chapters_path(name)
    if project_manager.chapter_summary():
        audio_chapters.replace_file(SCRIPT_CHAPTERS_PATH, target)
    elif os.path.exists(target):
        os.remove(target)

def _sanitize_name(name: str) -> str:
    """Make a string safe for use as a filename."""
    name = re.sub(r'[^\w\- ]', '', name).strip()
    name = re.sub(r'\s+', '_', name)
    return name.lower()

@app.get("/api/scripts")
async def list_saved_scripts():
    """List all saved scripts in the scripts/ directory."""
    scripts = []
    for f in os.listdir(SCRIPTS_DIR):
        if f.endswith(".json") and not f.endswith((".voice_config.json", audio_chapters.COMPANION_SUFFIX)):
            name = f[:-5]  # strip .json
            filepath = os.path.join(SCRIPTS_DIR, f)
            companion = os.path.join(SCRIPTS_DIR, f"{name}.voice_config.json")
            scripts.append({
                "name": name,
                "created": os.path.getmtime(filepath),
                "has_voice_config": os.path.exists(companion)
            })
    scripts.sort(key=lambda x: x["created"], reverse=True)
    return scripts

class ScriptSaveRequest(BaseModel):
    name: str

@app.post("/api/scripts/save")
async def save_script(request: ScriptSaveRequest):
    """Save the current annotated_script.json (and voice_config.json) under a name."""
    _refuse_while_series_open()
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=404, detail="No annotated script to save. Generate a script first.")

    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid script name.")

    dest = os.path.join(SCRIPTS_DIR, f"{safe_name}.json")
    shutil.copy2(SCRIPT_PATH, dest)

    if os.path.exists(VOICE_CONFIG_PATH):
        shutil.copy2(VOICE_CONFIG_PATH, os.path.join(SCRIPTS_DIR, f"{safe_name}.voice_config.json"))
    _save_script_chapters(safe_name)

    logger.info(f"Script saved as '{safe_name}'")
    return {"status": "saved", "name": safe_name}

class ScriptLoadRequest(BaseModel):
    name: str

@app.post("/api/scripts/load")
async def load_script(request: ScriptLoadRequest):
    """Load a saved script, replacing the current annotated_script.json and chunks."""
    _refuse_while_series_open()
    if process_state["audio"]["running"]:
        raise HTTPException(status_code=409, detail="Cannot load a script while audio generation is running.")

    src = _child(SCRIPTS_DIR, f"{request.name}.json")
    if not os.path.exists(src):
        raise HTTPException(status_code=404, detail=f"Saved script '{request.name}' not found.")

    shutil.copy2(src, SCRIPT_PATH)

    companion = os.path.join(SCRIPTS_DIR, f"{request.name}.voice_config.json")
    if os.path.exists(companion):
        shutil.copy2(companion, VOICE_CONFIG_PATH)
    audio_chapters.replace_file(_saved_chapters_path(request.name), SCRIPT_CHAPTERS_PATH)

    # Delete chunks so they regenerate from the loaded script
    if os.path.exists(CHUNKS_PATH):
        os.remove(CHUNKS_PATH)

    # A book of a series always gets the voices of its series
    series_name = _apply_series_voices_to_working_book(request.name)

    logger.info(f"Script '{request.name}' loaded" + (f" with the voices of series '{series_name}'" if series_name else ""))
    return {"status": "loaded", "name": request.name, "series": series_name}

@app.delete("/api/scripts/{name}")
async def delete_script(name: str):
    """Delete a saved script."""
    filepath = _child(SCRIPTS_DIR, f"{name}.json")
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail=f"Saved script '{name}' not found.")

    os.remove(filepath)
    companion = os.path.join(SCRIPTS_DIR, f"{name}.voice_config.json")
    for path in (companion, _saved_chapters_path(name)):
        if os.path.exists(path):
            os.remove(path)

    logger.info(f"Script '{name}' deleted")
    return {"status": "deleted", "name": name}

## ── Book series (several scripts sharing one cast of voices) ────

series_store = SeriesStore(ROOT_DIR, SCRIPTS_DIR)


def _series_call(fn, *args):
    """Run a SeriesStore method, turning SeriesError into an HTTP error."""
    try:
        return fn(*args)
    except SeriesError as e:
        raise HTTPException(status_code=e.status, detail=str(e))


SERIES_OPEN_DETAIL = ("The voices of a book series are open for editing: "
                      "save or close them in the Book series tab first.")


def _refuse_while_series_open():
    """While a series cast is open the working files hold the whole series: refuse per-book work."""
    if series_store.active():
        raise HTTPException(status_code=409, detail=SERIES_OPEN_DETAIL)


def _refuse_while_busy():
    for task in ("audio", "script", "persona", "review", "voice_assign"):
        if process_state[task]["running"]:
            raise HTTPException(status_code=409, detail="Wait for the running job to finish (script, voices or audio).")


def _apply_series_voices_to_working_book(book: str):
    """If a saved script belongs to a series, give the working voices those of the series."""
    for s in series_store.list():
        if book in s["books"]:
            voices = series_store.get(s["id"])["voice_config"]
            current = {}
            if os.path.exists(VOICE_CONFIG_PATH):
                try:
                    with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
                        current = json.load(f)
                except (json.JSONDecodeError, ValueError):
                    current = {}
            current.update(voices)
            atomic_json_write(current, VOICE_CONFIG_PATH)
            return s["name"]
    return None


class SeriesCreateRequest(BaseModel):
    name: str


class SeriesBooksRequest(BaseModel):
    books: List[str]


class SeriesAddCurrentRequest(BaseModel):
    name: str  # name to save the current script under


class SeriesBookRequest(BaseModel):
    book: str


@app.get("/api/series")
async def series_list():
    return {"series": series_store.list(), "active": series_store.active()}


@app.post("/api/series")
async def series_create(request: SeriesCreateRequest):
    sid = _series_call(series_store.create, request.name)
    return {"status": "created", "id": sid}


@app.delete("/api/series/{sid}")
async def series_delete(sid: str):
    _series_call(series_store.delete, sid)
    return {"status": "deleted", "id": sid}


@app.post("/api/series/{sid}/books")
async def series_set_books(sid: str, request: SeriesBooksRequest):
    """Set the books of the series (saved scripts, in reading order)."""
    return _series_call(series_store.set_books, sid, request.books)


@app.post("/api/series/{sid}/add_current")
async def series_add_current(sid: str, request: SeriesAddCurrentRequest):
    """Save the current script (and its voices) under a name and add it to the series."""
    _refuse_while_series_open()
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=404, detail="No annotated script to save. Generate a script first.")
    book = _sanitize_name(request.name)
    if not book:
        raise HTTPException(status_code=400, detail="Invalid script name.")
    books = _series_call(series_store.get, sid)["books"]
    shutil.copy2(SCRIPT_PATH, os.path.join(SCRIPTS_DIR, f"{book}.json"))
    if os.path.exists(VOICE_CONFIG_PATH):
        shutil.copy2(VOICE_CONFIG_PATH, os.path.join(SCRIPTS_DIR, f"{book}.voice_config.json"))
    _save_script_chapters(book)
    if book not in books:
        books = books + [book]
    return _series_call(series_store.set_books, sid, books)


@app.get("/api/series/{sid}/cast")
async def series_cast(sid: str):
    """Every character of the series, with lines per book and the series voice."""
    return _series_call(series_store.cast, sid)


@app.post("/api/series/{sid}/open_cast")
async def series_open_cast(sid: str):
    """Load the cast of the whole series into the Voices tab (the open book is set aside)."""
    _refuse_while_busy()
    result = _series_call(series_store.open_cast, sid)
    logger.info(f"Series cast '{sid}' opened: {result['lines']} lines from {result['books']} books")
    return {"status": "opened", **result}


@app.post("/api/series/save_cast")
async def series_save_cast():
    """Store the voices of the open cast in the series and in each of its books."""
    _refuse_while_busy()
    result = _series_call(series_store.save_cast)
    logger.info(f"Series '{result['series']}': {result['voices']} voices saved into {len(result['books'])} books")
    return {"status": "saved", **result}


@app.post("/api/series/close_cast")
async def series_close_cast():
    """Put back the book that was open before the series cast."""
    _refuse_while_busy()
    result = _series_call(series_store.close_cast)
    logger.info(f"Series cast '{result['series']}' closed")
    return {"status": "closed", **result}


@app.post("/api/series/{sid}/load_book")
async def series_load_book(sid: str, request: SeriesBookRequest):
    """Make a book of the series the current script, with the voices of the series."""
    _refuse_while_busy()
    result = _series_call(series_store.load_book, sid, request.book)
    logger.info(f"Book '{request.book}' of series '{sid}' loaded")
    return {"status": "loaded", **result}

## ── Voice Designer ──────────────────────────────────────────────

DESIGNED_VOICES_MANIFEST = os.path.join(DESIGNED_VOICES_DIR, "manifest.json")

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

@app.post("/api/voice_design/preview")
def voice_design_preview(request: VoiceDesignPreviewRequest):
    """Generate a preview voice from a text description."""
    engine = project_manager.get_engine()
    if not engine:
        raise HTTPException(status_code=500, detail="Failed to initialize TTS engine")

    try:
        with _preview_lock:
            wav_path, sr = engine.generate_voice_design(
                description=request.description,
                sample_text=request.sample_text,
                language=request.language,
            )
        # Return relative URL for the static mount
        filename = os.path.basename(wav_path)
        return {"status": "ok", "audio_url": f"/designed_voices/previews/{filename}"}
    except Exception as e:
        logger.error(f"Voice design preview failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/voice_design/save")
async def voice_design_save(request: VoiceDesignSaveRequest):
    """Save a preview voice as a permanent designed voice."""
    previews_dir = os.path.join(DESIGNED_VOICES_DIR, "previews")
    preview_path = _child(previews_dir, request.preview_file)

    if not os.path.exists(preview_path):
        raise HTTPException(status_code=404, detail="Preview file not found")

    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid voice name")

    # Generate unique ID
    voice_id = f"{safe_name}_{int(time.time())}"
    dest_filename = f"{voice_id}.wav"
    dest_path = os.path.join(DESIGNED_VOICES_DIR, dest_filename)

    shutil.copy2(preview_path, dest_path)

    # Update manifest
    manifest = _load_manifest(DESIGNED_VOICES_MANIFEST)
    manifest.append({
        "id": voice_id,
        "name": request.name,
        "description": request.description,
        "sample_text": request.sample_text,
        "filename": dest_filename,
    })
    _save_manifest(DESIGNED_VOICES_MANIFEST, manifest)

    logger.info(f"Designed voice saved: '{request.name}' as {dest_filename}")
    return {"status": "saved", "voice_id": voice_id}

@app.get("/api/voice_design/list")
async def voice_design_list():
    """List all saved designed voices."""
    return _load_manifest(DESIGNED_VOICES_MANIFEST)

@app.delete("/api/voice_design/{voice_id}")
async def voice_design_delete(voice_id: str):
    """Delete a saved designed voice."""
    manifest = _load_manifest(DESIGNED_VOICES_MANIFEST)
    entry = next((v for v in manifest if v["id"] == voice_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="Voice not found")

    # Delete WAV file
    wav_path = os.path.join(DESIGNED_VOICES_DIR, entry["filename"])
    if os.path.exists(wav_path):
        os.remove(wav_path)

    # Remove from manifest
    manifest = [v for v in manifest if v["id"] != voice_id]
    _save_manifest(DESIGNED_VOICES_MANIFEST, manifest)

    logger.info(f"Designed voice deleted: {voice_id}")
    return {"status": "deleted", "voice_id": voice_id}

## ── Clone Voice Uploads ───────────────────────────────────────

CLONE_VOICES_MANIFEST = os.path.join(CLONE_VOICES_DIR, "manifest.json")
ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg"}

@app.get("/api/clone_voices/list")
async def clone_voices_list():
    """List all uploaded clone voices."""
    return _load_manifest(CLONE_VOICES_MANIFEST)

@app.post("/api/clone_voices/upload")
async def clone_voices_upload(file: UploadFile = File(...)):
    """Upload an audio file for voice cloning."""
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported format. Use: {', '.join(ALLOWED_AUDIO_EXTS)}")

    base_name = os.path.splitext(file.filename)[0]
    safe_name = _sanitize_name(base_name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid filename")

    voice_id = f"{safe_name}_{int(time.time())}"
    dest_filename = f"{voice_id}{ext}"
    dest_path = os.path.join(CLONE_VOICES_DIR, dest_filename)

    async with aiofiles.open(dest_path, "wb") as out_file:
        content = await file.read()
        await out_file.write(content)

    manifest = _load_manifest(CLONE_VOICES_MANIFEST)
    manifest.append({
        "id": voice_id,
        "name": base_name,
        "filename": dest_filename,
    })
    _save_manifest(CLONE_VOICES_MANIFEST, manifest)

    logger.info(f"Clone voice uploaded: '{base_name}' as {dest_filename}")
    return {"status": "uploaded", "voice_id": voice_id, "filename": dest_filename}

@app.delete("/api/clone_voices/{voice_id}")
async def clone_voices_delete(voice_id: str):
    """Delete an uploaded clone voice."""
    manifest = _load_manifest(CLONE_VOICES_MANIFEST)
    entry = next((v for v in manifest if v["id"] == voice_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="Clone voice not found")

    wav_path = os.path.join(CLONE_VOICES_DIR, entry["filename"])
    if os.path.exists(wav_path):
        os.remove(wav_path)

    manifest = [v for v in manifest if v["id"] != voice_id]
    _save_manifest(CLONE_VOICES_MANIFEST, manifest)

    logger.info(f"Clone voice deleted: {voice_id}")
    return {"status": "deleted", "voice_id": voice_id}

## ── Chatterbox (alternative engine for clone voices) ──────────

@app.get("/api/chatterbox/status")
async def chatterbox_status():
    """Is the Chatterbox environment installed, and is its worker running?"""
    import chatterbox_backend
    tts_cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                tts_cfg = json.load(f).get("tts", {})
        except (OSError, ValueError):
            pass
    engine = project_manager.engine
    worker = getattr(engine, "_chatterbox", None) if engine else None
    running = bool(worker and worker.proc and worker.proc.poll() is None)
    return {
        "installed": chatterbox_backend.is_installed(tts_cfg),
        "python": chatterbox_backend.python_path(tts_cfg),
        "selected": tts_cfg.get("clone_engine", "qwen") == "chatterbox",
        "running": running,
        "device": worker.info.get("device") if running else None,
        "languages": sorted(chatterbox_backend.LANGUAGE_CODES),
    }


## ── MiniMax (cloud voice cloning and voice design) ─────────────

MINIMAX_DIR = os.path.join(DESIGNED_VOICES_DIR, "minimax")


def _minimax_engine():
    """The TTS engine (lazy: loads no model) with the saved MiniMax settings."""
    engine = project_manager.get_engine()
    if engine is None:
        raise HTTPException(status_code=400, detail="Save the configuration in Setup first.")
    return engine


def _minimax_call(fn, *args, **kwargs):
    import minimax_api
    try:
        return fn(*args, **kwargs)
    except minimax_api.MiniMaxError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail=f"Could not reach MiniMax: {e}")


class MiniMaxDesignRequest(BaseModel):
    prompt: str
    preview_text: str
    voice_id: Optional[str] = None


@app.get("/api/minimax/options")
async def minimax_options():
    """Regions, clone models, upload purposes and audio formats supported by the MiniMax calls."""
    import minimax_api
    return {
        "regions": minimax_api.REGIONS,
        "clone_models": list(minimax_api.CLONE_MODELS),
        "upload_purposes": list(minimax_api.UPLOAD_PURPOSES),
        "audio_formats": list(minimax_api.AUDIO_FORMATS),
    }


@app.post("/api/minimax/voice_clone")
async def minimax_voice_clone(
    file: UploadFile = File(...),
    voice_id: str = Form(...),
    preview_text: str = Form(""),
    prompt_file: Optional[UploadFile] = File(None),
    prompt_text: str = Form(""),
    noise_reduction: bool = Form(False),
    volume_normalization: bool = Form(False),
):
    """Upload a recording (10 s - 5 min, mp3/m4a/wav) to MiniMax and clone it as voice_id.

    An optional short sample (< 8 s) with its transcript (prompt_file + prompt_text)
    improves similarity. With preview_text MiniMax also returns a demo (billed).
    """
    import minimax_api
    engine = _minimax_engine()
    _minimax_call(minimax_api.check_voice_id, voice_id)
    tmp_dir = tempfile.mkdtemp(prefix="minimax_")
    try:
        paths = {}
        for key, upload in (("file", file), ("prompt", prompt_file)):
            if upload is None or not upload.filename:
                continue
            ext = os.path.splitext(upload.filename)[1].lower()
            if ext.lstrip(".") not in minimax_api.AUDIO_FORMATS:
                raise HTTPException(status_code=400, detail=f"Unsupported audio format '{ext}': use mp3, m4a or wav.")
            paths[key] = os.path.join(tmp_dir, f"{key}{ext}")
            async with aiofiles.open(paths[key], "wb") as out:
                await out.write(await upload.read())
        file_id = await asyncio.to_thread(_minimax_call, engine.minimax_upload_audio, paths["file"], "voice_clone")
        prompt_id = None
        if "prompt" in paths:
            prompt_id = await asyncio.to_thread(_minimax_call, engine.minimax_upload_audio, paths["prompt"], "prompt_audio")
        result = await asyncio.to_thread(
            _minimax_call, engine.minimax_clone_voice, file_id, voice_id,
            preview_text=preview_text, prompt_file_id=prompt_id, prompt_text=prompt_text,
            noise_reduction=noise_reduction, volume_normalization=volume_normalization)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    logger.info(f"MiniMax voice cloned: {voice_id}")
    return {"status": "cloned", "file_id": file_id, **result}


@app.post("/api/minimax/voice_design")
async def minimax_voice_design(request: MiniMaxDesignRequest):
    """Create a MiniMax voice from a description; the preview is saved under designed_voices/minimax/."""
    engine = _minimax_engine()
    result = await asyncio.to_thread(_minimax_call, engine.minimax_voice_design,
                                     request.prompt, request.preview_text, request.voice_id)
    preview_url = ""
    if result["trial_audio"] and result["voice_id"]:
        os.makedirs(MINIMAX_DIR, exist_ok=True)
        name = re.sub(r"[^\w\-]", "_", result["voice_id"]) + ".mp3"
        with open(os.path.join(MINIMAX_DIR, name), "wb") as f:
            f.write(result["trial_audio"])
        preview_url = f"/designed_voices/minimax/{name}"
    logger.info(f"MiniMax voice designed: {result['voice_id']}")
    return {"status": "designed", "voice_id": result["voice_id"], "preview_url": preview_url}


## ── Voice actors (folder voice_actors/) ─────────────────────────

# Voice folder names start with a category word: Narrator, Woman1, Man2, Girl1, Boy1
# (or the same words in another supported language, see languages.py).
_REF_AUDIO_NAMES = ("ref.wav", "ref.mp3", "ref.flac", "ref.ogg")


def _actor_voice_category(name: str) -> str:
    return languages.voice_category(name)


def _actor_voice_dir(actor: str, voice: str) -> str:
    """Absolute folder of one actor's voice; refuses names that leave the voice actors folder."""
    path = os.path.realpath(os.path.join(VOICE_ACTORS_DIR, actor, voice))
    root = os.path.realpath(VOICE_ACTORS_DIR)
    if not actor or not voice or os.path.dirname(os.path.dirname(path)) != root:
        raise HTTPException(status_code=400, detail="Invalid voice actor or voice")
    if not os.path.isdir(path):
        raise HTTPException(status_code=404, detail="Voice not found")
    return path


@app.get("/api/voice_actors")
async def voice_actors_list():
    """List the voice actors and the voices each one has."""
    return _scan_voice_actors()


def _scan_voice_actors():
    actors = []
    if not os.path.isdir(VOICE_ACTORS_DIR):
        return actors
    for actor in sorted(os.listdir(VOICE_ACTORS_DIR), key=str.lower):
        actor_dir = os.path.join(VOICE_ACTORS_DIR, actor)
        if not os.path.isdir(actor_dir) or actor.startswith("."):
            continue
        voices = []
        for voice in sorted(os.listdir(actor_dir), key=str.lower):
            voice_dir = os.path.join(actor_dir, voice)
            if not os.path.isdir(voice_dir) or voice.startswith("."):
                continue
            audio = next((n for n in _REF_AUDIO_NAMES if os.path.isfile(os.path.join(voice_dir, n))), None)
            ref_text = ""
            txt_path = os.path.join(voice_dir, "ref.txt")
            if os.path.isfile(txt_path):
                with open(txt_path, "r", encoding="utf-8-sig") as f:
                    ref_text = f.read().strip()
            voices.append({
                "name": voice,
                "category": _actor_voice_category(voice),
                "ref_audio": f"{VOICE_ACTORS_NAME}/{actor}/{voice}/{audio}" if audio else None,
                "ref_text": ref_text,
            })
        actors.append({"name": actor, "voices": voices})
    return actors


@app.post("/api/voice_actors/ref_text")
async def voice_actors_save_ref_text(request: ActorRefTextRequest):
    """Save the transcript of a voice's reference audio as ref.txt next to it."""
    voice_dir = _actor_voice_dir(request.actor, request.voice)
    text = (request.text or "").strip()
    txt_path = os.path.join(voice_dir, "ref.txt")
    if text:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    elif os.path.exists(txt_path):
        os.remove(txt_path)

    # Characters using this voice pick up the new transcript right away.
    if os.path.exists(VOICE_CONFIG_PATH):
        with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
            try:
                voice_config = json.load(f)
            except (json.JSONDecodeError, ValueError):
                voice_config = {}
        changed = False
        for entry in voice_config.values():
            if entry.get("actor") == request.actor and entry.get("actor_voice") == request.voice:
                entry["ref_text"] = text
                changed = True
        if changed:
            atomic_json_write(voice_config, VOICE_CONFIG_PATH)
    return {"status": "saved", "ref_text": text}

## ── Automatic casting of a voice actor (LLM + script lines) ─────

def _run_voice_assign(actor: str, reanalyze: bool):
    import voice_assign
    from openai import OpenAI
    from utils import apply_llm_thinking

    state = process_state["voice_assign"]

    def log(msg):
        state["logs"].append(msg)
        logger.info(f"[voice_assign] {msg}")

    try:
        actor_entry = next((a for a in _scan_voice_actors() if a["name"] == actor), None)
        if not actor_entry:
            raise RuntimeError(f"Voice actor '{actor}' not found in {VOICE_ACTORS_NAME}/")
        usable = [v for v in actor_entry["voices"] if v.get("ref_audio")]
        if not usable:
            raise RuntimeError(f"'{actor}' has no voices with a ref.wav")
        if not os.path.exists(SCRIPT_PATH):
            raise RuntimeError("No script: generate it first")
        with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
            script = json.load(f)
        voice_config = {}
        if os.path.exists(VOICE_CONFIG_PATH):
            with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
                try:
                    voice_config = json.load(f)
                except (json.JSONDecodeError, ValueError):
                    voice_config = {}

        stats = voice_assign.script_stats(script)
        characters = [n for n in stats if n.upper() not in voice_assign.NARRATOR_LABELS]
        log(f"{len(characters)} characters in the script, voices of {actor}: "
            + ", ".join(v["name"] for v in usable))

        cache = {} if reanalyze else voice_assign.load_cache(ROOT_DIR)
        todo = [n for n in sorted(characters, key=lambda n: -stats[n]["lines"]) if n not in cache]
        ask_narrator = "__narrator__" not in cache
        if todo or ask_narrator:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                config = json.load(f)
            llm_cfg = config.get("llm", {})
            client = apply_llm_thinking(
                OpenAI(base_url=llm_cfg.get("base_url", "http://localhost:11434/v1"),
                       api_key=llm_cfg.get("api_key", "local"), timeout=300),
                bool(config.get("generation", {}).get("llm_thinking", False)))
            model_name = llm_cfg.get("model_name", "")
            language = languages.book_language(config)
            if ask_narrator:
                cache["__narrator__"] = {
                    "name": voice_assign.find_first_person_narrator(script, stats, client, model_name, log,
                                                                    language=language),
                    "source": "llm"}
            if todo:
                log(f"Asking the LLM about {len(todo)} characters (the others were analyzed already)")
                fresh = voice_assign.analyze_characters(
                    script, stats, todo, client, model_name, log, cancel=lambda: state["cancel"],
                    language=language)
                if state["cancel"]:
                    log("Cancelled")
                    return
                cache.update(fresh)
            voice_assign.save_cache(ROOT_DIR, {k: v for k, v in cache.items() if v.get("source") == "llm"})
        else:
            log("Every character was analyzed already: using the saved analysis")

        narrator_name = (cache.get("__narrator__") or {}).get("name")
        analysis = {k: dict(v) for k, v in cache.items() if k in stats}
        if narrator_name in analysis:
            analysis[narrator_name]["narrator_self"] = True
        user_aliases = {n: (voice_config.get(n) or {}).get("alias_of") for n in characters}
        proposal = voice_assign.build_proposal(
            script, analysis, actor, actor_entry["voices"],
            {k: v for k, v in user_aliases.items() if v}, voice_config)
        state["result"] = proposal
        log("Proposal ready: check it and press Apply")
    except Exception as e:
        logger.exception("voice_assign failed")
        state["error"] = str(e)
        log(f"Error: {e}")
    finally:
        state["running"] = False


@app.post("/api/voice_actors/auto_assign")
async def voice_actors_auto_assign(request: AutoAssignRequest):
    """Start the LLM analysis and build a voice proposal for every character."""
    state = process_state["voice_assign"]
    if state["running"]:
        raise HTTPException(status_code=400, detail="Voice assignment already running")
    state.update({"running": True, "logs": [], "cancel": False, "result": None, "error": None})
    threading.Thread(target=_run_voice_assign, args=(request.actor, request.reanalyze), daemon=True).start()
    return {"status": "started"}


@app.post("/api/voice_actors/cancel_assign")
async def voice_actors_cancel_assign():
    process_state["voice_assign"]["cancel"] = True
    return {"status": "cancelling"}


@app.post("/api/voice_actors/apply_assignment")
async def voice_actors_apply_assignment(request: ApplyAssignmentRequest):
    """Write the chosen actor voices into voice_config.json."""
    actor_entry = next((a for a in _scan_voice_actors() if a["name"] == request.actor), None)
    if not actor_entry:
        raise HTTPException(status_code=404, detail="Voice actor not found")
    voices = {v["name"]: v for v in actor_entry["voices"] if v.get("ref_audio")}
    voice_config = {}
    if os.path.exists(VOICE_CONFIG_PATH):
        with open(VOICE_CONFIG_PATH, "r", encoding="utf-8") as f:
            try:
                voice_config = json.load(f)
            except (json.JSONDecodeError, ValueError):
                voice_config = {}
    names = {a.name for a in request.assignments}
    applied = 0
    for a in request.assignments:
        v = voices.get(a.voice)
        if not v:
            raise HTTPException(status_code=400, detail=f"Voice '{a.voice}' not found for {request.actor}")
        alias = a.alias_of if a.alias_of and a.alias_of != a.name and a.alias_of in names else None
        voice_config[a.name] = VoiceConfigItem(
            type="clone", actor=request.actor, actor_voice=v["name"],
            ref_audio=v["ref_audio"], ref_text=v.get("ref_text") or "",
            seed="-1", alias_of=alias,
        ).model_dump()
        applied += 1
    atomic_json_write(voice_config, VOICE_CONFIG_PATH)
    logger.info(f"Voice assignment applied: {applied} characters -> {request.actor}")
    return {"status": "applied", "count": applied}

## ── LoRA Training ──────────────────────────────────────────────

LORA_MODELS_MANIFEST = os.path.join(LORA_MODELS_DIR, "manifest.json")

def _load_builtin_lora_manifest():
    """Load built-in LoRA manifest from HF (with local fallback). Returns ALL entries with download status."""
    entries = fetch_builtin_manifest(BUILTIN_LORA_DIR)
    result = []
    for entry in entries:
        entry = dict(entry)  # avoid mutating cached list
        local_id = entry["id"] if entry["id"].startswith("builtin_") else f"builtin_{entry['id']}"
        downloaded = is_adapter_downloaded(local_id, BUILTIN_LORA_DIR)
        entry["id"] = local_id
        entry["builtin"] = True
        entry["downloaded"] = downloaded
        entry["adapter_path"] = f"builtin_lora/{local_id}" if downloaded else None
        result.append(entry)
    return result

@app.post("/api/lora/upload_dataset")
async def lora_upload_dataset(file: UploadFile = File(...)):
    """Upload a ZIP containing WAV files and metadata.jsonl."""
    if not file.filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="File must be a .zip archive")

    # Derive dataset name from ZIP filename
    dataset_name = re.sub(r'[^\w\- ]', '', os.path.splitext(file.filename)[0]).strip()
    dataset_name = re.sub(r'\s+', '_', dataset_name).lower()
    if not dataset_name:
        raise HTTPException(status_code=400, detail="Invalid dataset name from filename")

    dataset_dir = os.path.join(LORA_DATASETS_DIR, dataset_name)
    if os.path.exists(dataset_dir):
        raise HTTPException(status_code=400, detail=f"Dataset '{dataset_name}' already exists")

    # Save ZIP temporarily, then extract
    tmp_path = os.path.join(LORA_DATASETS_DIR, f"_tmp_{dataset_name}.zip")
    try:
        async with aiofiles.open(tmp_path, "wb") as out_file:
            content = await file.read()
            await out_file.write(content)

        os.makedirs(dataset_dir, exist_ok=True)
        try:
            with zipfile.ZipFile(tmp_path, "r") as zf:
                safe_extract_zip(zf, dataset_dir)
        except (ValueError, zipfile.BadZipFile) as e:
            shutil.rmtree(dataset_dir, ignore_errors=True)
            raise HTTPException(status_code=400, detail=f"Invalid dataset ZIP: {e}")

        # Check for metadata.jsonl (may be inside a subdirectory)
        metadata_path = os.path.join(dataset_dir, "metadata.jsonl")
        if not os.path.exists(metadata_path):
            # Check one level deep
            for entry in os.listdir(dataset_dir):
                candidate = os.path.join(dataset_dir, entry, "metadata.jsonl")
                if os.path.isdir(os.path.join(dataset_dir, entry)) and os.path.exists(candidate):
                    # Move contents up
                    nested = os.path.join(dataset_dir, entry)
                    for item in os.listdir(nested):
                        shutil.move(os.path.join(nested, item), os.path.join(dataset_dir, item))
                    os.rmdir(nested)
                    metadata_path = os.path.join(dataset_dir, "metadata.jsonl")
                    break

        if not os.path.exists(metadata_path):
            shutil.rmtree(dataset_dir)
            raise HTTPException(status_code=400, detail="ZIP must contain metadata.jsonl")

        # Count samples
        sample_count = 0
        with open(metadata_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    sample_count += 1

        logger.info(f"LoRA dataset uploaded: '{dataset_name}' ({sample_count} samples)")
        return {"status": "uploaded", "dataset_id": dataset_name, "sample_count": sample_count}

    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

@app.post("/api/lora/generate_dataset")
async def lora_generate_dataset(request: LoraGenerateDatasetRequest):
    """Generate a LoRA training dataset using Voice Designer.

    Generates multiple audio samples with the same voice description,
    saving them as a ready-to-train dataset.
    """
    if process_state["dataset_gen"]["running"]:
        raise HTTPException(status_code=400, detail="Dataset generation already running")

    # Build unified sample list from either format
    sample_list = []
    if request.samples:
        for s in request.samples:
            if s.text.strip():
                sample_list.append({"emotion": s.emotion.strip(), "text": s.text.strip()})
    elif request.texts:
        for t in request.texts:
            if t.strip():
                sample_list.append({"emotion": "", "text": t.strip()})

    if not sample_list:
        raise HTTPException(status_code=400, detail="Provide at least one sample text")

    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    dataset_dir = os.path.join(LORA_DATASETS_DIR, safe_name)
    if os.path.exists(dataset_dir):
        raise HTTPException(status_code=400, detail=f"Dataset '{safe_name}' already exists")

    total = len(sample_list)
    root_description = request.description.strip()

    def task():
        process_state["dataset_gen"]["logs"] = [
            f"Generating {total} samples with VoiceDesign..."
        ]
        try:
            engine = project_manager.get_engine()
            if not engine:
                process_state["dataset_gen"]["logs"].append("Error: TTS engine not initialized")
                return

            os.makedirs(dataset_dir, exist_ok=True)
            metadata_lines = []
            completed = 0

            for i, sample in enumerate(sample_list):
                text = sample["text"]
                emotion = sample["emotion"]
                # Build full description: root + emotion if provided
                description = f"{root_description}, {emotion}" if emotion else root_description

                process_state["dataset_gen"]["logs"].append(
                    f"[{i+1}/{total}] {('[' + emotion + '] ' if emotion else '')}\"{ text[:60]}{'...' if len(text) > 60 else ''}\""
                )
                try:
                    wav_path, sr = engine.generate_voice_design(
                        description=description,
                        sample_text=text,
                        language=request.language,
                    )
                    # Copy to dataset dir with sequential name
                    dest_filename = f"sample_{i:03d}.wav"
                    dest_path = os.path.join(dataset_dir, dest_filename)
                    shutil.copy2(wav_path, dest_path)

                    # Save first successful sample as ref.wav for consistent speaker embedding
                    if completed == 0:
                        shutil.copy2(wav_path, os.path.join(dataset_dir, "ref.wav"))

                    metadata_lines.append(json.dumps({
                        "audio_filepath": dest_filename,
                        "text": text,
                        "ref_audio": "ref.wav",
                    }, ensure_ascii=False))
                    completed += 1
                    process_state["dataset_gen"]["logs"].append(
                        f"  Saved {dest_filename}"
                    )
                except Exception as e:
                    process_state["dataset_gen"]["logs"].append(
                        f"  Failed: {e}"
                    )

            # Write metadata.jsonl
            metadata_path = os.path.join(dataset_dir, "metadata.jsonl")
            with open(metadata_path, "w", encoding="utf-8") as f:
                f.write("\n".join(metadata_lines) + "\n")

            process_state["dataset_gen"]["logs"].append(
                f"Dataset '{safe_name}' complete: {completed}/{total} samples generated."
            )
            logger.info(f"LoRA dataset generated: '{safe_name}' ({completed} samples)")

        except Exception as e:
            process_state["dataset_gen"]["logs"].append(f"Error: {e}")
            logger.error(f"Dataset generation error: {e}")
            # Clean up partial dataset on failure
            if os.path.exists(dataset_dir):
                shutil.rmtree(dataset_dir)

    _start_job("dataset_gen", task, "Dataset generation already running")
    return {"status": "started", "dataset_id": safe_name, "total": total}

@app.get("/api/lora/datasets")
async def lora_list_datasets():
    """List uploaded LoRA training datasets."""
    datasets = []
    if not os.path.exists(LORA_DATASETS_DIR):
        return datasets

    for name in sorted(os.listdir(LORA_DATASETS_DIR)):
        dataset_dir = os.path.join(LORA_DATASETS_DIR, name)
        if not os.path.isdir(dataset_dir):
            continue
        metadata_path = os.path.join(dataset_dir, "metadata.jsonl")
        sample_count = 0
        if os.path.exists(metadata_path):
            with open(metadata_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        sample_count += 1
        datasets.append({"dataset_id": name, "sample_count": sample_count})
    return datasets

@app.delete("/api/lora/datasets/{dataset_id}")
async def lora_delete_dataset(dataset_id: str):
    """Delete an uploaded dataset."""
    dataset_dir = _child(LORA_DATASETS_DIR, dataset_id)
    if not os.path.isdir(dataset_dir):
        raise HTTPException(status_code=404, detail="Dataset not found")

    shutil.rmtree(dataset_dir)
    logger.info(f"LoRA dataset deleted: {dataset_id}")
    return {"status": "deleted", "dataset_id": dataset_id}

@app.post("/api/lora/train")
def lora_start_training(request: LoraTrainingRequest):
    """Start LoRA training as a subprocess."""
    if process_state["lora_training"]["running"]:
        raise HTTPException(status_code=400, detail="LoRA training already running")

    # Validate dataset exists
    dataset_dir = _child(LORA_DATASETS_DIR, request.dataset_id)
    if not os.path.isdir(dataset_dir):
        raise HTTPException(status_code=400, detail=f"Dataset '{request.dataset_id}' not found")

    # Build output directory
    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid adapter name")

    adapter_id = f"{safe_name}_{int(time.time())}"
    output_dir = os.path.join(LORA_MODELS_DIR, adapter_id)

    # Unload TTS engine to free GPU
    _unload_engine("LoRA training")

    # Build subprocess command
    command = [
        sys.executable, "-u", "train_lora.py",
        "--data_dir", dataset_dir,
        "--output_dir", output_dir,
        "--epochs", str(request.epochs),
        "--lr", str(request.lr),
        "--batch_size", str(request.batch_size),
        "--lora_r", str(request.lora_r),
        "--lora_alpha", str(request.lora_alpha),
        "--gradient_accumulation_steps", str(request.gradient_accumulation_steps),
        "--language", request.language,
    ]

    def on_training_complete():
        """After training subprocess finishes, update manifest if adapter was saved."""
        run_process(command, "lora_training")

        # Check if training produced an adapter
        if os.path.isdir(output_dir) and os.path.exists(os.path.join(output_dir, "training_meta.json")):
            try:
                with open(os.path.join(output_dir, "training_meta.json"), "r") as f:
                    meta = json.load(f)

                manifest = _load_manifest(LORA_MODELS_MANIFEST)
                manifest.append({
                    "id": adapter_id,
                    "name": request.name,
                    "dataset_id": request.dataset_id,
                    "epochs": meta.get("epochs", request.epochs),
                    "final_loss": meta.get("final_loss"),
                    "sample_count": meta.get("num_samples"),
                    "lora_r": meta.get("lora_r"),
                    "lr": meta.get("lr"),
                    "created": time.time(),
                })
                _save_manifest(LORA_MODELS_MANIFEST, manifest)
                logger.info(f"LoRA adapter registered: {adapter_id}")
            except Exception as e:
                logger.error(f"Failed to update LoRA manifest: {e}")

    _start_job("lora_training", on_training_complete, "LoRA training already running")
    return {"status": "started", "adapter_id": adapter_id}

@app.get("/api/lora/models")
async def lora_list_models():
    """List all LoRA adapters (built-in + user-trained)."""
    models = _load_builtin_lora_manifest() + _load_manifest(LORA_MODELS_MANIFEST)
    for m in models:
        is_builtin = m.get("builtin", False)
        is_downloaded = m.get("downloaded", True)  # user-trained are always downloaded

        if not is_downloaded:
            m["preview_audio_url"] = None
            continue

        if is_builtin:
            adapter_dir = os.path.join(BUILTIN_LORA_DIR, m["id"])
            url_prefix = f"/builtin_lora/{m['id']}"
        else:
            adapter_dir = os.path.join(LORA_MODELS_DIR, m["id"])
            url_prefix = f"/lora_models/{m['id']}"
        preview_path = os.path.join(adapter_dir, "preview_sample.wav")
        m["preview_audio_url"] = f"{url_prefix}/preview_sample.wav" if os.path.exists(preview_path) else None
    return models

@app.delete("/api/lora/models/{adapter_id}")
async def lora_delete_model(adapter_id: str):
    """Delete a trained LoRA adapter. Built-in adapters cannot be deleted."""
    builtin = _load_builtin_lora_manifest()
    if any(m["id"] == adapter_id for m in builtin):
        raise HTTPException(status_code=403, detail="Built-in adapters cannot be deleted")
    manifest = _load_manifest(LORA_MODELS_MANIFEST)
    entry = next((m for m in manifest if m["id"] == adapter_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="Adapter not found")

    # Delete adapter directory
    adapter_dir = os.path.join(LORA_MODELS_DIR, adapter_id)
    if os.path.isdir(adapter_dir):
        shutil.rmtree(adapter_dir)

    # Remove from manifest
    manifest = [m for m in manifest if m["id"] != adapter_id]
    _save_manifest(LORA_MODELS_MANIFEST, manifest)

    logger.info(f"LoRA adapter deleted: {adapter_id}")
    return {"status": "deleted", "adapter_id": adapter_id}

def _ensure_builtin_adapter(adapter_id: str) -> bool:
    """Download a built-in adapter unless it is complete; returns whether it was downloaded now."""
    with _download_lock:
        if is_adapter_downloaded(adapter_id, BUILTIN_LORA_DIR):
            return False
        download_builtin_adapter(adapter_id, BUILTIN_LORA_DIR)
        return True


@app.post("/api/lora/download/{adapter_id}")
def lora_download_builtin(adapter_id: str):
    """Download a built-in LoRA adapter from HuggingFace."""
    manifest = fetch_builtin_manifest(BUILTIN_LORA_DIR)
    hf_name = adapter_id.replace("builtin_", "", 1)
    entry = next((e for e in manifest if e["id"] == hf_name or e["id"] == adapter_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail=f"Unknown built-in adapter: {adapter_id}")

    try:
        if not _ensure_builtin_adapter(adapter_id):
            return {"status": "already_downloaded", "adapter_id": adapter_id}
        logger.info(f"Built-in adapter downloaded: {adapter_id}")
        return {"status": "downloaded", "adapter_id": adapter_id}
    except Exception as e:
        logger.error(f"Download failed for {adapter_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/lora/test")
def lora_test_model(request: LoraTestRequest):
    """Generate test audio using a LoRA adapter (built-in or user-trained)."""
    # Check both manifests
    builtin = _load_builtin_lora_manifest()
    user_trained = _load_manifest(LORA_MODELS_MANIFEST)
    all_adapters = builtin + user_trained
    entry = next((m for m in all_adapters if m["id"] == request.adapter_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="Adapter not found")

    is_builtin = entry.get("builtin", False)
    if is_builtin:
        adapter_dir = os.path.join(BUILTIN_LORA_DIR, request.adapter_id)
        audio_url_prefix = f"/builtin_lora/{request.adapter_id}"
    else:
        adapter_dir = os.path.join(LORA_MODELS_DIR, request.adapter_id)
        audio_url_prefix = f"/lora_models/{request.adapter_id}"

    if is_builtin:
        try:
            _ensure_builtin_adapter(request.adapter_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Auto-download failed: {e}")
    elif not os.path.isdir(adapter_dir):
        raise HTTPException(status_code=404, detail="Adapter files not found")

    engine = project_manager.get_engine()
    if not engine:
        raise HTTPException(status_code=500, detail="Failed to initialize TTS engine")

    try:
        output_filename = f"test_{request.adapter_id}_{int(time.time())}.wav"
        output_path = os.path.join(adapter_dir, output_filename)

        voice_data = {
            "type": "lora",
            "adapter_id": request.adapter_id,
            "adapter_path": adapter_dir,
        }
        voice_config = {"_lora_test_": voice_data}
        with _preview_lock:
            engine.generate_voice(
                text=request.text,
                instruct_text=request.instruct or "",
                speaker="_lora_test_",
                voice_config=voice_config,
                output_path=output_path,
            )

        return {
            "status": "ok",
            "audio_url": f"{audio_url_prefix}/{output_filename}",
        }
    except Exception as e:
        logger.error(f"LoRA test generation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

LORA_PREVIEW_TEXT = "The ancient library stood at the crossroads of two forgotten paths, its weathered stone walls covered in ivy that had been growing for centuries."

@app.post("/api/lora/preview/{adapter_id}")
def lora_preview(adapter_id: str):
    """Generate or return cached preview audio for a LoRA adapter."""
    builtin = _load_builtin_lora_manifest()
    user_trained = _load_manifest(LORA_MODELS_MANIFEST)
    all_adapters = builtin + user_trained
    entry = next((m for m in all_adapters if m["id"] == adapter_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail="Adapter not found")

    is_builtin = entry.get("builtin", False)
    if is_builtin:
        adapter_dir = os.path.join(BUILTIN_LORA_DIR, adapter_id)
        url_prefix = f"/builtin_lora/{adapter_id}"
    else:
        adapter_dir = os.path.join(LORA_MODELS_DIR, adapter_id)
        url_prefix = f"/lora_models/{adapter_id}"

    if is_builtin:
        try:
            _ensure_builtin_adapter(adapter_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Auto-download failed: {e}")
    elif not os.path.isdir(adapter_dir):
        raise HTTPException(status_code=404, detail="Adapter files not found")

    preview_path = os.path.join(adapter_dir, "preview_sample.wav")

    # Return cached if exists
    if os.path.exists(preview_path):
        return {"status": "cached", "audio_url": f"{url_prefix}/preview_sample.wav"}

    # Generate preview
    engine = project_manager.get_engine()
    if not engine:
        raise HTTPException(status_code=500, detail="Failed to initialize TTS engine")

    try:
        voice_data = {
            "type": "lora",
            "adapter_id": adapter_id,
            "adapter_path": adapter_dir,
        }
        voice_config = {"_lora_preview_": voice_data}
        with _preview_lock:
            if not os.path.exists(preview_path):  # made by a second click meanwhile
                engine.generate_voice(
                    text=LORA_PREVIEW_TEXT,
                    instruct_text="",
                    speaker="_lora_preview_",
                    voice_config=voice_config,
                    output_path=preview_path,
                )
        return {"status": "generated", "audio_url": f"{url_prefix}/preview_sample.wav"}
    except Exception as e:
        logger.error(f"LoRA preview generation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

## ── Dataset Builder ──────────────────────────────────────────

def _load_builder_state(name):
    """Load project state from dataset builder working directory."""
    state_path = os.path.join(_child(DATASET_BUILDER_DIR, name), "state.json")
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            # Ensure new fields exist for backward compat
            state.setdefault("description", "")
            state.setdefault("global_seed", "")
            state.setdefault("samples", [])
            return state
        except Exception:
            pass
    return {"description": "", "global_seed": "", "samples": []}

def _save_builder_state(name, state):
    """Save per-sample state to dataset builder working directory."""
    work_dir = _child(DATASET_BUILDER_DIR, name)
    os.makedirs(work_dir, exist_ok=True)
    atomic_json_write(state, os.path.join(work_dir, "state.json"))

@app.get("/api/dataset_builder/list")
async def dataset_builder_list():
    """List existing dataset builder projects."""
    projects = []
    if os.path.isdir(DATASET_BUILDER_DIR):
        for name in sorted(os.listdir(DATASET_BUILDER_DIR)):
            state_path = os.path.join(DATASET_BUILDER_DIR, name, "state.json")
            if os.path.isfile(state_path):
                state = _load_builder_state(name)
                samples = state.get("samples", [])
                projects.append({
                    "name": name,
                    "description": state.get("description", ""),
                    "sample_count": len(samples),
                    "done_count": sum(1 for s in samples if s.get("status") == "done"),
                })
    return projects

@app.post("/api/dataset_builder/create")
async def dataset_builder_create(request: DatasetBuilderCreateRequest):
    """Create a new dataset builder project."""
    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid dataset name")
    work_dir = os.path.join(DATASET_BUILDER_DIR, safe_name)
    if os.path.exists(work_dir):
        raise HTTPException(status_code=400, detail=f"Project '{safe_name}' already exists")
    _save_builder_state(safe_name, {"description": "", "global_seed": "", "samples": []})
    return {"name": safe_name}

@app.post("/api/dataset_builder/update_meta")
def dataset_builder_update_meta(request: DatasetBuilderUpdateMetaRequest):
    """Update project description and global seed without touching samples."""
    safe_name = _sanitize_name(request.name)
    work_dir = os.path.join(DATASET_BUILDER_DIR, safe_name)
    if not os.path.exists(work_dir):
        raise HTTPException(status_code=404, detail="Project not found")
    with _builder_lock:
        state = _load_builder_state(safe_name)
        state["description"] = request.description
        state["global_seed"] = request.global_seed
        _save_builder_state(safe_name, state)
    return {"status": "ok"}

@app.post("/api/dataset_builder/update_rows")
def dataset_builder_update_rows(request: DatasetBuilderUpdateRowsRequest):
    """Update row definitions, preserving existing generation status/audio."""
    safe_name = _sanitize_name(request.name)
    work_dir = os.path.join(DATASET_BUILDER_DIR, safe_name)
    if not os.path.exists(work_dir):
        raise HTTPException(status_code=404, detail="Project not found")
    with _builder_lock:
        state = _load_builder_state(safe_name)
        existing = state.get("samples", [])
        # Merge: keep status/audio_url from existing samples where text unchanged
        new_samples = []
        for i, row in enumerate(request.rows):
            sample = {
                "emotion": row.get("emotion", ""),
                "text": row.get("text", "").strip(),
                "seed": row.get("seed", ""),
                "status": "pending",
                "audio_url": None,
            }
            if i < len(existing):
                old = existing[i]
                # Preserve generation state if text unchanged (trimmed comparison)
                if old.get("text", "").strip() == sample["text"]:
                    sample["status"] = old.get("status", "pending")
                    sample["audio_url"] = old.get("audio_url")
            new_samples.append(sample)
        state["samples"] = new_samples
        _save_builder_state(safe_name, state)
    return {"status": "ok", "sample_count": len(new_samples)}

@app.post("/api/dataset_builder/generate_sample")
def dataset_builder_generate_sample(request: DatasetSampleGenRequest):
    """Generate a single dataset sample using VoiceDesign."""
    work_dir = _child(DATASET_BUILDER_DIR, request.dataset_name)
    engine = project_manager.get_engine()
    if not engine:
        raise HTTPException(status_code=500, detail="Failed to initialize TTS engine")

    os.makedirs(work_dir, exist_ok=True)

    def row_text(samples):
        return samples[request.sample_index].get("text") if request.sample_index < len(samples) else None

    def save_sample(sample):
        state = _load_builder_state(request.dataset_name)
        samples = state.get("samples", [])
        # Ensure list is large enough
        while len(samples) <= request.sample_index:
            samples.append({"status": "pending"})
        samples[request.sample_index] = {**samples[request.sample_index], **sample}
        state["samples"] = samples
        _save_builder_state(request.dataset_name, state)

    text_before = row_text(_load_builder_state(request.dataset_name)["samples"])
    wav_path = error = None
    try:
        with _preview_lock:
            wav_path, sr = engine.generate_voice_design(
                description=request.description,
                sample_text=request.text,
                seed=request.seed,
            )
    except Exception as e:
        logger.error(f"Dataset builder sample generation failed: {e}")
        error = str(e)

    with _builder_lock:
        # The page can edit the rows or delete the project during the generation
        if not os.path.isdir(work_dir):
            raise HTTPException(status_code=404, detail="Project not found")
        text_now = row_text(_load_builder_state(request.dataset_name)["samples"])
        if text_now not in (text_before, request.text.strip()):
            raise HTTPException(status_code=409, detail=LINE_CHANGED)
        if error is not None:
            save_sample({"status": "error", "error": error})
            raise HTTPException(status_code=500, detail=error)

        dest_filename = f"sample_{request.sample_index:03d}.wav"
        shutil.copy2(wav_path, os.path.join(work_dir, dest_filename))
        # Cache-bust URL so browser loads fresh audio on regen
        audio_url = f"/dataset_builder/{request.dataset_name}/{dest_filename}?t={int(time.time())}"
        save_sample({
            "status": "done",
            "audio_url": audio_url,
            "text": request.text.strip(),
            "description": request.description,
        })

    return {
        "status": "done",
        "sample_index": request.sample_index,
        "audio_url": audio_url,
    }

@app.post("/api/dataset_builder/generate_batch")
async def dataset_builder_generate_batch(request: DatasetBatchGenRequest):
    """Batch generate dataset samples as a background task."""
    if process_state["dataset_builder"]["running"]:
        raise HTTPException(status_code=400, detail="Dataset generation already running")

    if not request.samples or len(request.samples) == 0:
        raise HTTPException(status_code=400, detail="No samples provided")

    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    work_dir = os.path.join(DATASET_BUILDER_DIR, safe_name)
    os.makedirs(work_dir, exist_ok=True)
    root_desc = request.description.strip()

    # Determine which indices to generate
    if request.indices is not None:
        to_generate = request.indices
    else:
        to_generate = list(range(len(request.samples)))

    total = len(to_generate)

    # Snapshot request data for the thread (request object may not survive)
    samples_snapshot = [(s.emotion.strip(), s.text.strip()) for s in request.samples]
    global_seed = request.global_seed
    per_seeds = request.seeds

    def task():
        engine = project_manager.get_engine()
        if not engine:
            process_state["dataset_builder"]["logs"].append("[ERROR] Failed to initialize TTS engine")
            return

        state = _load_builder_state(safe_name)
        samples_state = state.get("samples", [])
        # Ensure list is large enough for all samples
        while len(samples_state) < len(samples_snapshot):
            samples_state.append({"status": "pending"})

        completed = 0
        for i, idx in enumerate(to_generate):
            if process_state["dataset_builder"]["cancel"]:
                process_state["dataset_builder"]["logs"].append(f"[CANCEL] Stopped at {completed}/{total}")
                break

            emotion, text = samples_snapshot[idx]
            description = f"{root_desc}, {emotion}" if emotion else root_desc

            # Mark as generating (preserve existing fields like emotion, seed)
            existing_s = samples_state[idx] if idx < len(samples_state) else {}
            samples_state[idx] = {**existing_s, "status": "generating", "text": text, "emotion": emotion, "description": description}
            state["samples"] = samples_state
            _save_builder_state(safe_name, state)

            process_state["dataset_builder"]["logs"].append(
                f"[{i+1}/{total}] {('[' + emotion + '] ' if emotion else '')}\"{text[:60]}{'...' if len(text) > 60 else ''}\""
            )

            try:
                # Resolve seed: per-line > global > random
                seed = -1
                if per_seeds and idx < len(per_seeds) and per_seeds[idx] >= 0:
                    seed = per_seeds[idx]
                elif global_seed >= 0:
                    seed = global_seed

                wav_path, sr = engine.generate_voice_design(
                    description=description,
                    sample_text=text,
                    seed=seed,
                )
                dest_filename = f"sample_{idx:03d}.wav"
                dest_path = os.path.join(work_dir, dest_filename)
                shutil.copy2(wav_path, dest_path)

                samples_state[idx] = {
                    **samples_state[idx],
                    "status": "done",
                    "audio_url": f"/dataset_builder/{safe_name}/{dest_filename}?t={int(time.time())}",
                    "text": text,
                    "emotion": emotion,
                    "description": description,
                }
                completed += 1
            except Exception as e:
                logger.error(f"Dataset builder sample {idx} failed: {e}")
                process_state["dataset_builder"]["logs"].append(f"  Error: {e}")
                samples_state[idx] = {**samples_state[idx], "status": "error", "error": str(e), "text": text, "emotion": emotion}

            state["samples"] = samples_state
            _save_builder_state(safe_name, state)

        process_state["dataset_builder"]["logs"].append(
            f"[DONE] Generated {completed}/{total} samples"
        )

    _start_job("dataset_builder", task, "Dataset generation already running")
    return {"status": "started", "dataset_name": safe_name, "total": total}

@app.post("/api/dataset_builder/cancel")
async def dataset_builder_cancel():
    """Cancel ongoing batch dataset generation."""
    if process_state["dataset_builder"]["running"]:
        process_state["dataset_builder"]["cancel"] = True
        return {"status": "cancelling"}
    return {"status": "not_running"}

@app.get("/api/dataset_builder/status/{name}")
async def dataset_builder_status(name: str):
    """Get per-sample generation status for a dataset builder project."""
    state = _load_builder_state(name)
    return {
        "description": state.get("description", ""),
        "global_seed": state.get("global_seed", ""),
        "samples": state.get("samples", []),
        "running": process_state["dataset_builder"]["running"],
        "logs": process_state["dataset_builder"]["logs"],
    }

@app.post("/api/dataset_builder/save")
async def dataset_builder_save(request: DatasetSaveRequest):
    """Finalize dataset builder project as a training dataset."""
    safe_name = _sanitize_name(request.name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    work_dir = os.path.join(DATASET_BUILDER_DIR, safe_name)
    if not os.path.exists(work_dir):
        raise HTTPException(status_code=404, detail="Dataset builder project not found")

    state = _load_builder_state(safe_name)
    samples = state.get("samples", [])

    # Collect completed samples
    done_samples = [(i, s) for i, s in enumerate(samples) if s.get("status") == "done"]
    if not done_samples:
        raise HTTPException(status_code=400, detail="No completed samples to save")

    # Check ref_index is valid
    ref_idx = request.ref_index
    ref_sample = next((s for i, s in done_samples if i == ref_idx), None)
    if ref_sample is None:
        # Fall back to first completed sample
        ref_idx = done_samples[0][0]
        ref_sample = done_samples[0][1]

    # Create training dataset directory
    dataset_dir = os.path.join(LORA_DATASETS_DIR, safe_name)
    if os.path.exists(dataset_dir):
        raise HTTPException(status_code=400, detail=f"Dataset '{safe_name}' already exists in training datasets")

    os.makedirs(dataset_dir, exist_ok=True)

    try:
        metadata_lines = []
        for i, sample in done_samples:
            src_filename = f"sample_{i:03d}.wav"
            src_path = os.path.join(work_dir, src_filename)
            if not os.path.exists(src_path):
                continue

            dest_filename = f"sample_{i:03d}.wav"
            shutil.copy2(src_path, os.path.join(dataset_dir, dest_filename))

            metadata_lines.append(json.dumps({
                "audio_filepath": dest_filename,
                "text": sample.get("text", ""),
                "ref_audio": "ref.wav",
            }, ensure_ascii=False))

        # Copy ref sample and save its text for correct clone prompt alignment
        ref_src = os.path.join(work_dir, f"sample_{ref_idx:03d}.wav")
        if os.path.exists(ref_src):
            shutil.copy2(ref_src, os.path.join(dataset_dir, "ref.wav"))
        ref_text = ref_sample.get("text", "")
        with open(os.path.join(dataset_dir, "ref_text.txt"), "w", encoding="utf-8") as f:
            f.write(ref_text)

        # Write metadata
        with open(os.path.join(dataset_dir, "metadata.jsonl"), "w", encoding="utf-8") as f:
            f.write("\n".join(metadata_lines) + "\n")

        sample_count = len(metadata_lines)
        logger.info(f"Dataset saved: '{safe_name}' ({sample_count} samples, ref=sample_{ref_idx:03d})")

        return {
            "status": "saved",
            "dataset_id": safe_name,
            "sample_count": sample_count,
        }
    except Exception as e:
        # Clean up on failure
        if os.path.exists(dataset_dir):
            shutil.rmtree(dataset_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/dataset_builder/{name}")
def dataset_builder_delete(name: str):
    """Discard a dataset builder working project."""
    work_dir = _child(DATASET_BUILDER_DIR, name)
    if not os.path.exists(work_dir):
        raise HTTPException(status_code=404, detail="Dataset builder project not found")
    with _builder_lock:
        shutil.rmtree(work_dir, ignore_errors=True)
    logger.info(f"Dataset builder project discarded: {name}")
    return {"status": "deleted", "name": name}

# ── Preparer ─────────────────────────────────────────────────────────────────

@app.get("/api/features")
async def feature_availability():
    """Report which optional features are usable in this install.

    The Preparer UI depends on app/alexandria_preparer.py being present;
    when it isn't, the frontend hides the tab so users don't upload audio
    only to hit a 503.
    """
    return {"preparer": os.path.exists(PREPARER_SCRIPT_PATH)}


@app.post("/api/preparer/start")
async def preparer_start(
    config_json: str = Form(...),
    audio_file: UploadFile = File(...),
):
    """Upload audio and run the preparer to generate a voice training dataset."""
    if not os.path.exists(PREPARER_SCRIPT_PATH):
        raise HTTPException(
            status_code=503,
            detail="Preparer script not installed. Add app/alexandria_preparer.py to enable this feature.",
        )
    if process_state["preparer"]["running"]:
        raise HTTPException(status_code=400, detail="Preparer is already running.")

    try:
        config = PreparerConfig(**json.loads(config_json))
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Invalid config: {e}")

    has_space, free_gb = check_disk_space(ROOT_DIR, 2.0)
    if not has_space:
        raise HTTPException(status_code=400, detail=f"Insufficient disk space ({free_gb} GB free, 2 GB required).")

    audio_path = _child(UPLOADS_DIR, config.audio_filename)
    output_path = _child(PREPARER_OUTPUT_DIR, config.output_filename)
    async with aiofiles.open(audio_path, "wb") as f:
        while chunk := await audio_file.read(1024 * 1024):
            await f.write(chunk)

    def _run():
        state = process_state["preparer"]
        state["status"] = "running"
        state["output_file"] = None
        state["process"] = None

        cmd = [sys.executable, "-u", PREPARER_SCRIPT_PATH,
               "--audio", audio_path,
               "--output", output_path,
               "--lang", config.lang,
               "--min-confidence", str(config.min_confidence),
               "--min-snr", str(config.min_snr)]

        rc = _stream_subprocess_to_logs(cmd, BASE_DIR, state)

        if state.get("cancel"):
            state["status"] = "cancelled"
            state["logs"].append("Preparer cancelled.")
        elif rc == 0:
            state["status"] = "done"
            state["output_file"] = config.output_filename
            state["logs"].append("Preparer completed successfully.")
        else:
            state["status"] = "failed"
            state["logs"].append(f"Preparer failed (exit code {rc}).")

        state["process"] = None

    _start_job("preparer", _run, "Preparer is already running.")
    return {"status": "started"}


@app.post("/api/preparer/cancel")
async def preparer_cancel():
    state = process_state["preparer"]
    if not state["running"]:
        raise HTTPException(status_code=400, detail="No preparer is currently running.")
    proc = state.get("process")
    if proc:
        try:
            proc.terminate()
        except OSError:
            pass
    state["cancel"] = True
    return {"status": "cancel_requested"}


@app.get("/api/preparer/list")
async def preparer_list_outputs():
    """List completed dataset ZIP files available for download."""
    files = []
    if not os.path.exists(PREPARER_OUTPUT_DIR):
        return {"files": files}
    for fname in sorted(os.listdir(PREPARER_OUTPUT_DIR)):
        if not fname.endswith(".zip"):
            continue
        fpath = os.path.join(PREPARER_OUTPUT_DIR, fname)
        files.append({
            "filename": fname,
            "size_mb": round(os.path.getsize(fpath) / (1024 * 1024), 1),
            "modified": os.path.getmtime(fpath),
        })
    return {"files": files}


@app.get("/api/preparer/download/{filename:path}")
async def preparer_download(filename: str):
    """Download a generated dataset ZIP."""
    root = os.path.realpath(PREPARER_OUTPUT_DIR)
    file_path = os.path.realpath(os.path.join(PREPARER_OUTPUT_DIR, filename))
    if not file_path.startswith(root + os.sep) and file_path != root:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(file_path, media_type="application/zip", filename=os.path.basename(file_path))


@app.post("/api/preparer/batch/start")
async def preparer_batch_start(request: BatchPreparerRequest):
    """Process multiple audio files sequentially through the preparer script."""
    if not os.path.exists(PREPARER_SCRIPT_PATH):
        raise HTTPException(
            status_code=503,
            detail="Preparer script not installed. Add app/alexandria_preparer.py to enable this feature.",
        )
    if process_state["batch_preparer"]["running"]:
        raise HTTPException(status_code=400, detail="Batch preparer is already running.")

    has_space, free_gb = check_disk_space(ROOT_DIR, 5.0)
    if not has_space:
        raise HTTPException(status_code=400, detail=f"Insufficient disk space ({free_gb} GB free, 5 GB recommended).")

    # Every name is checked before starting: (audio path, output path) of each task
    paths = [(_child(UPLOADS_DIR, t.audio_filename), _child(PREPARER_OUTPUT_DIR, t.output_filename))
             for t in request.tasks]

    def _run():
        state = process_state["batch_preparer"]
        state["logs"] = [f"Starting batch of {len(request.tasks)} tasks..."]
        state["tasks"] = [{"audio": t.audio_filename, "status": "pending"} for t in request.tasks]
        state["current_task_idx"] = -1

        for i, task in enumerate(request.tasks):
            if state["cancel"]:
                state["logs"].append("Batch cancelled.")
                break

            state["current_task_idx"] = i
            state["tasks"][i]["status"] = "running"

            audio_path, output_path = paths[i]
            if not os.path.exists(audio_path):
                state["logs"].append(f"[{i+1}/{len(request.tasks)}] Skipping — audio not found: {task.audio_filename}")
                state["tasks"][i]["status"] = "failed"
                continue

            state["logs"].append(f"--- [{i+1}/{len(request.tasks)}] {task.audio_filename} ---")

            cmd = [sys.executable, "-u", PREPARER_SCRIPT_PATH,
                   "--audio", audio_path,
                   "--output", output_path,
                   "--lang", request.lang,
                   "--min-confidence", str(request.min_confidence),
                   "--min-snr", str(request.min_snr)]

            rc = _stream_subprocess_to_logs(cmd, BASE_DIR, state, log_prefix=f"[{i+1}] ")

            if state.get("cancel"):
                state["tasks"][i]["status"] = "cancelled"
                break
            elif rc == 0:
                state["tasks"][i]["status"] = "done"
                state["logs"].append(f"[{i+1}] Done: {task.audio_filename}")
            else:
                state["tasks"][i]["status"] = "failed"
                state["logs"].append(f"[{i+1}] Failed (exit {rc}): {task.audio_filename}")

        state["logs"].append("Batch processing finished.")

    _start_job("batch_preparer", _run, "Batch preparer is already running.")
    return {"status": "started", "task_count": len(request.tasks)}


@app.post("/api/preparer/batch/cancel")
async def preparer_batch_cancel():
    process_state["batch_preparer"]["cancel"] = True
    return {"status": "cancel_requested"}


if __name__ == "__main__":
    import uvicorn
    # The server prints names and lines of the book too: a console or a pipe that
    # cannot show a character must not make the generation fail
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(errors="backslashreplace")
    host = os.environ.get("ALEXANDRIA_HOST", "127.0.0.1")
    port = int(os.environ.get("ALEXANDRIA_PORT", "4200"))
    uvicorn.run(app, host=host, port=port, access_log=False)
