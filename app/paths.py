"""Where everything is: the program in app/, the user's files in data/, the finished audiobooks in output/.

Voices, lines and adapters are saved with paths relative to DATA_DIR
("voicelines/...", "voice_actors/...").
"""
import os
import re
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(APP_DIR)
DATA_DIR = os.path.join(PROJECT_DIR, "data")
OUTPUT_DIR = os.path.join(PROJECT_DIR, "output")

DEFAULT_OUTPUT_NAME = "audiobook"


def new_output(name, extension):
    """output/<name of the script>_<today>.<extension>; the same book on the same day is replaced."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "")[:100].strip(" .")
    return os.path.join(OUTPUT_DIR, f"{clean or DEFAULT_OUTPUT_NAME}_{time.strftime('%Y-%m-%d')}{extension}")


def temp_output(path):
    """Unfinished version of an output, beside it so that it can be renamed."""
    base, extension = os.path.splitext(path)
    return f"{base}.tmp{extension}"


def latest_output(extension):
    """The last finished file with this extension in output/, or None."""
    try:
        with os.scandir(OUTPUT_DIR) as entries:
            found = [e for e in entries
                     if e.name.lower().endswith(extension) and not e.name.lower().endswith(".tmp" + extension)]
            return max(found, key=lambda e: e.stat().st_mtime).path if found else None
    except FileNotFoundError:
        return None
