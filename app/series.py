"""Book series: several saved scripts that share one cast of voices.

A series lives in ``series/<id>.json``::

    {
      "name": "The Moon Saga",
      "books": ["moon_1", "moon_2"],        # saved scripts (scripts/<name>.json), in reading order
      "voice_config": {"ETHAN": {...}, ...} # the voices of the whole series
    }

The voices are edited on the cast of the whole series: ``open_cast`` puts the
scripts of every book, one after the other, in annotated_script.json and the
series voices in voice_config.json, so the Voices tab (personas, voice actors,
automatic casting) works on every character at once. The working files of the
book that was open are moved aside to ``series/_working_backup/`` and put back
by ``close_cast``. ``save_cast`` stores the voices in the series and copies
them into every book (scripts/<book>.voice_config.json), so the same character
keeps the same voice from one book to the next.
"""
import hashlib
import json
import os
import re
import shutil
import time

import audio_chapters
from speakers import normalize_entries, normalize_voices, normalize_working_files
from utils import atomic_json_write

ACTIVE_FILE = "_active.json"
BACKUP_DIR = "_working_backup"
# Working files of the open book, moved aside while the series cast is open
WORKING_FILES = ("annotated_script.json", "voice_config.json", "chunks.json", audio_chapters.SIDECAR_NAME)


class SeriesError(Exception):
    """A request that cannot be satisfied; the message is shown to the user."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def series_id(name):
    """File-safe id of a series name ("The Moon Saga" -> "the_moon_saga")."""
    sid = re.sub(r"[^\w\- ]", "", name or "").strip()
    return re.sub(r"\s+", "_", sid).lower()


def _valid_id(sid):
    return bool(sid) and not sid.startswith("_") and re.fullmatch(r"[\w\-]+", sid) is not None


def _read_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError, OSError):
        return default


class SeriesStore:
    def __init__(self, root_dir, scripts_dir):
        self.root = root_dir
        self.dir = os.path.join(root_dir, "series")
        self.scripts_dir = scripts_dir
        os.makedirs(self.dir, exist_ok=True)

    # ── Paths ────────────────────────────────────────────────────────────

    def _path(self, sid):
        if not _valid_id(sid):
            raise SeriesError("Invalid series name.")
        return os.path.join(self.dir, f"{sid}.json")

    def _book_script(self, book):
        return os.path.join(self.scripts_dir, f"{book}.json")

    def _book_voices(self, book):
        return os.path.join(self.scripts_dir, f"{book}.voice_config.json")

    def _working(self, name):
        return os.path.join(self.root, name)

    # ── Series files ─────────────────────────────────────────────────────

    def list(self):
        out = []
        for f in sorted(os.listdir(self.dir)):
            sid = f[:-5]
            if f.endswith(".json") and _valid_id(sid):
                data = _read_json(os.path.join(self.dir, f), None)
                if isinstance(data, dict):
                    out.append(self._summary(sid, data))
        return out

    def get(self, sid):
        path = self._path(sid)
        data = _read_json(path, None)
        if not isinstance(data, dict):
            raise SeriesError("Series not found.", 404)
        data.setdefault("name", sid)
        data.setdefault("books", [])
        data["voice_config"] = normalize_voices(data.get("voice_config"))
        return data

    def _save(self, sid, data):
        data["updated"] = time.time()
        atomic_json_write(data, self._path(sid))

    def _summary(self, sid, data):
        books = data.get("books") or []
        return {
            "id": sid,
            "name": data.get("name") or sid,
            "books": books,
            "missing_books": [b for b in books if not os.path.exists(self._book_script(b))],
            "voices": len(data.get("voice_config") or {}),
            "updated": data.get("updated", 0),
        }

    def create(self, name):
        sid = series_id(name)
        if not _valid_id(sid):
            raise SeriesError("Invalid series name.")
        if os.path.exists(self._path(sid)):
            raise SeriesError(f"A series called '{name}' already exists.")
        self._save(sid, {"name": name.strip(), "books": [], "voice_config": {}})
        return sid

    def delete(self, sid):
        if (self.active() or {}).get("series") == sid:
            raise SeriesError("Close the cast of this series before deleting it.")
        path = self._path(sid)
        if not os.path.exists(path):
            raise SeriesError("Series not found.", 404)
        os.remove(path)

    def set_books(self, sid, books):
        """Set the books of a series, in reading order.

        Characters already voiced in the series keep their voice; the voices of
        a newly added book are imported for the characters the series does not
        have yet, so a series made from books that already have voices starts
        from those (the earlier books win).
        """
        data = self.get(sid)
        clean = []
        for b in books:
            if not b or b in clean:
                continue
            if not re.fullmatch(r"[\w\- ]+", b) or not os.path.exists(self._book_script(b)):
                raise SeriesError(f"Saved script '{b}' not found.", 404)
            clean.append(b)
        added = [b for b in clean if b not in data["books"]]
        data["books"] = clean
        vc = data["voice_config"]
        for b in clean:
            if b not in added:
                continue
            for speaker, entry in normalize_voices(_read_json(self._book_voices(b), {})).items():
                if speaker not in vc and isinstance(entry, dict):
                    vc[speaker] = entry
        self._save(sid, data)
        return self._summary(sid, data)

    # ── Cast of the whole series ─────────────────────────────────────────

    def _book_entries(self, book):
        entries = _read_json(self._book_script(book), [])
        if not isinstance(entries, list):
            return []
        normalize_entries(entries)
        return entries

    def cast(self, sid):
        """Every character of the series with its lines per book and its voice."""
        data = self.get(sid)
        vc = data["voice_config"]
        chars = {}
        for book in data["books"]:
            for e in self._book_entries(book):
                speaker = (e.get("speaker") or e.get("type") or "").strip()
                if not speaker:
                    continue
                c = chars.setdefault(speaker, {"name": speaker, "lines": {}, "total": 0})
                c["lines"][book] = c["lines"].get(book, 0) + 1
                c["total"] += 1
        out = []
        for c in sorted(chars.values(), key=lambda c: (-c["total"], c["name"])):
            entry = vc.get(c["name"])
            c["voice"] = entry
            c["alias_of"] = (entry or {}).get("alias_of")
            out.append(c)
        open_book, audio_lines = self.open_book(data["books"])
        return {"series": self._summary(sid, data), "characters": out,
                "open_book": open_book, "audio_lines": audio_lines}

    def open_book(self, books):
        """(the book in the Editor, if it is one of these; its lines with audio).

        Opening another book replaces the chunks, and with them the audio of
        this one: the page tells what would be lost.
        """
        if self.active():
            return None, 0
        chunks = _read_json(self._working("chunks.json"), [])
        audio = sum(1 for c in chunks if isinstance(c, dict) and c.get("audio_path"))
        return self.book_of_working_script(books), audio

    def active(self):
        """{"series": id, "name": ..., "opened": ts} while a series cast is open, else None."""
        data = _read_json(os.path.join(self.dir, ACTIVE_FILE), None)
        return data if isinstance(data, dict) and data.get("series") else None

    def open_cast(self, sid):
        """Put the whole series in the working files to edit its voices."""
        if self.active():
            raise SeriesError("The cast of a series is already open: save or close it first.")
        data = self.get(sid)
        if not data["books"]:
            raise SeriesError("Add at least one book to the series first.")
        missing = [b for b in data["books"] if not os.path.exists(self._book_script(b))]
        if missing:
            raise SeriesError("Saved scripts not found: " + ", ".join(missing), 404)

        backup = os.path.join(self.dir, BACKUP_DIR)
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        os.makedirs(backup)
        for name in WORKING_FILES:
            src = self._working(name)
            if os.path.exists(src):
                shutil.move(src, os.path.join(backup, name))

        combined = []
        for book in data["books"]:
            combined.extend(self._book_entries(book))
        atomic_json_write(combined, self._working("annotated_script.json"))
        atomic_json_write(data["voice_config"], self._working("voice_config.json"))
        atomic_json_write({"series": sid, "name": data["name"], "opened": time.time()},
                          os.path.join(self.dir, ACTIVE_FILE))
        return {"lines": len(combined), "books": len(data["books"])}

    def save_cast(self):
        """Store the voices of the open cast in the series and in every book."""
        act = self.active()
        if not act:
            raise SeriesError("No series cast is open.")
        sid = act["series"]
        data = self.get(sid)
        voices = normalize_voices(_read_json(self._working("voice_config.json"), {}))
        data["voice_config"] = voices
        self._save(sid, data)
        updated = [b for b in data["books"] if self.apply_to_book(b, voices)]
        return {"series": sid, "voices": len(voices), "books": updated}

    def apply_to_book(self, book, voices):
        """Merge the series voices into a book's saved voice config (series wins)."""
        if not os.path.exists(self._book_script(book)):
            return False
        current = normalize_voices(_read_json(self._book_voices(book), {}))
        current.update(voices)
        atomic_json_write(current, self._book_voices(book))
        return True

    def close_cast(self):
        """Put back the working files of the book that was open before the cast."""
        act = self.active()
        if not act:
            raise SeriesError("No series cast is open.")
        backup = os.path.join(self.dir, BACKUP_DIR)
        for name in WORKING_FILES:
            target = self._working(name)
            if os.path.exists(target):
                os.remove(target)
            saved = os.path.join(backup, name)
            if os.path.exists(saved):
                shutil.move(saved, target)
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        os.remove(os.path.join(self.dir, ACTIVE_FILE))
        normalize_working_files(self.root)

        # If the restored script is one of the books of the series, it gets the
        # series voices too, as if it had been loaded from the series.
        restored = None
        try:
            data = self.get(act["series"])
            book = self.book_of_working_script(data["books"])
            if book:
                voices_path = self._working("voice_config.json")
                current = _read_json(voices_path, {})
                if not isinstance(current, dict):
                    current = {}
                current.update(data["voice_config"])
                atomic_json_write(current, voices_path)
                restored = book
        except SeriesError:
            pass
        return {"series": act["series"], "book_updated": restored}

    def book_of_working_script(self, books):
        """The book whose saved script is annotated_script.json, if any (names in capitals aside)."""
        path = self._working("annotated_script.json")
        if not os.path.exists(path):
            return None
        digest = _file_hash(path)
        books = [b for b in books if os.path.exists(self._book_script(b))]
        for b in books:
            if _file_hash(self._book_script(b)) == digest:
                return b
        working = _read_json(path, None)
        for b in books:
            saved = _read_json(self._book_script(b), None)
            if normalize_entries(saved) and saved == working:
                return b
        return None

    def load_book(self, sid, book):
        """Make a book of the series the working script, with the series voices."""
        if self.active():
            raise SeriesError("Close the series cast before loading a book.")
        data = self.get(sid)
        if book not in data["books"]:
            raise SeriesError(f"'{book}' is not a book of this series.", 404)
        if not os.path.exists(self._book_script(book)):
            raise SeriesError(f"Saved script '{book}' not found.", 404)
        voices = normalize_voices(_read_json(self._book_voices(book), {}))
        voices.update(data["voice_config"])
        shutil.copy2(self._book_script(book), self._working("annotated_script.json"))
        atomic_json_write(voices, self._working("voice_config.json"))
        normalize_working_files(self.root)
        audio_chapters.replace_file(os.path.join(self.scripts_dir, book + audio_chapters.COMPANION_SUFFIX),
                                    self._working(audio_chapters.SIDECAR_NAME))
        chunks = self._working("chunks.json")
        if os.path.exists(chunks):
            os.remove(chunks)
        return {"book": book}


def _file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
