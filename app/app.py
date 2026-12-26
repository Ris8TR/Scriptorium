"""Scriptorium (Alexandria) web server: static files, request checks, endpoints of the routes_*.py files."""
import os
import sys
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from request_origin import get_request_refusal
from core import (
    BUILTIN_LORA_DIR, CLONE_VOICES_DIR, DATASET_BUILDER_DIR, DESIGNED_VOICES_DIR, LORA_MODELS_DIR, STATIC_DIR,
    VOICELINES_DIR, VOICE_ACTORS_DIR, VOICE_ACTORS_NAME,
)
import routes_setup
import routes_script
import routes_voices
import routes_audio
import routes_library
import routes_casting
import routes_training
import routes_dataset

app = FastAPI(title="Scriptorium (Alexandria)")


class PageFiles(StaticFiles):
    """Scripts and styles of the page, which the browser checks at every load.

    Without this it could keep an old script after an update of the program.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", PageFiles(directory=STATIC_DIR), name="static")
app.mount("/voicelines", StaticFiles(directory=VOICELINES_DIR), name="voicelines")

# Designed voices directory for voice designer feature
app.mount("/designed_voices", StaticFiles(directory=DESIGNED_VOICES_DIR), name="designed_voices")

# Clone voices directory for user-uploaded reference audio
app.mount("/clone_voices", StaticFiles(directory=CLONE_VOICES_DIR), name="clone_voices")

# Voice actors' reference audio (listened to from the Voices tab)
app.mount(f"/{VOICE_ACTORS_NAME}", StaticFiles(directory=VOICE_ACTORS_DIR), name="voice_actors")

# LoRA models directory for trained adapter test audio
app.mount("/lora_models", StaticFiles(directory=LORA_MODELS_DIR), name="lora_models")

# Built-in LoRA adapters directory
app.mount("/builtin_lora", StaticFiles(directory=BUILTIN_LORA_DIR), name="builtin_lora")

# Dataset builder directory for preview audio
app.mount("/dataset_builder", StaticFiles(directory=DATASET_BUILDER_DIR), name="dataset_builder")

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

app.include_router(routes_setup.router)
app.include_router(routes_script.router)
app.include_router(routes_voices.router)
app.include_router(routes_audio.router)
app.include_router(routes_library.router)
app.include_router(routes_casting.router)
app.include_router(routes_training.router)
app.include_router(routes_dataset.router)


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
