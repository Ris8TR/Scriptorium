"""Page, settings and system status."""
import os
import re
import json
import shutil
from typing import List, Optional
import subprocess
from fastapi import HTTPException, APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel
from paths import PROJECT_DIR
from utils import atomic_json_write
import languages
import prompt_library
from core import (
    CONFIG_PATH, DATA_DIR, STATIC_DIR, logger, project_manager,
)

router = APIRouter()

# --- System Helpers ---

def _nvidia_load(card):
    """(load in percent, temperature in °C, memory used in MiB) of a card from nvidia-smi; None where unknown."""
    try:
        uuid = str(card.uuid)
        result = subprocess.run(
            ["nvidia-smi", f"--id={uuid if uuid.startswith('GPU-') else 'GPU-' + uuid}",
             "--query-gpu=utilization.gpu,temperature.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2)
        values = [v.strip() for v in result.stdout.strip().split(",")] if result.returncode == 0 else []
        load, temperature, used = (round(float(v)) if re.fullmatch(r"\d+(\.\d+)?", v) else None for v in values)
        return load, temperature, used
    except Exception:  # AMD card, or no driver tools
        return None, None, None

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
        gb = 1024 ** 3
        card = torch.cuda.get_device_properties(0)
        allocated = torch.cuda.memory_allocated() / gb
        reserved = torch.cuda.memory_reserved() / gb
        total = card.total_memory / gb
        # Memory of the whole card: the LLM, the desktop and games use it too.
        # The driver knows it; on Windows PyTorch leaves the other programs out.
        load, temperature, used = _nvidia_load(card)
        if used is not None:
            used /= 1024
        else:
            try:
                free, all_memory = torch.cuda.mem_get_info(0)
                used = (all_memory - free) / gb
            except Exception:
                used = reserved

        stats['name'] = str(card.name)
        stats['allocated_gb'] = allocated
        stats['reserved_gb'] = reserved
        stats['used_gb'] = used
        stats['total_gb'] = total
        stats['allocated_percent'] = (allocated / total * 100) if total > 0 else 0
        stats['used_percent'] = (used / total * 100) if total > 0 else 0
        stats['utilization_percent'], stats['temperature_c'] = load, temperature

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
            pass

    except Exception as e:
        logger.debug(f"Could not get GPU stats: {e}")
        return None

    return stats

def get_cpu_ram_stats():
    """(processor, memory) of the whole computer; None, None without psutil."""
    try:
        import psutil
        memory = psutil.virtual_memory()
        used = memory.total - memory.available
        # the load since the previous call: the page asks every few seconds
        return {"percent": round(psutil.cpu_percent())}, {
            "used_gb": used / 1024 ** 3,
            "total_gb": memory.total / 1024 ** 3,
            "used_percent": used / memory.total * 100,
        }
    except Exception as e:
        logger.debug(f"Could not get CPU and RAM stats: {e}")
        return None, None

def check_disk_space(path, required_gb):
    """Check if disk has enough space. Returns (has_space, free_gb)."""
    try:
        stat = shutil.disk_usage(path)
        free_gb = stat.free / (1024 ** 3)
        return free_gb >= required_gb, free_gb
    except Exception:
        return True, 0

@router.get("/api/system/stats")
def get_system_stats():  # not async: nvidia-smi must not stop the other requests
    """Load of the computer: processor, memory, graphics card and disk."""
    cpu, ram = get_cpu_ram_stats()
    gpu = get_gpu_stats()
    # Check root dir for disk space
    has_space, free_gb = check_disk_space(DATA_DIR, 1.0) # 1GB threshold for generic warning
    
    return {
        "cpu": cpu,
        "ram": ram,
        "gpu": gpu,
        "disk": {
            "free_gb": round(free_gb, 2),
            "total_gb": round(shutil.disk_usage(DATA_DIR).total / (1024 ** 3), 2),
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


# Endpoints

@router.get("/")
async def read_index():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )

@router.get("/favicon.ico")
async def read_favicon():
    favicon_path = os.path.join(PROJECT_DIR, "pinokio", "icon.png")
    if os.path.exists(favicon_path):
        return FileResponse(favicon_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Favicon not found")

@router.get("/api/config")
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
    state_path = os.path.join(DATA_DIR, "state.json")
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

@router.get("/api/default_prompts")
async def get_default_prompts(language: Optional[str] = None):
    """Default prompts for a book language (the configured one when omitted)."""
    if language is None and os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            language = languages.book_language(json.load(f))
    return prompt_library.defaults(language)

@router.post("/api/config")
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
