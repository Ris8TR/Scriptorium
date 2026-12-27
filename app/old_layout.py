"""Moves the files of older installs, which were all in the project folder, to data/ and output/.

Files are only renamed, on the same disk: nothing is copied, overwritten or
deleted. If something is in use the start stops, and the next one goes on from
there: starting anyway would show an empty project.
"""
import glob
import json
import os
import socket
import time

FILES = ("annotated_script.json", "chunks.json", "voice_config.json", "script_chapters.json",
         "script_progress.json", "review_progress.json", "state.json", "voice_assign_cache.json", "m4b_cover.jpg")
FOLDERS = ("voicelines", "scripts", "series", "designed_voices", "clone_voices", "voice_actors", "Voci",
           "persona_refs", "lora_models", "lora_datasets", "builtin_lora", "dataset_builder")
# logs/ may also hold the logs of Pinokio, which are not ours
LOGS = ("crash.log*", "llm_responses.log*", "review_responses.log*")
OUTPUTS = ("cloned_audiobook.mp3", "audiobook.m4b", "audacity_export.zip")


def _moves(root):
    """Every (old path, new path); the paths of the uploaded book come after the uploads."""
    data = os.path.join(root, "data")
    yield os.path.join(root, "app", "uploads"), os.path.join(data, "uploads")
    yield os.path.join(root, "app", "config.json"), os.path.join(data, "config.json")
    # Places used by the old docker-compose.yml
    yield os.path.join(data, "config", "config.json"), os.path.join(data, "config.json")
    yield os.path.join(data, "output"), os.path.join(data, "voicelines")
    for name in FOLDERS + FILES:
        yield os.path.join(root, name), os.path.join(data, name)
    for old in sorted(glob.glob(os.path.join(glob.escape(root), "chunks.json.corrupt-*"))):
        yield old, os.path.join(data, os.path.basename(old))
    for pattern in LOGS:
        for old in sorted(glob.glob(os.path.join(glob.escape(root), "logs", pattern))):
            yield old, os.path.join(data, "logs", os.path.basename(old))
    for name in OUTPUTS:
        old = os.path.join(root, name)
        if os.path.exists(old):
            day = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(old)))
            yield old, os.path.join(root, "output", f"audiobook_{day}{os.path.splitext(name)[1]}")


def _is_free(path):
    """Nothing there, or an empty folder (removed: the old one takes its place)."""
    if os.path.isdir(path) and not os.listdir(path):
        os.rmdir(path)
    return not os.path.lexists(path)


def _rename(old, new):
    os.makedirs(os.path.dirname(new), exist_ok=True)
    for attempt in range(5):
        try:
            os.rename(old, new)
            return
        except OSError as e:
            if attempt == 4:
                raise SystemExit(
                    f"\n[ERROR] Could not move {old}\n        to {new}: {e}\n"
                    "Close the programs that are using the files of this folder and start Scriptorium again: "
                    "it goes on from here, nothing was lost.") from e
            time.sleep(0.5)


def _update_paths(path, old_folder, new_folder):
    """The uploaded book is remembered with its absolute path."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    changed = False
    for key, value in data.items() if isinstance(data, dict) else ():
        if isinstance(value, str) and os.path.normcase(value).startswith(os.path.normcase(old_folder + os.sep)):
            data[key] = new_folder + value[len(old_folder):]
            changed = True
    if changed:
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(temp, path)


def _server_running(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _remove_empty_folders(root):
    for name in FOLDERS + ("preparer_output", "logs", os.path.join("app", "uploads")):
        try:
            os.rmdir(os.path.join(root, name))  # refuses a folder that holds something
        except OSError:
            pass


def migrate(root, port):
    """Move what is still in the old places; returns the (old, new) pairs moved."""
    todo = [(old, new) for old, new in _moves(root)
            if os.path.exists(old) and not (os.path.isdir(old) and not os.listdir(old))]
    if not todo:
        _remove_empty_folders(root)
        return []
    if _server_running(port):
        raise SystemExit(f"\n[ERROR] Scriptorium is already running on port {port}: close it, then start it again.")
    print("Moving your files to data/ and the audiobooks to output/ (only once, nothing is deleted)...")
    old_uploads, new_uploads = os.path.join(root, "app", "uploads"), os.path.join(root, "data", "uploads")
    moved = []
    for old, new in todo:
        if not _is_free(new):
            print(f"  Left where it is, because {new} already exists: {old}")
            continue
        if os.path.basename(old) in ("state.json", "script_progress.json"):
            _update_paths(old, old_uploads, new_uploads)
        _rename(old, new)
        moved.append((old, new))
        print(f"  {os.path.relpath(old, root)} -> {os.path.relpath(new, root)}")
    _remove_empty_folders(root)
    return moved
