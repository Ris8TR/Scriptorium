"""Lines of the audiobook: editing, audio generation, merge and exports."""
import os
import json
from typing import List, Optional
import time
import threading
from fastapi import UploadFile, File, HTTPException, APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel
import audio_chapters
import paths
from core import (
    CONFIG_PATH, DATA_DIR, _output_name, _preview_lock, _refuse_while_generating_audio,
    _refuse_while_series_open, _single_lines_running, _start_job, logger, process_state, project_manager,
)

router = APIRouter()

class ChunkUpdate(BaseModel):
    text: Optional[str] = None
    instruct: Optional[str] = None
    speaker: Optional[str] = None
    pause_after: Optional[int] = None

class BatchGenerateRequest(BaseModel):
    indices: List[int]

@router.get("/api/audiobook")
async def get_audiobook():
    mp3_path = paths.latest_output(".mp3")
    if not mp3_path:
        raise HTTPException(status_code=404, detail="Audiobook not found")
    return FileResponse(mp3_path, filename=os.path.basename(mp3_path), media_type="audio/mpeg")

# --- Chunk Management Endpoints ---

_chunks_body_cache = {"key": None, "body": None}

@router.get("/api/chunks")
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


@router.get("/api/audio_chapters")
def get_audio_chapters():
    """Chapters of the working script with the progress of their audio ([] when unknown)."""
    return {"chapters": project_manager.chapter_summary()}


@router.post("/api/audio_chapters/{index}")
def rename_audio_chapter(index: int, request: ChapterRenameRequest):
    """Change the title of a chapter (the one shown by audiobook players)."""
    if not request.title.strip():
        raise HTTPException(status_code=400, detail="Enter a title for the chapter.")
    if not audio_chapters.rename(DATA_DIR, index, request.title):
        raise HTTPException(status_code=404, detail="Chapter not found")
    return {"status": "saved"}


class ChunkRestoreRequest(BaseModel):
    chunk: dict
    at_index: int

@router.post("/api/chunks/restore")
async def restore_chunk(request: ChunkRestoreRequest):
    """Re-insert a previously deleted chunk at a specific index."""
    _refuse_while_generating_audio()
    chunks = project_manager.restore_chunk(request.at_index, request.chunk)
    if chunks is None:
        raise HTTPException(status_code=400, detail="Failed to restore chunk")
    return {"status": "ok", "total": len(chunks)}

@router.post("/api/chunks/{index}")
async def update_chunk(index: int, update: ChunkUpdate):
    data = update.model_dump(exclude_unset=True)
    chunk = project_manager.update_chunk(index, data)
    if not chunk:
        raise HTTPException(status_code=404, detail="Chunk not found")
    logger.info(f"Chunk {index} updated: {', '.join(data)}")  # never the text of the book
    return chunk

@router.post("/api/chunks/{index}/insert")
async def insert_chunk(index: int):
    """Insert an empty chunk after the given index."""
    _refuse_while_generating_audio()
    chunks = project_manager.insert_chunk(index)
    if chunks is None:
        raise HTTPException(status_code=404, detail="Invalid chunk index")
    return {"status": "ok", "total": len(chunks)}

@router.delete("/api/chunks/{index}")
async def delete_chunk(index: int):
    """Delete a chunk at the given index."""
    _refuse_while_generating_audio()
    result = project_manager.delete_chunk(index)
    if result is None:
        raise HTTPException(status_code=400, detail="Cannot delete chunk (invalid index or last remaining chunk)")
    deleted, chunks = result
    return {"status": "ok", "deleted": deleted, "total": len(chunks)}

@router.post("/api/chunks/{index}/generate")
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


@router.post("/api/merge")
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
                progress=_make_merge_progress(process_state["audio"]), name=_output_name())
            process_state["audio"]["logs"].append(f"Total time: {_fmt_hms(time.time() - t0)}")
            if success:
                process_state["audio"]["logs"].append(f"Merge complete: output/{msg}")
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

@router.post("/api/unload")
def unload_models_endpoint():
    """Manually free cached TTS models from VRAM."""
    engine = project_manager.engine
    if engine is None:
        return {"status": "noop", "unloaded": []}
    with _preview_lock:
        unloaded = engine.unload_models()
    return {"status": "ok", "unloaded": unloaded}

@router.post("/api/export_audacity")
async def export_audacity_endpoint():
    _refuse_while_series_open()
    if process_state["audacity_export"]["running"]:
        raise HTTPException(status_code=400, detail="Audacity export already running")

    def task():
        process_state["audacity_export"]["logs"] = ["Starting Audacity export..."]
        try:
            success, msg = project_manager.export_audacity(name=_output_name())
            if success:
                process_state["audacity_export"]["logs"].append(f"Export complete: output/{msg}")
            else:
                process_state["audacity_export"]["logs"].append(f"Export failed: {msg}")
        except Exception as e:
            process_state["audacity_export"]["logs"].append(f"Export error: {e}")

    _start_job("audacity_export", task, "Audacity export already running")
    return {"status": "started"}

@router.get("/api/export_audacity")
async def get_audacity_export():
    zip_path = paths.latest_output(".zip")
    if not zip_path:
        raise HTTPException(status_code=404, detail="Audacity export not found. Generate it first.")
    return FileResponse(zip_path, filename=os.path.basename(zip_path), media_type="application/zip")

class M4bExportRequest(BaseModel):
    per_chunk_chapters: bool = False
    title: str = ""
    author: str = ""
    narrator: str = ""
    year: str = ""
    description: str = ""

@router.post("/api/merge_m4b")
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
                "cover_path": os.path.join(DATA_DIR, "m4b_cover.jpg") if os.path.exists(os.path.join(DATA_DIR, "m4b_cover.jpg")) else "",
            }
            success, msg = project_manager.merge_m4b(
                per_chunk_chapters=request.per_chunk_chapters, metadata=meta,
                progress=_make_merge_progress(process_state["m4b_export"]), name=_output_name())
            if success:
                process_state["m4b_export"]["logs"].append(f"Export complete: output/{msg}")
            else:
                process_state["m4b_export"]["logs"].append(f"Export failed: {msg}")
        except Exception as e:
            process_state["m4b_export"]["logs"].append(f"Export error: {e}")
        finally:
            process_state["m4b_export"]["progress"] = None

    _start_job("m4b_export", task, "M4B export already running")
    return {"status": "started"}

@router.get("/api/audiobook_m4b")
async def get_audiobook_m4b():
    m4b_path = paths.latest_output(".m4b")
    if not m4b_path:
        raise HTTPException(status_code=404, detail="M4B audiobook not found. Export it first.")
    return FileResponse(m4b_path, filename=os.path.basename(m4b_path), media_type="audio/mp4")

@router.post("/api/m4b_cover")
async def upload_m4b_cover(file: UploadFile = File(...)):
    """Upload a cover image for M4B export."""
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")
    cover_path = os.path.join(DATA_DIR, "m4b_cover.jpg")
    content = await file.read()
    with open(cover_path, "wb") as f:
        f.write(content)
    return {"status": "uploaded", "path": cover_path}

@router.delete("/api/m4b_cover")
async def delete_m4b_cover():
    """Remove the uploaded cover image."""
    cover_path = os.path.join(DATA_DIR, "m4b_cover.jpg")
    if os.path.exists(cover_path):
        os.remove(cover_path)
    return {"status": "removed"}

@router.post("/api/generate_batch")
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

@router.post("/api/generate_batch_fast")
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

@router.post("/api/cancel_audio")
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
