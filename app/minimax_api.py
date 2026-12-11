"""MiniMax voice cloning and voice design (HTTP API, ``requests`` only).

Three calls, as documented at platform.minimax.io:

* ``POST /v1/files/upload``  multipart ``purpose`` + ``file`` -> ``file.file_id``
* ``POST /v1/voice_clone``   a cloned voice from an uploaded recording
* ``POST /v1/voice_design``  a voice from a text description

Authentication is ``Authorization: Bearer <API key>``. A cloned voice that is
not used for 7 days is deleted by MiniMax.
"""
import os
import re

REGIONS = {
    "global": "https://api.minimax.io",
    "china": "https://api.minimaxi.com",
}
DEFAULT_REGION = "global"

CLONE_MODELS = ("speech-2.8-hd", "speech-2.6-hd", "speech-02-hd", "speech-01-hd")
DEFAULT_CLONE_MODEL = "speech-2.8-hd"

# voice_clone: the recording to clone (10 s - 5 min);
# prompt_audio: an optional short sample (< 8 s) with its transcript.
UPLOAD_PURPOSES = ("voice_clone", "prompt_audio")
AUDIO_FORMATS = ("mp3", "m4a", "wav")
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

# 8-256 characters, starts with a letter, letters/digits/-/_, not ending in - or _
VOICE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{6,254}[A-Za-z0-9]$")

TIMEOUT = 120


class MiniMaxError(Exception):
    """A request MiniMax refused, or a value refused before sending it."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def base_url(region):
    try:
        return REGIONS[region or DEFAULT_REGION]
    except KeyError:
        raise MiniMaxError(f"Unknown MiniMax region '{region}' (use: {', '.join(REGIONS)})")


def check_voice_id(voice_id):
    if not VOICE_ID_RE.match(voice_id or ""):
        raise MiniMaxError(
            "Invalid voice_id: 8-256 characters, starting with a letter, only letters, digits, "
            "'-' and '_', not ending with '-' or '_'.")


def _check_response(resp):
    try:
        data = resp.json()
    except ValueError:
        raise MiniMaxError(f"MiniMax answered with HTTP {resp.status_code} and no JSON", resp.status_code)
    base = data.get("base_resp") or {}
    code = base.get("status_code", 0)
    if resp.status_code >= 400 or code not in (0, None):
        raise MiniMaxError(f"MiniMax error {code}: {base.get('status_msg') or resp.reason}", code)
    return data


class MiniMaxClient:
    def __init__(self, api_key, region=DEFAULT_REGION, voice_clone_model=DEFAULT_CLONE_MODEL,
                 session=None):
        if not api_key:
            raise MiniMaxError("MiniMax API key missing: set it in Setup.")
        self.api_key = api_key
        self.base = base_url(region)
        self.model = voice_clone_model or DEFAULT_CLONE_MODEL
        if self.model not in CLONE_MODELS:
            raise MiniMaxError(f"Unsupported clone model '{self.model}' (use: {', '.join(CLONE_MODELS)})")
        if session is None:
            import requests  # imported here so the module loads without it (unit tests)
            session = requests.Session()
        self.http = session

    @classmethod
    def from_config(cls, config):
        """Client from the ``minimax`` section of config.json."""
        mm = (config or {}).get("minimax") or {}
        if mm.get("provider") != "minimax":
            raise MiniMaxError("MiniMax is not enabled: choose it as voice provider in Setup.")
        return cls(mm.get("api_key") or os.environ.get("MINIMAX_API_KEY", ""),
                   mm.get("region") or DEFAULT_REGION,
                   mm.get("voice_clone_model") or DEFAULT_CLONE_MODEL)

    def _headers(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    def upload_audio(self, path, purpose="voice_clone"):
        """Upload an audio file; returns its integer file_id."""
        if purpose not in UPLOAD_PURPOSES:
            raise MiniMaxError(f"Unknown upload purpose '{purpose}' (use: {', '.join(UPLOAD_PURPOSES)})")
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        if ext not in AUDIO_FORMATS:
            raise MiniMaxError(f"Unsupported audio format '.{ext}' (use: {', '.join(AUDIO_FORMATS)})")
        if os.path.getsize(path) > MAX_UPLOAD_BYTES:
            raise MiniMaxError("The audio file is larger than 20 MB.")
        with open(path, "rb") as f:
            resp = self.http.post(f"{self.base}/v1/files/upload", headers=self._headers(),
                                  data={"purpose": purpose},
                                  files={"file": (os.path.basename(path), f)}, timeout=TIMEOUT)
        data = _check_response(resp)
        file_id = (data.get("file") or {}).get("file_id")
        if file_id is None:
            raise MiniMaxError("MiniMax did not return a file_id")
        return file_id

    def clone_voice(self, file_id, voice_id, preview_text="", prompt_file_id=None, prompt_text="",
                    noise_reduction=False, volume_normalization=False):
        """Clone a voice from an uploaded file. Returns {"voice_id", "demo_audio", ...}."""
        check_voice_id(voice_id)
        body = {
            "file_id": int(file_id),
            "voice_id": voice_id,
            "need_noise_reduction": bool(noise_reduction),
            "need_volume_normalization": bool(volume_normalization),
        }
        if prompt_file_id is not None:
            body["clone_prompt"] = {"prompt_audio": int(prompt_file_id), "prompt_text": prompt_text}
        if preview_text:
            body["text"] = preview_text[:1000]
            body["model"] = self.model
        data = _check_response(self.http.post(f"{self.base}/v1/voice_clone", headers=self._headers(),
                                              json=body, timeout=TIMEOUT))
        return {
            "voice_id": voice_id,
            "model": self.model,
            "demo_audio": data.get("demo_audio") or "",
            "input_sensitive": data.get("input_sensitive"),
        }

    def voice_design(self, prompt, preview_text, voice_id=None):
        """Design a voice from a description. Returns {"voice_id", "trial_audio" (bytes)}."""
        if not prompt or not preview_text:
            raise MiniMaxError("Voice design needs a description and a preview text.")
        body = {"prompt": prompt, "preview_text": preview_text[:500]}
        if voice_id:
            check_voice_id(voice_id)
            body["voice_id"] = voice_id
        data = _check_response(self.http.post(f"{self.base}/v1/voice_design", headers=self._headers(),
                                              json=body, timeout=TIMEOUT))
        audio = b""
        if data.get("trial_audio"):
            try:
                audio = bytes.fromhex(data["trial_audio"])
            except ValueError:
                audio = b""
        return {"voice_id": data.get("voice_id") or voice_id or "", "trial_audio": audio}
