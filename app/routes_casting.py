"""Voice actors and automatic casting."""
import os
import json
from typing import List, Optional
import threading
from fastapi import HTTPException, APIRouter
from pydantic import BaseModel
from utils import atomic_json_write
import languages
from core import (
    CONFIG_PATH, ROOT_DIR, SCRIPT_PATH, VOICE_ACTORS_DIR, VOICE_ACTORS_NAME, VOICE_CONFIG_PATH,
    VoiceConfigItem, logger, process_state,
)

router = APIRouter()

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


@router.get("/api/voice_actors")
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


@router.post("/api/voice_actors/ref_text")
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


@router.post("/api/voice_actors/auto_assign")
async def voice_actors_auto_assign(request: AutoAssignRequest):
    """Start the LLM analysis and build a voice proposal for every character."""
    state = process_state["voice_assign"]
    if state["running"]:
        raise HTTPException(status_code=400, detail="Voice assignment already running")
    state.update({"running": True, "logs": [], "cancel": False, "result": None, "error": None})
    threading.Thread(target=_run_voice_assign, args=(request.actor, request.reanalyze), daemon=True).start()
    return {"status": "started"}


@router.post("/api/voice_actors/cancel_assign")
async def voice_actors_cancel_assign():
    process_state["voice_assign"]["cancel"] = True
    return {"status": "cancelling"}


@router.post("/api/voice_actors/apply_assignment")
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
