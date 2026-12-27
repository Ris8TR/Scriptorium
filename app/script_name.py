"""Name of the open script, which the audiobook files take.

It is kept in state.json: set when a script is saved, loaded or generated.
Uploading another book does not change it until its script is generated.
"""
import json
import os
from utils import atomic_json_write


def _state(data_dir):
    try:
        with open(os.path.join(data_dir, "state.json"), "r", encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def of_book(path):
    """"book" for uploads/book.txt and for uploads/book.selection.txt."""
    return os.path.splitext(os.path.basename(path or ""))[0].removesuffix(".selection")


def remember(data_dir, name):
    state = _state(data_dir)
    if state.get("script_name") != name:
        state["script_name"] = name
        atomic_json_write(state, os.path.join(data_dir, "state.json"))


def current(data_dir):
    return _state(data_dir).get("script_name") or None
