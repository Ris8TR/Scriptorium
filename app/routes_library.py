"""Saved scripts and book series."""
import os
import json
import shutil
from typing import List
from fastapi import HTTPException, APIRouter
from pydantic import BaseModel
from utils import atomic_json_write
from series import SeriesError
from speakers import normalize_working_files
import audio_chapters
import script_name
from core import (
    CHUNKS_PATH, DATA_DIR, SCRIPTS_DIR, SCRIPT_PATH, VOICE_CONFIG_PATH, _child, _refuse_while_busy,
    _refuse_while_series_open, _sanitize_name, logger, process_state, project_manager, series_store,
)

router = APIRouter()

## ── Saved Scripts ──────────────────────────────────────────────

SCRIPT_CHAPTERS_PATH = os.path.join(DATA_DIR, audio_chapters.SIDECAR_NAME)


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

@router.get("/api/scripts")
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

@router.get("/api/open_book")
async def get_open_book():
    """The saved script that is open now (None when it was not saved) and its lines with audio."""
    name, audio_lines = series_store.open_book([s["name"] for s in await list_saved_scripts()])
    return {"name": name, "audio_lines": audio_lines}

class ScriptSaveRequest(BaseModel):
    name: str

@router.post("/api/scripts/save")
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

    script_name.remember(DATA_DIR, safe_name)
    logger.info(f"Script saved as '{safe_name}'")
    return {"status": "saved", "name": safe_name}

class ScriptLoadRequest(BaseModel):
    name: str

@router.post("/api/scripts/load")
async def load_script(request: ScriptLoadRequest):
    """Load a saved script, replacing the current annotated_script.json and chunks."""
    _refuse_while_series_open()
    if process_state["audio"]["running"]:
        raise HTTPException(status_code=409, detail="Cannot load a script while audio generation is running.")

    src = _child(SCRIPTS_DIR, f"{request.name}.json")
    if not os.path.exists(src):
        raise HTTPException(status_code=404, detail=f"Saved script '{request.name}' not found.")

    shutil.copy2(src, SCRIPT_PATH)
    script_name.remember(DATA_DIR, request.name)

    companion = os.path.join(SCRIPTS_DIR, f"{request.name}.voice_config.json")
    if os.path.exists(companion):
        shutil.copy2(companion, VOICE_CONFIG_PATH)
    normalize_working_files(DATA_DIR)
    audio_chapters.replace_file(_saved_chapters_path(request.name), SCRIPT_CHAPTERS_PATH)

    # Delete chunks so they regenerate from the loaded script
    if os.path.exists(CHUNKS_PATH):
        os.remove(CHUNKS_PATH)

    # A book of a series always gets the voices of its series
    series_name = _apply_series_voices_to_working_book(request.name)

    logger.info(f"Script '{request.name}' loaded" + (f" with the voices of series '{series_name}'" if series_name else ""))
    return {"status": "loaded", "name": request.name, "series": series_name}

@router.delete("/api/scripts/{name}")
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


def _series_call(fn, *args):
    """Run a SeriesStore method, turning SeriesError into an HTTP error."""
    try:
        return fn(*args)
    except SeriesError as e:
        raise HTTPException(status_code=e.status, detail=str(e))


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


@router.get("/api/series")
async def series_list():
    return {"series": series_store.list(), "active": series_store.active()}


@router.post("/api/series")
async def series_create(request: SeriesCreateRequest):
    sid = _series_call(series_store.create, request.name)
    return {"status": "created", "id": sid}


@router.delete("/api/series/{sid}")
async def series_delete(sid: str):
    _series_call(series_store.delete, sid)
    return {"status": "deleted", "id": sid}


@router.post("/api/series/{sid}/books")
async def series_set_books(sid: str, request: SeriesBooksRequest):
    """Set the books of the series (saved scripts, in reading order)."""
    return _series_call(series_store.set_books, sid, request.books)


@router.post("/api/series/{sid}/add_current")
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


@router.get("/api/series/{sid}/cast")
async def series_cast(sid: str):
    """Every character of the series, with lines per book and the series voice."""
    return _series_call(series_store.cast, sid)


@router.post("/api/series/{sid}/open_cast")
async def series_open_cast(sid: str):
    """Load the cast of the whole series into the Voices tab (the open book is set aside)."""
    _refuse_while_busy()
    result = _series_call(series_store.open_cast, sid)
    logger.info(f"Series cast '{sid}' opened: {result['lines']} lines from {result['books']} books")
    return {"status": "opened", **result}


@router.post("/api/series/save_cast")
async def series_save_cast():
    """Store the voices of the open cast in the series and in each of its books."""
    _refuse_while_busy()
    result = _series_call(series_store.save_cast)
    logger.info(f"Series '{result['series']}': {result['voices']} voices saved into {len(result['books'])} books")
    return {"status": "saved", **result}


@router.post("/api/series/close_cast")
async def series_close_cast():
    """Put back the book that was open before the series cast."""
    _refuse_while_busy()
    result = _series_call(series_store.close_cast)
    logger.info(f"Series cast '{result['series']}' closed")
    return {"status": "closed", **result}


@router.post("/api/series/{sid}/load_book")
async def series_load_book(sid: str, request: SeriesBookRequest):
    """Make a book of the series the current script, with the voices of the series."""
    _refuse_while_busy()
    result = _series_call(series_store.load_book, sid, request.book)
    script_name.remember(DATA_DIR, request.book)
    logger.info(f"Book '{request.book}' of series '{sid}' loaded")
    return {"status": "loaded", **result}
