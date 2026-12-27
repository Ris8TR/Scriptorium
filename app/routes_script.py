"""Book upload, chapters, script generation and review."""
import os
import sys
import json
from typing import List, Optional
from math import ceil
from fastapi import UploadFile, File, HTTPException, APIRouter
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
import aiofiles
from utils import atomic_json_write
import script_progress
from epub_book import extract_epub_chapters, chapter_index, select_text
from pdf_book import extract_pdf_chapters
from core import (
    CHUNKS_PATH, CONFIG_PATH, DATA_DIR, SCRIPT_PATH, SCRIPT_PROGRESS_PATH, UPLOADS_DIR, _child,
    _refuse_while_series_open, _start_job, logger, process_state, run_process,
)

router = APIRouter()

_BOOK_READERS = {".epub": extract_epub_chapters, ".pdf": extract_pdf_chapters}

class ContextualReviewRequest(BaseModel):
    window_size: int = 4

def _load_state():
    state_path = os.path.join(DATA_DIR, "state.json")
    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except (json.JSONDecodeError, ValueError):
                pass
    return {}


def _save_state(state):
    atomic_json_write(state, os.path.join(DATA_DIR, "state.json"))


def _chapters_path_for(txt_path: str) -> str:
    return txt_path.rsplit('.', 1)[0] + '.chapters.json'


def _selection_path_for(txt_path: str) -> str:
    """Text of the selected chapters, given to the script generator."""
    return txt_path.rsplit('.', 1)[0] + '.selection.txt'


def _current_chapters():
    """(chapter index, input text path) of the uploaded EPUB or PDF, or (None, path)."""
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


@router.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    _refuse_while_series_open()
    file_path = _child(UPLOADS_DIR, file.filename)
    async with aiofiles.open(file_path, 'wb') as out_file:
        content = await file.read()
        await out_file.write(content)

    # Convert EPUB and PDF to plain text (chapters joined by a blank line) and
    # keep the chapter list next to it, so the Script tab can pick chapters.
    chapters = None
    chapters_path = None
    kind = os.path.splitext(file.filename)[1].lower()
    if kind in _BOOK_READERS:
        name = kind[1:].upper()
        try:  # in a thread: a long PDF takes some seconds and the page must keep answering
            found = await run_in_threadpool(_BOOK_READERS[kind], file_path)
        except Exception as e:
            os.remove(file_path)
            raise HTTPException(status_code=400, detail=f"Failed to process {name}: {e}")
        text = '\n\n'.join(ch["text"] for ch in found)
        if not text.strip():
            os.remove(file_path)
            raise HTTPException(status_code=400, detail=f"No readable text content found in {name}.")
        txt_path = file_path.rsplit('.', 1)[0] + '.txt'
        with open(txt_path, 'w', encoding='utf-8') as f:
            f.write(text)
        file_path = txt_path
        if kind == '.epub' or len(found) > 1:  # one "chapter" in a PDF: none was recognised
            chapters = chapter_index(found)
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


@router.get("/api/chapters")
async def get_chapters():
    """Chapters of the uploaded EPUB or PDF (empty for plain text) and the last selection."""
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
    # EPUB and PDF only: indices (0-based) of the chapters to put in the script.
    # None = the whole book.
    chapters: Optional[List[int]] = None

@router.post("/api/generate_script")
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
    state_path = os.path.join(DATA_DIR, "state.json")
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


@router.post("/api/cancel_script")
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


@router.get("/api/script_progress")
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


@router.get("/api/review_progress")
async def get_review_progress():
    """Batch-by-batch state of the current/last script review (review_progress.json)."""
    running = process_state["review"]["running"]
    path = os.path.join(DATA_DIR, "review_progress.json")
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


@router.get("/api/script_progress/chunk/{index}")
async def get_script_progress_chunk(index: int):
    """Full detail of one chunk: source text, generated entries, missing passages."""
    progress = _load_settled_progress()
    if not progress:
        raise HTTPException(status_code=404, detail="No saved generation.")
    if index < 1 or index > len(progress["chunks"]):
        raise HTTPException(status_code=404, detail="No such chunk.")
    return progress["chunks"][index - 1]


@router.get("/api/script_progress/entries")
async def get_script_progress_entries():
    """Partial script: entries of every chunk generated so far, in book order."""
    progress = _load_settled_progress()
    if not progress:
        raise HTTPException(status_code=404, detail="No saved generation.")
    return script_progress.assembled_entries(progress)


@router.post("/api/script_progress/apply")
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

@router.post("/api/review_script")
async def review_script():
    _refuse_while_series_open()
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=400, detail="No annotated script found. Generate a script first.")

    if process_state["review"]["running"]:
        raise HTTPException(status_code=400, detail="Script review already running")

    _start_job("review", lambda: run_process([sys.executable, "-u", "review_script.py"], "review"),
               "Script review already running")
    return {"status": "started"}

@router.post("/api/review_script_contextual")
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

@router.get("/api/annotated_script")
async def get_annotated_script():
    """Return the current working annotated_script.json."""
    if not os.path.exists(SCRIPT_PATH):
        raise HTTPException(status_code=404, detail="No annotated script found")
    with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

@router.get("/api/status/{task_name}")
async def get_status(task_name: str):
    if task_name not in process_state:
        raise HTTPException(status_code=404, detail="Task not found")
    state = dict(process_state[task_name])
    state.pop("process", None)
    return state
