import os
import re
import json
import time
import shutil
import tempfile


# Windows error codes raised by os.replace while another process (the web app
# reading the file, an antivirus scan) has the target open.
_WINERROR_ACCESS_DENIED = 5
_WINERROR_SHARING_VIOLATION = 32


def _is_file_locked_error(e):
    """True for the transient "file in use" failures of os.replace on Windows.

    On Windows these come as PermissionError with errno 13 (EACCES) and the
    Windows code in ``winerror``; the message is in the system language
    ("Accesso negato" on Italian Windows), so it cannot be matched as text.
    """
    return (
        isinstance(e, PermissionError)
        or getattr(e, "winerror", None) in (_WINERROR_ACCESS_DENIED, _WINERROR_SHARING_VIOLATION)
    )


def replace_file(tmp_path, target_path, max_retries=10):
    """os.replace, retried with exponential backoff while Windows reports the target as locked."""
    for attempt in range(max_retries):
        try:
            os.replace(tmp_path, target_path)
            return
        except OSError as e:
            if attempt < max_retries - 1 and _is_file_locked_error(e):
                time.sleep(min(0.05 * (2 ** attempt), 1.0))
                continue
            raise


def publish_file(tmp_path, target_path):
    """Put a finished file in place of the previous version.

    Windows refuses to replace a file that is being played or downloaded, but
    lets it be overwritten: the new version is complete, so copying it is safe.
    """
    try:
        replace_file(tmp_path, target_path, max_retries=4)
    except OSError as e:
        if not _is_file_locked_error(e):
            raise
        shutil.copyfile(tmp_path, target_path)
        os.remove(tmp_path)


def remove_quietly(path):
    """Delete a temporary file, if it is there and nobody is using it."""
    try:
        os.remove(path)
    except OSError:
        pass


def atomic_json_write(data, target_path, max_retries=10):
    """Atomically write JSON data using a temp file and os.replace.

    Retries (about 6 s in all) while Windows reports the target as locked,
    e.g. when the web app is reading it at that moment.
    """
    directory = os.path.dirname(target_path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            # not json.dump: it writes piece by piece, 4 times slower on a whole book
            f.write(json.dumps(data, indent=2, ensure_ascii=False))
        replace_file(tmp_path, target_path, max_retries)
    finally:
        remove_quietly(tmp_path)


def append_log(path, text, max_bytes=5_000_000, backups=2):
    """Append to a log that never takes more than about max_bytes * (backups + 1).

    The answers of the LLM hold the text of the book. A full file becomes
    path.1, the previous path.1 becomes path.2, and the oldest one is dropped.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        if os.path.getsize(path) >= max_bytes:
            for n in range(backups - 1, 0, -1):
                if os.path.exists(f"{path}.{n}"):
                    os.replace(f"{path}.{n}", f"{path}.{n + 1}")
            os.replace(path, f"{path}.1")
    except OSError:
        pass  # no log yet, or open in another program: rotated at a later write
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


def apply_llm_thinking(client, enable_thinking):
    """Turn the model's hidden "thinking" on or off for every chat call of ``client``.

    Reasoning models (Gemma 4, Qwen3, ...) think by default before answering.
    That thinking is returned apart from the answer, can use more tokens than
    the answer itself, and on some passages never ends: the call then hits
    max_tokens with an empty answer. With ``enable_thinking`` False every
    request asks the server to skip it (``chat_template_kwargs``, understood
    by llama.cpp, vLLM, Unsloth Studio, LM Studio). If the server rejects that
    field, the request is sent again without it and the field is not sent
    again for this client.
    """
    if enable_thinking:
        return client
    import openai

    completions = client.chat.completions
    original_create = completions.create
    state = {"supported": True}

    def create(*args, **kwargs):
        if not state["supported"]:
            return original_create(*args, **kwargs)
        extra_body = dict(kwargs.get("extra_body") or {})
        template_kwargs = dict(extra_body.get("chat_template_kwargs") or {})
        template_kwargs.setdefault("enable_thinking", False)
        extra_body["chat_template_kwargs"] = template_kwargs
        try:
            return original_create(*args, **{**kwargs, "extra_body": extra_body})
        except openai.BadRequestError as e:
            state["supported"] = False
            print(f"The LLM server does not accept the option that turns thinking off ({e}); continuing without it.")
            return original_create(*args, **kwargs)

    completions.create = create
    return client


def reasoning_text(message):
    """Return the hidden reasoning a server sent with ``message`` ('' if none)."""
    extra = getattr(message, "model_extra", None) or {}
    return extra.get("reasoning_content") or extra.get("reasoning") or ""


def msg(text, **params):
    """A message the web UI shows translated.

    ``text`` is the English template ("{n} entries"), which is also the key of
    the UI translation catalogs; ``params`` fill its placeholders. Use
    ``msg_text`` to get the English sentence for logs.
    """
    return {"msg": text, "params": params}


def msg_text(m):
    """English text of a message made by ``msg`` (plain strings pass through)."""
    if isinstance(m, dict) and "msg" in m:
        try:
            return m["msg"].format(**(m.get("params") or {}))
        except (KeyError, IndexError, ValueError):
            return m["msg"]
    return "" if m is None else str(m)


def config_path():
    """The settings file: ALEXANDRIA_CONFIG_PATH (Docker keeps it on a volume) or app/config.json."""
    return os.environ.get("ALEXANDRIA_CONFIG_PATH") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "config.json")


def safe_child(root, name):
    """Path of the entry ``name`` directly inside ``root``; ValueError if it would be elsewhere.

    ``name`` comes from a request: separators, drive letters, "." and ".." are
    refused, and so are the names Windows rewrites (".. ", "...", "NUL").
    """
    if not name or not name.strip(" .") or any(c in name for c in "/\\\0") or (os.name == "nt" and ":" in name):
        raise ValueError(f"Invalid name: {name!r}")
    root = os.path.abspath(root)
    path = os.path.abspath(os.path.join(root, name))
    if os.path.dirname(path) != root:
        raise ValueError(f"Invalid name: {name!r}")
    return path


def safe_extract_zip(zf, dest_dir):
    """Extract a zipfile.ZipFile into dest_dir, refusing entries that would land outside it.

    Every member is checked before anything is written: an absolute path, a
    drive letter or a ``..`` that climbs out of dest_dir raises ValueError and
    leaves dest_dir untouched. (zipfile.extractall alone would silently
    rewrite such names; an upload that contains them is rejected instead.)
    """
    root = os.path.realpath(dest_dir)
    for info in zf.infolist():
        name = info.filename
        normalized = name.replace("\\", "/")
        if (not normalized or normalized.startswith("/")
                or (len(normalized) > 1 and normalized[1] == ":")
                or os.path.isabs(name)):
            raise ValueError(f"Unsafe path in ZIP: {name}")
        target = os.path.realpath(os.path.join(root, *normalized.split("/")))
        if os.path.commonpath([root, target]) != root:
            raise ValueError(f"Unsafe path in ZIP: {name}")
    zf.extractall(root)


# Deeper than any script or cast; the entries the LLM writes are 2-3 levels deep.
MAX_JSON_DEPTH = 64
_JSON_STRUCTURE = re.compile(r'"(?:[^"\\]|\\.)*"|[\[{\]}]', re.DOTALL)


def loads_llm_json(text):
    """json.loads for text written by an LLM: absurd nesting is an ordinary JSON error.

    A model stuck in a loop can answer with thousands of "[". json.loads then
    raises RecursionError, which code expecting JSONDecodeError does not catch,
    or (Python 3.14, which allows far deeper nesting) returns a structure that
    breaks whatever walks through it later.
    """
    depth = 0
    for m in _JSON_STRUCTURE.finditer(text):
        c = m.group(0)
        if c in ("[", "{"):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise json.JSONDecodeError("Nested too deeply", text, m.start())
        elif c in ("]", "}"):
            depth = max(0, depth - 1)
    return json.loads(text)
