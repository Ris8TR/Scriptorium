"""Chatterbox Multilingual worker: runs in its own virtual environment (app/env_chatterbox).

Chatterbox needs other versions of transformers and numpy than Qwen3-TTS, so it
cannot share app/env. Scriptorium starts this script with the Python of the
Chatterbox environment (see chatterbox_backend.py) and talks to it with one JSON
object per line:

  stdin   {"id": 1, "cmd": "generate", "text": "...", "language": "it",
           "ref_audio": "C:/.../ref.wav", "output": "C:/.../out.wav",
           "exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.8, "seed": -1}
          {"id": 2, "cmd": "ping"}            {"cmd": "quit"}
  stdout  {"id": 1, "ok": true, "duration": 4.2, "seconds": 9.1}
          {"id": 1, "ok": false, "error": "..."}

The first line on stdout is {"ready": true, "device": ..., "sample_rate": ...}
once the model is loaded. Everything else the libraries print goes to stderr.
Imports nothing from Scriptorium.
"""
import json
import os
import re
import sys
import time

_proto = None  # the real stdout, reserved for the protocol (see _take_stdout)


def _take_stdout():
    """Keep stdout for the protocol only: whatever the libraries print (also from C code) goes to stderr."""
    global _proto
    _proto = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    os.environ.setdefault("TQDM_DISABLE", "1")

# Chatterbox stops a generation at 1000 speech tokens (about 40 s): longer
# lines are split at sentence ends and joined with a short pause.
MAX_CHARS = 280
JOIN_PAUSE_S = 0.12


def send(obj):
    _proto.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _proto.flush()


def split_text(text, limit=MAX_CHARS):
    text = " ".join(text.split())
    if len(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[.!?…»”\"])\s+", text)
    parts, cur = [], ""
    for s in sentences:
        while len(s) > limit:  # one very long sentence: cut at a comma or a space
            cut = max(s.rfind(", ", 0, limit), s.rfind(" ", 0, limit))
            cut = cut if cut > limit // 2 else limit
            head, s = s[:cut + 1].strip(), s[cut + 1:].strip()
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(head)
        if cur and len(cur) + 1 + len(s) > limit:
            parts.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        parts.append(cur)
    return [p for p in parts if p]


def main():
    import torch
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS, SUPPORTED_LANGUAGES

    device = os.environ.get("CHATTERBOX_DEVICE") or "auto"
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.time()
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    sr = model.sr
    send({"ready": True, "device": device, "sample_rate": sr,
          "load_seconds": round(time.time() - t0, 1), "languages": sorted(SUPPORTED_LANGUAGES)})

    import numpy as np
    import soundfile as sf

    conds_cache = {}  # (ref path, mtime, exaggeration) -> Conditionals

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            send({"ok": False, "error": "bad json"})
            continue
        cmd = req.get("cmd")
        rid = req.get("id")
        if cmd == "quit":
            break
        if cmd == "ping":
            send({"id": rid, "ok": True})
            continue
        if cmd != "generate":
            send({"id": rid, "ok": False, "error": f"unknown command {cmd}"})
            continue
        try:
            t1 = time.time()
            ref = req["ref_audio"]
            exaggeration = float(req.get("exaggeration", 0.5))
            key = (ref, os.path.getmtime(ref), exaggeration)
            if key not in conds_cache:
                model.prepare_conditionals(ref, exaggeration=exaggeration)
                conds_cache[key] = model.conds
            model.conds = conds_cache[key]
            seed = int(req.get("seed", -1))
            if seed >= 0:
                torch.manual_seed(seed)
            lang = req.get("language") or None
            if lang and lang not in SUPPORTED_LANGUAGES:
                lang = None
            pieces = []
            for part in split_text(req["text"]):
                wav = model.generate(part, language_id=lang, exaggeration=exaggeration,
                                     cfg_weight=float(req.get("cfg_weight", 0.5)),
                                     temperature=float(req.get("temperature", 0.8)))
                pieces.append(wav.squeeze(0).cpu().numpy())
                pieces.append(np.zeros(int(sr * JOIN_PAUSE_S), dtype=pieces[-1].dtype))
            audio = np.concatenate(pieces[:-1]) if pieces else np.zeros(1, dtype=np.float32)
            sf.write(req["output"], audio, sr)
            send({"id": rid, "ok": True, "duration": round(len(audio) / sr, 2),
                  "seconds": round(time.time() - t1, 2)})
        except Exception as e:  # report and keep serving
            import traceback
            traceback.print_exc()
            send({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    _take_stdout()
    try:
        main()
    except Exception as e:
        send({"ready": False, "error": f"{type(e).__name__}: {e}"})
        raise
