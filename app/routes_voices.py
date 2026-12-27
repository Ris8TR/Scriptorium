"""Voices of the characters: settings, personas, designed, cloned and MiniMax voices."""
import os
import sys
import json
import shutil
from typing import Optional, Dict
import re
import time
import asyncio
import tempfile
from fastapi import UploadFile, File, Form, HTTPException, APIRouter
from pydantic import BaseModel
import requests
import aiofiles
from speakers import speaker_name
from utils import atomic_json_write
from core import (
    CLONE_VOICES_DIR, CONFIG_PATH, DESIGNED_VOICES_DIR, SCRIPT_PATH, VOICE_CONFIG_PATH, VoiceConfigItem,
    _child, _load_manifest, _preview_lock, _sanitize_name, _save_manifest, _start_job, _unload_engine, logger,
    process_state, project_manager, run_process,
)

router = APIRouter()

class VoiceDesignPreviewRequest(BaseModel):
    description: str
    sample_text: str
    language: Optional[str] = None

class VoiceDesignSaveRequest(BaseModel):
    name: str
    description: str
    sample_text: str
    preview_file: str

class GeneratePersonasRequest(BaseModel):
    advanced: bool = False
    batch_size: int = 40

@router.get("/api/voices")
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


@router.post("/api/generate_personas")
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


@router.post("/api/cancel_persona")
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

@router.post("/api/save_voice_config")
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
        current_config[speaker_name(voice_name)] = config.model_dump()

    atomic_json_write(current_config, VOICE_CONFIG_PATH)

    return {"status": "saved"}

## ── Voice Designer ──────────────────────────────────────────────

DESIGNED_VOICES_MANIFEST = os.path.join(DESIGNED_VOICES_DIR, "manifest.json")

@router.post("/api/voice_design/preview")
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

@router.post("/api/voice_design/save")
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

@router.get("/api/voice_design/list")
async def voice_design_list():
    """List all saved designed voices."""
    return _load_manifest(DESIGNED_VOICES_MANIFEST)

@router.delete("/api/voice_design/{voice_id}")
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

@router.get("/api/clone_voices/list")
async def clone_voices_list():
    """List all uploaded clone voices."""
    return _load_manifest(CLONE_VOICES_MANIFEST)

@router.post("/api/clone_voices/upload")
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

@router.delete("/api/clone_voices/{voice_id}")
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

@router.get("/api/chatterbox/status")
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


@router.get("/api/minimax/options")
async def minimax_options():
    """Regions, clone models, upload purposes and audio formats supported by the MiniMax calls."""
    import minimax_api
    return {
        "regions": minimax_api.REGIONS,
        "clone_models": list(minimax_api.CLONE_MODELS),
        "upload_purposes": list(minimax_api.UPLOAD_PURPOSES),
        "audio_formats": list(minimax_api.AUDIO_FORMATS),
    }


@router.post("/api/minimax/voice_clone")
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


@router.post("/api/minimax/voice_design")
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
