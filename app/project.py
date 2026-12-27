import os
import json
import shutil
import subprocess
import threading
import zipfile
import re
import time
import uuid
import wave
import logging
import audio_chapters
import languages
from speakers import speaker_name
from utils import atomic_json_write, publish_file, remove_quietly
from tts import (
    TTSEngine,
    combine_audio_with_pauses,
    compute_timeline,
    sanitize_filename,
    DEFAULT_PAUSE_MS,
    SAME_SPEAKER_PAUSE_MS
)
from pydub import AudioSegment

# Without an explicit bitrate ffmpeg encodes 24 kHz mono MP3 at only 32 kbps,
# which makes the voice muffled and smears consonants. 160k (the MP3 maximum at
# 24 kHz) keeps the single
# voicelines (re-encoded again by the merge) close to the original WAV.
VOICELINE_MP3_BITRATE = "160k"  # MP3 maximum at 24 kHz (MPEG-2)
AUDIOBOOK_MP3_BITRATE = "128k"

MAX_CHUNK_CHARS = 500

LINE_CHANGED = "The line was edited during the generation: generate it again"


def _voiceline_name(index, speaker):
    """New file name for the audio of a line, never used before.

    Lines are renumbered when one is inserted or deleted: a name made only of
    number and speaker would overwrite the audio of another line.
    """
    return f"voiceline_{index + 1:04d}_{sanitize_filename(speaker)}_{uuid.uuid4().hex[:8]}"


def _spoken(chunk):
    """What the audio of a line depends on, to notice edits made while it is generated."""
    return (chunk.get("text", ""), chunk.get("instruct", "") or "", chunk.get("speaker", ""))

def get_speaker(entry):
    """Get speaker from entry, checking both 'speaker' and 'type' fields."""
    return speaker_name(entry.get("speaker") or entry.get("type"))


def _is_structural_text(text):
    """Check if text is a title, chapter heading, dedication, or other structural fragment."""
    stripped = text.strip()
    if not stripped:
        return True
    # Very short and not a full sentence (no sentence-ending punctuation)
    if len(stripped) < 80 and not stripped[-1] in '.!?':
        return True
    return False


def _make_chunk(speaker, text, instruct, pause_after=None, chapter=None):
    """Build a chunk dict, omitting pause_after and chapter when None for clean JSON."""
    chunk = {"speaker": speaker, "text": text, "instruct": instruct}
    if pause_after is not None:
        chunk["pause_after"] = pause_after
    if chapter is not None:
        chunk["chapter"] = chapter
    return chunk


def group_into_chunks(script_entries, max_chars=MAX_CHUNK_CHARS):
    """Group consecutive entries by same speaker into chunks up to max_chars.

    Entries of different chapters ("chapter" key, see audio_chapters.py) are never joined.
    """
    if not script_entries:
        return []

    chunks = []
    current_speaker = get_speaker(script_entries[0])
    current_text = script_entries[0].get("text", "")
    current_instruct = script_entries[0].get("instruct", "")
    current_pause_after = script_entries[0].get("pause_after")
    current_chapter = script_entries[0].get("chapter")

    for entry in script_entries[1:]:
        speaker = get_speaker(entry)
        text = entry.get("text", "")
        instruct = entry.get("instruct", "")
        chapter = entry.get("chapter")

        # Don't merge structural text (titles, chapter headings, dedications)
        if (speaker == current_speaker and instruct == current_instruct and chapter == current_chapter
                and not _is_structural_text(current_text)
                and not _is_structural_text(text)):
            combined = current_text + " " + text
            if len(combined) <= max_chars:
                current_text = combined
                # Last merged entry's pause_after wins
                current_pause_after = entry.get("pause_after", current_pause_after)
            else:
                chunks.append(_make_chunk(current_speaker, current_text, current_instruct, current_pause_after,
                                      current_chapter))
                current_text = text
                current_instruct = instruct
                current_pause_after = entry.get("pause_after")
        else:
            chunks.append(_make_chunk(current_speaker, current_text, current_instruct, current_pause_after,
                                      current_chapter))
            current_speaker = speaker
            current_text = text
            current_instruct = instruct
            current_pause_after = entry.get("pause_after")
            current_chapter = chapter

    # Don't forget the last chunk
    chunks.append(_make_chunk(current_speaker, current_text, current_instruct, current_pause_after,
                                      current_chapter))

    return chunks

logger = logging.getLogger(__name__)

class ProjectManager:
    def __init__(self, root_dir):
        self.root_dir = root_dir
        self.script_path = os.path.join(root_dir, "annotated_script.json")
        self.chunks_path = os.path.join(root_dir, "chunks.json")
        self.voicelines_dir = os.path.join(root_dir, "voicelines")
        self.voice_config_path = os.path.join(root_dir, "voice_config.json")
        self.config_path = os.environ.get("ALEXANDRIA_CONFIG_PATH") or os.path.join(root_dir, "app", "config.json")

        # Ensure voicelines dir exists
        os.makedirs(self.voicelines_dir, exist_ok=True)

        self.engine = None
        self._chunks_lock = threading.Lock()  # Thread-safe file writes
        self._engine_lock = threading.Lock()
        self._audio_readers = 0  # merges and exports that are reading the voicelines
        self._no_chapters_key = None  # chunks already checked and found without chapters

    def get_engine(self):
        with self._engine_lock:  # previews and generations may ask for it together
            if self.engine is None:
                self.engine = self._create_engine()
            return self.engine

    def _create_engine(self):
        # Load config
        config = {}
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    config = json.load(f)
            except Exception:
                pass

        try:
            engine = TTSEngine(config)
            print(f"TTS engine initialized (mode={engine.mode})")
            return engine
        except Exception as e:
            print(f"Failed to initialize TTS engine: {e}")
            return None

    def _load_tts_config(self):
        """Load TTS config section from config.json for pause defaults."""
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return json.load(f).get("tts", {})
        except Exception:
            return {}

    def load_chunks(self):
        if os.path.exists(self.chunks_path):
            try:
                with open(self.chunks_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except ValueError:
                chunks = self._set_aside_corrupted_chunks()
                if chunks is not None:
                    return chunks

        # If no chunks (or corrupted), generate from script
        if os.path.exists(self.script_path):
            try:
                with open(self.script_path, "r", encoding="utf-8") as f:
                    script = json.load(f)
            except (json.JSONDecodeError, ValueError) as e:
                print(f"WARNING: annotated_script.json is also corrupted ({e}). Starting with empty chunks.")
                return []

            chapters = None if self._series_open() else self._find_chapters([e.get("text", "") for e in script])
            if chapters:
                script = [dict(e, chapter=ch) for e, ch in zip(script, chapters)]
            chunks = group_into_chunks(script)

            # Initialize chunk status
            for i, chunk in enumerate(chunks):
                chunk["id"] = i
                chunk["status"] = "pending" # pending, generating, done, error
                chunk["audio_path"] = None

            self.save_chunks(chunks)
            return chunks

        return []

    def _set_aside_corrupted_chunks(self):
        """Rename an unreadable chunks.json (it holds the edits and the audio of every line).

        Returns the chunks if another thread has replaced the file meanwhile, else None.
        """
        with self._chunks_lock:
            try:
                with open(self.chunks_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except FileNotFoundError:
                return None
            except ValueError as e:
                aside = f"{self.chunks_path}.corrupt-{time.time_ns()}"
                os.replace(self.chunks_path, aside)
                logger.warning(f"chunks.json is corrupted ({e}): kept as {os.path.basename(aside)}, "
                               "starting again from the script")
                return None

    def _series_open(self):
        """While the cast of a series is open the script holds several books: no chapters."""
        return os.path.exists(os.path.join(self.root_dir, "series", "_active.json"))

    def _find_chapters(self, texts):
        """Chapter index of every text, or None. A failure here must never block the audio."""
        try:
            return audio_chapters.assign(self.root_dir, texts)
        except Exception as e:
            logger.warning(f"Could not find the chapters of the script: {e}")
            return None

    def _chapters_key(self):
        """Changes when the chunks or the sources of the chapters change."""
        key = []
        for name in ("chunks.json", "state.json", audio_chapters.SIDECAR_NAME):
            try:
                st = os.stat(os.path.join(self.root_dir, name))
                key.append((st.st_mtime_ns, st.st_size))
            except OSError:
                key.append(None)
        return tuple(key)

    def ensure_chapters(self):
        """Give a chapter to the chunks that have none (e.g. audio made by older versions).

        Only the "chapter" field changes: texts, status and audio stay as they are.
        Returns the chunks.
        """
        chunks = self.load_chunks()
        if not chunks or self._series_open():
            return chunks
        known = audio_chapters.titles(self.root_dir)
        if known and all(c.get("chapter") in known for c in chunks):
            return chunks
        if self._no_chapters_key == self._chapters_key():
            return chunks
        found = self._find_chapters([c.get("text", "") for c in chunks])
        if not found:
            self._no_chapters_key = self._chapters_key()
            return chunks
        with self._chunks_lock:
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                current = json.load(f)
            # the lines may have changed meanwhile (edits, generation): write only if they match
            if len(current) == len(found):
                for chunk, chapter in zip(current, found):
                    chunk["chapter"] = chapter
                atomic_json_write(current, self.chunks_path)
            return current

    def chapter_summary(self):
        """Chapters of the working script with the progress of their audio."""
        chunks = self.ensure_chapters()
        titles = audio_chapters.titles(self.root_dir)
        out = {}
        for c in chunks:
            ch = c.get("chapter")
            if ch is None or ch not in titles:
                continue
            row = out.setdefault(ch, {"index": ch, "title": titles[ch], "first": c["id"],
                                      "total": 0, "done": 0, "error": 0, "chars": 0})
            if not (c.get("text") or "").strip():
                continue
            row["total"] += 1
            row["chars"] += len(c["text"])
            if c.get("status") in ("done", "error"):
                row[c["status"]] += 1
        return sorted(out.values(), key=lambda r: r["first"])

    def _resolve_alias(self, speaker, voice_config):
        """Resolve speaker aliases by following `alias_of` chain in voice_config.

        Prevent infinite loops by limiting chain length.
        Returns the canonical speaker name (string).
        """
        if not speaker:
            return speaker
        name = speaker
        seen = set()
        for _ in range(8):
            if name in seen:
                logger.warning(f"Alias cycle detected for speaker '{speaker}': chain visited {seen}")
                break
            seen.add(name)
            entry = voice_config.get(name, {})
            alias = entry.get('alias_of') or entry.get('alias')
            if not alias:
                break
            # If alias is empty or same, stop
            if not isinstance(alias, str) or alias.strip() == '' or alias == name:
                break
            # Continue resolution
            name = alias
        return name

    def save_chunks(self, chunks):
        with self._chunks_lock:
            atomic_json_write(chunks, self.chunks_path)

    def _modify_chunks(self, change):
        """Run change(chunks) on the current chunks and save them, all under the lock.

        Returns the chunks, or None when there are none. Loading, changing and
        saving separately would drop what other threads wrote in between.
        The file holds the whole book: when change() returns False it is not
        written again.
        """
        with self._chunks_lock:
            if not os.path.exists(self.chunks_path):
                return None
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                chunks = json.load(f)
            if change(chunks) is not False:
                atomic_json_write(chunks, self.chunks_path)
            return chunks

    def reset_generating(self, indices=None):
        """Put lines left "generating" back to "pending" (all, or only indices); returns how many."""
        wanted = None if indices is None else set(indices)
        reset = []

        def change(chunks):
            for i, chunk in enumerate(chunks):
                if chunk.get("status") == "generating" and (wanted is None or i in wanted):
                    chunk["status"] = "pending"
                    reset.append(i)
            return bool(reset)

        self._modify_chunks(change)
        return len(reset)

    def _store_audio(self, audio, sent):
        """Attach new audio files to their lines: {index: path}, sent {index: _spoken() when started}.

        A line edited meanwhile stays "pending" and the new file is discarded.
        Returns the indices that were stored.
        """
        stored, unused = [], []

        def change(chunks):
            for idx, path in audio.items():
                if idx < len(chunks) and _spoken(chunks[idx]) == sent[idx]:
                    old = chunks[idx].get("audio_path")
                    chunks[idx].update(status="done", audio_path=path)
                    stored.append(idx)
                    if old:
                        unused.append(old)
                else:
                    if idx < len(chunks) and chunks[idx].get("status") == "generating":
                        chunks[idx]["status"] = "pending"
                    unused.append(path)
            in_use = {c.get("audio_path") for c in chunks}
            unused[:] = [path for path in unused if path not in in_use]

        if self._modify_chunks(change) is None:
            unused = list(audio.values())
        for path in unused:
            self._delete_voiceline(path)
        return stored

    def _delete_voiceline(self, path):
        """Delete the replaced audio of a line.

        The file is left there while it is being played (Windows) or while a
        merge or an export may still have to read it.
        """
        if self._audio_readers:
            return
        full = os.path.abspath(os.path.join(self.root_dir, path))
        if os.path.dirname(full) != os.path.abspath(self.voicelines_dir):
            return
        try:
            os.remove(full)
        except OSError:
            pass

    def _update_chunk_fields(self, index, **fields):
        """Atomically update fields on a single chunk (thread-safe read-modify-write).

        Unlike load_chunks() + modify + save_chunks(), this holds the lock for the
        entire read-modify-write cycle, preventing concurrent threads from
        overwriting each other's updates.
        """
        with self._chunks_lock:
            if not os.path.exists(self.chunks_path):
                return None
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                chunks = json.load(f)
            if not (0 <= index < len(chunks)):
                return None
            chunks[index].update(fields)
            atomic_json_write(chunks, self.chunks_path)
            return chunks[index]

    def insert_chunk(self, after_index):
        """Insert an empty chunk after the given index. Returns the new chunk list."""
        with self._chunks_lock:
            if not os.path.exists(self.chunks_path):
                return None
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                chunks = json.load(f)
            if not (0 <= after_index < len(chunks)):
                return None

            # Copy speaker from the row we're splitting from
            source = chunks[after_index]
            new_chunk = {
                "id": after_index + 1,
                "speaker": source.get("speaker", "NARRATOR"),
                "text": "",
                "instruct": "",
                "status": "pending",
                "audio_path": None
            }
            if source.get("chapter") is not None:
                new_chunk["chapter"] = source["chapter"]
            chunks.insert(after_index + 1, new_chunk)

            # Re-number all IDs
            for i, chunk in enumerate(chunks):
                chunk["id"] = i

            atomic_json_write(chunks, self.chunks_path)
            return chunks

    def delete_chunk(self, index):
        """Delete a chunk at the given index. Returns (deleted_chunk, updated_chunks) or None."""
        with self._chunks_lock:
            if not os.path.exists(self.chunks_path):
                return None
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                chunks = json.load(f)
            if not (0 <= index < len(chunks)):
                return None
            if len(chunks) <= 1:
                return None  # don't allow deleting the last chunk

            deleted = chunks.pop(index)

            # Re-number all IDs
            for i, chunk in enumerate(chunks):
                chunk["id"] = i

            atomic_json_write(chunks, self.chunks_path)
            return deleted, chunks

    def restore_chunk(self, at_index, chunk_data):
        """Re-insert a chunk at a specific index. Returns the updated chunk list."""
        with self._chunks_lock:
            if not os.path.exists(self.chunks_path):
                return None
            with open(self.chunks_path, "r", encoding="utf-8") as f:
                chunks = json.load(f)

            at_index = max(0, min(at_index, len(chunks)))
            chunks.insert(at_index, chunk_data)

            # Re-number all IDs
            for i, chunk in enumerate(chunks):
                chunk["id"] = i

            atomic_json_write(chunks, self.chunks_path)
            return chunks

    def update_chunk(self, index, data):
        self.load_chunks()  # creates chunks.json from the script when it is missing
        updated = []

        def change(chunks):
            if not (0 <= index < len(chunks)):
                return False
            chunk = chunks[index]
            for key in ("text", "instruct", "speaker"):
                if key in data:
                    chunk[key] = speaker_name(data[key]) if key == "speaker" else data[key]

            # pause_after: set or clear (None removes the key)
            if "pause_after" in data:
                if data["pause_after"] is not None:
                    chunk["pause_after"] = max(0, int(data["pause_after"]))
                else:
                    chunk.pop("pause_after", None)

            # If text/instruct/speaker changed, reset status (but keep old audio until regen)
            if "text" in data or "instruct" in data or "speaker" in data:
                chunk["status"] = "pending"
            updated.append(chunk)
            return True

        self._modify_chunks(change)
        return updated[0] if updated else None

    def generate_chunk_audio(self, index):
        chunks = self.load_chunks()
        if not (0 <= index < len(chunks)):
            return False, "Invalid chunk index"

        chunk = self._update_chunk_fields(index, status="generating")
        if chunk is None:
            return False, "Invalid chunk index"

        try:
            engine = self.get_engine()
            if not engine:
                self._update_chunk_fields(index, status="error")
                return False, "TTS engine not initialized"

            # Load voice config
            voice_config = {}
            if os.path.exists(self.voice_config_path):
                with open(self.voice_config_path, "r", encoding="utf-8") as f:
                    voice_config = json.load(f)

            speaker = chunk["speaker"]
            # Resolve aliases to canonical speaker used for TTS
            canonical_speaker = self._resolve_alias(speaker, voice_config)
            if canonical_speaker != speaker:
                print(f"Resolving alias: '{speaker}' -> '{canonical_speaker}'")
            speaker_to_use = canonical_speaker
            text = chunk["text"]
            instruct = chunk.get("instruct", "")

            print(f"Generating chunk {index}: speaker={speaker}, instruct='{instruct}', text='{text[:50]}...'")

            # Generate to temp file (unique per chunk for parallel processing)
            temp_path = os.path.join(self.root_dir, f"temp_chunk_{index}.wav")

            # Pass canonical speaker to the TTS engine so it uses the aliased config
            success = engine.generate_voice(text, instruct, speaker_to_use, voice_config, temp_path)

            if success:
                # Check file size
                if not os.path.exists(temp_path) or os.path.getsize(temp_path) == 0:
                     self._update_chunk_fields(index, status="error")
                     return False, "Generated audio file is missing or empty"

                print(f"Generated WAV size: {os.path.getsize(temp_path)} bytes")

                # Try to convert to mp3, fallback to wav if ffmpeg missing
                filename_base = _voiceline_name(index, speaker_to_use)
                audio_path = None

                try:
                    segment = AudioSegment.from_wav(temp_path)

                    if len(segment) == 0:
                         self._update_chunk_fields(index, status="error")
                         return False, "Generated audio has 0 duration"

                    mp3_filename = f"{filename_base}.mp3"
                    mp3_filepath = os.path.join(self.voicelines_dir, mp3_filename)

                    # This might fail if ffmpeg is missing or lacks MP3 encoder
                    segment.export(mp3_filepath, format="mp3", bitrate=VOICELINE_MP3_BITRATE)

                    # Validate: conda ffmpeg often lacks libmp3lame, producing
                    # a tiny (~428 byte) header-only file without raising an error
                    mp3_size = os.path.getsize(mp3_filepath) if os.path.exists(mp3_filepath) else 0
                    if mp3_size < 1024:
                        print(f"MP3 export produced invalid file ({mp3_size} bytes) — ffmpeg likely lacks MP3 encoder (libmp3lame). Falling back to WAV.")
                        os.remove(mp3_filepath)
                        raise RuntimeError("MP3 export produced invalid file")

                    audio_path = f"voicelines/{mp3_filename}"

                except Exception as e:
                    if "invalid file" not in str(e).lower():
                        print(f"MP3 conversion failed (ffmpeg missing?): {e}")
                    # Fallback: copy WAV
                    wav_filename = f"{filename_base}.wav"
                    wav_filepath = os.path.join(self.voicelines_dir, wav_filename)
                    shutil.copy(temp_path, wav_filepath)

                    audio_path = f"voicelines/{wav_filename}"

                stored = self._store_audio({index: audio_path}, {index: _spoken(chunk)})

                # Cleanup with retry (may be locked by pydub/ffmpeg on Windows)
                if os.path.exists(temp_path):
                    for attempt in range(3):
                        try:
                            os.remove(temp_path)
                            break
                        except OSError:
                            if attempt < 2:
                                time.sleep(0.1 * (attempt + 1))
                            else:
                                print(f"Warning: Could not delete temp file {temp_path}")

                if not stored:
                    return False, LINE_CHANGED
                return True, audio_path
            else:
                self._update_chunk_fields(index, status="error")
                return False, "Generation failed"

        except Exception as e:
            try:
                self._update_chunk_fields(index, status="error")
            except Exception as update_err:
                print(f"Warning: Failed to update chunk {index} status to error: {update_err}")
            return False, str(e)

    def _load_pause_defaults(self):
        """Return (pause_between_speakers_ms, pause_same_speaker_ms) from config."""
        tts_cfg = self._load_tts_config()
        return (
            tts_cfg.get("pause_between_speakers_ms", DEFAULT_PAUSE_MS),
            tts_cfg.get("pause_same_speaker_ms", SAME_SPEAKER_PAUSE_MS),
        )

    def _load_chunks_with_audio(self, progress=None):
        """Load chunks and pair each with its AudioSegment. Returns list of (chunk, segment).

        Each file is decoded by an ffmpeg process, so they are loaded 8 at a time
        (order is preserved). progress: optional callable(done, total).
        """
        with self._chunks_lock:
            self._audio_readers += 1
        try:
            return self._read_chunks_audio(progress)
        finally:
            with self._chunks_lock:
                self._audio_readers -= 1

    def _read_chunks_audio(self, progress):
        from concurrent.futures import ThreadPoolExecutor

        chunks = self.load_chunks()
        todo = []
        for chunk in chunks:
            path = chunk.get("audio_path")
            if not path:
                continue
            full_path = os.path.join(self.root_dir, path)
            if os.path.exists(full_path):
                todo.append((chunk, path, full_path))

        def load(item):
            chunk, path, full_path = item
            try:
                return chunk, AudioSegment.from_file(full_path)
            except Exception as e:
                print(f"Error loading audio segment {path}: {e}")
                return chunk, None

        result = []
        total = len(todo)
        if progress:
            progress(0, total)
        with ThreadPoolExecutor(max_workers=8) as ex:
            for n, (chunk, segment) in enumerate(ex.map(load, todo), 1):
                if segment is not None:
                    result.append((chunk, segment))
                if progress and (n % 25 == 0 or n == total):
                    progress(n, total)
        return result

    @staticmethod
    def _run_ffmpeg_with_progress(cmd, total_seconds, progress=None, timeout=None):
        """Run an ffmpeg command, reporting progress(encoded_seconds, total_seconds).

        `cmd` is a full ffmpeg argument list; -progress is added here.
        Returns (returncode, stderr_tail).
        """
        import tempfile

        full = [cmd[0], "-hide_banner", "-nostats", "-progress", "pipe:1"] + list(cmd[1:])
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=err,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                                    errors="replace")
            t0 = time.time()
            for line in proc.stdout:
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    try:
                        secs = int(line.split("=", 1)[1]) / 1e6
                    except ValueError:
                        continue
                    if progress:
                        progress(min(secs, total_seconds), total_seconds)
                if timeout and time.time() - t0 > timeout:
                    proc.kill()
                    break
            proc.wait()
            err.seek(0)
            tail = err.read()[-1000:].decode("utf-8", errors="replace")
        if progress and proc.returncode == 0:
            progress(total_seconds, total_seconds)
        return proc.returncode, tail

    def merge_audio(self, progress=None):
        """Merge every voiceline into cloned_audiobook.mp3, with the chapters of the book.

        progress: optional callable(phase, done, total) with phase in
        "load" (files), "combine" (chunks), "export" (seconds of audio encoded).
        """
        def cb(phase):
            return (lambda d, t: progress(phase, d, t)) if progress else None

        self.ensure_chapters()
        chunks_with_audio = self._load_chunks_with_audio(progress=cb("load"))
        if not chunks_with_audio:
            return False, "No audio segments found"

        pause_ms, same_speaker_pause_ms = self._load_pause_defaults()
        timeline = compute_timeline(chunks_with_audio, pause_ms, same_speaker_pause_ms)
        chapters = self._book_chapters(timeline)
        print(f"  MP3: {len(chapters)} chapters")

        # Build final audio from timeline
        audio_segments = [seg for _, seg, _ in timeline]
        speakers = [chunk["speaker"] for chunk, _, _ in timeline]
        pause_overrides = [chunk.get("pause_after") for chunk, _, _ in timeline]

        final_audio = combine_audio_with_pauses(
            audio_segments, speakers, pause_ms, same_speaker_pause_ms, pause_overrides,
            progress=cb("combine"),
        )
        del audio_segments, timeline, chunks_with_audio

        output_filename = "cloned_audiobook.mp3"
        output_path = os.path.join(self.root_dir, output_filename)
        temp_wav = os.path.join(self.root_dir, "temp_merge_combined.wav")
        temp_output = os.path.join(self.root_dir, "cloned_audiobook.tmp.mp3")
        meta_path = os.path.join(self.root_dir, "temp_merge_meta.txt")
        total_s = len(final_audio) / 1000.0
        try:
            final_audio.export(temp_wav, format="wav")
            del final_audio
            with open(meta_path, "w", encoding="utf-8") as f:
                f.write("\n".join([";FFMETADATA1", ""] + self._ffmeta_chapters(chapters)))
            code, err = self._run_ffmpeg_with_progress(
                [AudioSegment.converter or "ffmpeg", "-y", "-i", temp_wav,
                 "-i", meta_path, "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
                 "-f", "mp3", "-b:a", AUDIOBOOK_MP3_BITRATE, temp_output],
                total_s, progress=cb("export"))
            if code != 0:
                print(f"FFmpeg stderr: {err}")
                return False, f"FFmpeg failed (exit {code})"
            publish_file(temp_output, output_path)
        finally:
            for tmp in (temp_wav, meta_path, temp_output):
                remove_quietly(tmp)

        return True, output_filename

    def export_audacity(self):
        """Export project as an Audacity-compatible zip with per-speaker WAV tracks,
        a LOF file for auto-import, and a labels file for chunk annotations."""
        chunks_with_audio = self._load_chunks_with_audio()
        if not chunks_with_audio:
            return False, "No audio segments found"

        # Phase 1 — Compute timeline
        pause_ms, same_speaker_pause_ms = self._load_pause_defaults()
        timeline = compute_timeline(chunks_with_audio, pause_ms, same_speaker_pause_ms)

        if not timeline:
            return False, "No audio segments found"

        # Total duration = last chunk's start + its length
        _, last_seg, last_start = timeline[-1]
        total_duration_ms = last_start + len(last_seg)

        # Phase 2 — Lines of each speaker, in order of appearance
        lines = {}
        for chunk, segment, start_ms in timeline:
            lines.setdefault(chunk["speaker"], []).append((segment, start_ms))

        # Phase 3 — Build LOF and labels content
        lof_lines = []
        for speaker in lines:
            safe_name = sanitize_filename(speaker)
            lof_lines.append(f'file "{safe_name}.wav"')
        lof_content = "\n".join(lof_lines) + "\n"

        label_lines = []
        for chunk, segment, start_ms in timeline:
            start_sec = start_ms / 1000.0
            end_sec = (start_ms + len(segment)) / 1000.0
            text_preview = chunk.get("text", "")[:80]
            label = f"[{chunk['speaker']}] {text_preview}"
            label_lines.append(f"{start_sec:.6f}\t{end_sec:.6f}\t{label}")
        labels_content = "\n".join(label_lines) + "\n"

        # Phase 4 — Zip everything. A track is as long as the whole book: each one
        # goes straight into the zip, so that memory does not grow with the speakers.
        zip_path = os.path.join(self.root_dir, "audacity_export.zip")
        temp_zip = os.path.join(self.root_dir, "audacity_export.tmp.zip")
        try:
            with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                zf.writestr("project.lof", lof_content)
                zf.writestr("labels.txt", labels_content)

                for speaker, placed in lines.items():
                    with zf.open(f"{sanitize_filename(speaker)}.wav", "w", force_zip64=True) as out:
                        self._write_track(out, placed, total_duration_ms)
            publish_file(temp_zip, zip_path)
        finally:
            remove_quietly(temp_zip)

        return True, zip_path

    @staticmethod
    def _write_track(out, placed, total_ms):
        """Write a WAV of total_ms with every (segment, start_ms) at its place and silence elsewhere."""
        rate = max(segment.frame_rate for segment, _ in placed)
        channels = max(segment.channels for segment, _ in placed)
        frame_bytes = channels * 2  # 16 bit
        total = total_ms * rate // 1000

        with wave.open(out, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.setnframes(total)  # a zip entry cannot go back to fix the header at the end

            def silence(frames):
                while frames > 0:
                    step = min(frames, 1 << 18)
                    wav.writeframesraw(bytes(step * frame_bytes))
                    frames -= step

            cursor = 0
            for segment, start_ms in placed:
                start = start_ms * rate // 1000
                silence(start - cursor)
                cursor = max(cursor, start)
                data = segment.set_frame_rate(rate).set_channels(channels).set_sample_width(2).raw_data
                data = data[:(total - cursor) * frame_bytes]  # the timeline rounds to milliseconds
                wav.writeframesraw(data)
                cursor += len(data) // frame_bytes
            silence(total - cursor)

    def merge_m4b(self, per_chunk_chapters=False, metadata=None, progress=None):
        """Merge audio chunks into an M4B audiobook with chapter markers.

        Args:
            per_chunk_chapters: If True, each chunk is a chapter. If False, use
                the chapters of the book (EPUB, PDF), or the headings found in the
                text when the book has no known chapters.
            metadata: Optional dict with keys: title, author, narrator, year,
                description, cover_path (absolute path to cover image).

        Returns:
            tuple: (success: bool, message: str)
        """
        metadata = metadata or {}

        def cb(phase):
            return (lambda d, t: progress(phase, d, t)) if progress else None

        self.ensure_chapters()
        chunks_with_audio = self._load_chunks_with_audio(progress=cb("load"))
        if not chunks_with_audio:
            return False, "No audio segments found"

        # Phase 1 — Compute timeline
        pause_ms, same_speaker_pause_ms = self._load_pause_defaults()
        timeline = compute_timeline(chunks_with_audio, pause_ms, same_speaker_pause_ms)

        if not timeline:
            return False, "No audio segments found"

        # Phase 2 — Build chapters
        chapters = self._build_m4b_chapters(timeline, per_chunk_chapters)
        print(f"  M4B: {len(chapters)} chapters")

        # Phase 3 — Combine audio and export to temp WAV
        audio_segments = [seg for _, seg, _ in timeline]
        speakers = [chunk["speaker"] for chunk, _, _ in timeline]
        pause_overrides = [chunk.get("pause_after") for chunk, _, _ in timeline]
        final_audio = combine_audio_with_pauses(
            audio_segments, speakers, pause_ms, same_speaker_pause_ms, pause_overrides,
            progress=cb("combine"),
        )
        del audio_segments
        total_s = len(final_audio) / 1000.0

        temp_wav = os.path.join(self.root_dir, "temp_m4b_combined.wav")
        meta_path = os.path.join(self.root_dir, "temp_m4b_meta.txt")
        output_path = os.path.join(self.root_dir, "audiobook.m4b")
        temp_output = os.path.join(self.root_dir, "audiobook.tmp.m4b")

        try:
            final_audio.export(temp_wav, format="wav")
            del final_audio

            # Phase 4 — Write FFmpeg metadata file with book metadata
            meta_lines = [";FFMETADATA1"]
            meta_lines.append(f"title={self._escape_ffmeta(metadata.get('title') or 'Audiobook')}")
            meta_lines.append(f"artist={self._escape_ffmeta(metadata.get('author') or '')}")
            meta_lines.append(f"album_artist={self._escape_ffmeta(metadata.get('narrator') or '')}")
            meta_lines.append(f"date={self._escape_ffmeta(metadata.get('year') or '')}")
            meta_lines.append(f"comment={self._escape_ffmeta(metadata.get('description') or '')}")
            meta_lines.append("genre=Audiobook")
            meta_lines.append("")
            meta_lines += self._ffmeta_chapters(chapters)

            with open(meta_path, "w", encoding="utf-8") as f:
                f.write("\n".join(meta_lines))

            # Phase 5 — FFmpeg: WAV + chapters → M4B (AAC)
            cover_path = metadata.get("cover_path") or ""
            has_cover = cover_path and os.path.exists(cover_path)

            cmd = ["ffmpeg", "-y", "-i", temp_wav]
            if has_cover:
                cmd += ["-i", cover_path]
            cmd += ["-i", meta_path, "-map_metadata", "2" if has_cover else "1"]
            # Map audio stream
            cmd += ["-map", "0:a"]
            if has_cover:
                # Map cover as attached picture
                cmd += ["-map", "1:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
            cmd += [
                "-c:a", "aac",
                "-b:a", "128k",
                "-movflags", "+faststart",
                temp_output
            ]
            # No fixed 10-minute timeout any more: a whole novel takes longer
            # than that to encode, and the progress now shows it is moving.
            code, err = self._run_ffmpeg_with_progress(cmd, total_s, progress=cb("export"))
            if code != 0:
                print(f"FFmpeg stderr: {err[-500:]}")
                return False, f"FFmpeg failed (exit {code})"
            publish_file(temp_output, output_path)

        finally:
            for tmp in [temp_wav, meta_path, temp_output]:
                remove_quietly(tmp)

        return True, "audiobook.m4b"

    @classmethod
    def _ffmeta_chapters(cls, chapters):
        """Lines of an FFmpeg metadata file for [(title, start_ms, end_ms)]."""
        lines = []
        for title, start_ms, end_ms in chapters:
            lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start_ms}", f"END={end_ms}",
                      f"title={cls._escape_ffmeta(title)}", ""]
        return lines

    @staticmethod
    def _escape_ffmeta(text):
        """Escape special characters for FFmpeg metadata format."""
        text = text.replace("\\", "\\\\")
        text = text.replace("=", "\\=")
        text = text.replace(";", "\\;")
        text = text.replace("#", "\\#")
        text = text.replace("\n", " ")
        return text

    # Regex for detecting chapter/section headings in chunk text
    _HEADING_RE = re.compile(
        r'^(' + '|'.join(re.escape(w) for w in languages.HEADING_WORDS) + r')\b', re.IGNORECASE)

    def _build_m4b_chapters(self, timeline, per_chunk_chapters):
        """Build chapter list from timeline entries.

        Returns:
            list of (title, start_ms, end_ms) tuples
        """
        if per_chunk_chapters:
            chapters = []
            for chunk, segment, start_ms in timeline:
                end_ms = start_ms + len(segment)
                text_preview = chunk.get("text", "")[:80]
                title = f"[{chunk['speaker']}] {text_preview}"
                chapters.append((title, start_ms, end_ms))
            return chapters

        chapters = self._book_chapters(timeline)
        if not chapters:
            print("  M4B: No chapter headings detected, falling back to per-chunk chapters")
            return self._build_m4b_chapters(timeline, per_chunk_chapters=True)
        return chapters

    def _book_chapters(self, timeline):
        """[(title, start_ms, end_ms)] of the book, else of the headings in the text, else []."""
        # Chapters of the book (EPUB, PDF)
        if any(chunk.get("chapter") is not None for chunk, _, _ in timeline):
            return audio_chapters.markers(
                [(chunk.get("chapter"), start_ms, start_ms + len(segment)) for chunk, segment, start_ms in timeline],
                audio_chapters.titles(self.root_dir))

        # Smart grouping: detect chapter headings
        heading_indices = []
        for i, (chunk, segment, start_ms) in enumerate(timeline):
            text = chunk.get("text", "").strip()
            # Short structural text (likely a heading) or starts with heading keyword
            if self._HEADING_RE.match(text):
                heading_indices.append(i)
            elif len(text) < 80 and '"' not in text and text and self._HEADING_RE.search(text):
                heading_indices.append(i)

        if not heading_indices:
            return []

        chapters = []

        # Pre-heading chunks → "Introduction"
        if heading_indices[0] > 0:
            start_ms = timeline[0][2]
            last_before = heading_indices[0] - 1
            end_ms = timeline[last_before][2] + len(timeline[last_before][1])
            chapters.append((self._introduction_title(), start_ms, end_ms))

        # Each heading starts a chapter that runs until the next heading
        for idx, head_i in enumerate(heading_indices):
            title = timeline[head_i][0].get("text", "").strip()
            # Truncate long titles
            if len(title) > 120:
                title = title[:117] + "..."

            start_ms = timeline[head_i][2]

            # End = start of next heading, or end of last chunk
            if idx + 1 < len(heading_indices):
                next_head_i = heading_indices[idx + 1]
                last_in_group = next_head_i - 1
            else:
                last_in_group = len(timeline) - 1

            end_ms = timeline[last_in_group][2] + len(timeline[last_in_group][1])
            chapters.append((title, start_ms, end_ms))

        return chapters

    def _introduction_title(self):
        """Title of what comes before the first heading, in the language of the book."""
        code = languages.code_for(self._load_tts_config().get("language"))
        return {"it": "Introduzione", "es": "Introducción", "de": "Einleitung"}.get(code, "Introduction")

    def generate_chunks_parallel(self, indices, max_workers=2, progress_callback=None,
                                  cancel_check=None):
        """Generate multiple chunks in parallel using ThreadPoolExecutor.

        Uses individual TTS API calls with per-speaker voice settings.

        Args:
            indices: List of chunk indices to generate
            max_workers: Number of concurrent TTS workers
            progress_callback: Optional callback(completed, failed, total) for progress updates
            cancel_check: Optional callable returning True when cancellation is requested

        Returns:
            dict with 'completed', 'failed', and 'cancelled' keys
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        results = {"completed": [], "failed": [], "cancelled": 0}

        # Filter out empty-text chunks
        chunks = self.load_chunks()
        if chunks:
            indices = [i for i in indices if 0 <= i < len(chunks) and chunks[i].get("text", "").strip()]

        total = len(indices)

        if total == 0:
            return results

        print(f"Starting parallel generation of {total} chunks with {max_workers} workers...")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self.generate_chunk_audio, idx): idx
                for idx in indices
            }

            cancelled = False
            for future in as_completed(futures):
                if cancel_check and cancel_check():
                    cancelled = True
                    print("[CANCEL] Cancellation requested — stopping parallel generation")
                    executor.shutdown(wait=False, cancel_futures=True)
                    break

                idx = futures[future]
                try:
                    success, msg = future.result()
                    if success:
                        results["completed"].append(idx)
                        print(f"Chunk {idx} completed: {msg}")
                    else:
                        results["failed"].append((idx, msg))
                        print(f"Chunk {idx} failed: {msg}")
                except Exception as e:
                    results["failed"].append((idx, str(e)))
                    print(f"Chunk {idx} error: {e}")

                if progress_callback:
                    progress_callback(len(results["completed"]), len(results["failed"]), total)

            # Reset remaining "generating" chunks to "pending"
            if cancelled:
                done_indices = set(results["completed"]) | {idx for idx, _ in results["failed"]}
                results["cancelled"] = self.reset_generating(set(indices) - done_indices)

        print(f"Parallel generation complete: {len(results['completed'])} succeeded, "
              f"{len(results['failed'])} failed, {results['cancelled']} cancelled")
        return results

    def _group_indices_by_voice_type(self, indices, chunks, voice_config):
        """Reorder indices so chunks with the same voice type are contiguous.

        Grouping key matches how tts.py routes batches:
        - "custom" for custom voices (all batched together)
        - "clone:{speaker}" for clone voices (batched per speaker)
        - "lora:{adapter}" for LoRA voices (batched per adapter)
        - "design" for voice design (always sequential)

        Within each group, original order is preserved.
        """
        from collections import OrderedDict
        groups = OrderedDict()

        for idx in indices:
            if not (0 <= idx < len(chunks)):
                groups.setdefault("custom", []).append(idx)
                continue
            speaker = chunks[idx].get("speaker", "")
            # Resolve alias before grouping so alias groups collate with their canonical speaker
            canonical = self._resolve_alias(speaker, voice_config)
            voice_data = voice_config.get(canonical, {})
            voice_type = voice_data.get("type", "custom")

            if voice_type == "clone":
                key = f"clone:{canonical}"
            elif voice_type in ("lora", "builtin_lora"):
                adapter_id = voice_data.get("adapter_id", "")
                key = f"lora:{adapter_id}"
            elif voice_type == "design":
                key = "design"
            else:
                key = "custom"

            groups.setdefault(key, []).append(idx)

        reordered = []
        for key, group_indices in groups.items():
            print(f"  Voice group '{key}': {len(group_indices)} chunks")
            reordered.extend(group_indices)

        return reordered

    def generate_chunks_batch(self, indices, batch_seed=-1, batch_size=4, progress_callback=None,
                               batch_group_by_type=False, cancel_check=None):
        """Generate multiple chunks using batch TTS API with a single seed.

        Args:
            indices: List of chunk indices to generate
            batch_seed: Single seed for all generations (-1 for random)
            batch_size: Number of chunks per batch request
            progress_callback: Optional callback(completed, failed, total) for progress updates
            batch_group_by_type: Group indices by voice type before batching for
                GPU efficiency. When False, indices are batched in sequential order.
            cancel_check: Optional callable returning True when cancellation is requested

        Returns:
            dict with 'completed', 'failed', and 'cancelled' keys
        """
        results = {"completed": [], "failed": [], "cancelled": 0}

        # Load chunks and voice config
        chunks = self.load_chunks()

        # Filter out empty-text chunks
        if chunks:
            indices = [i for i in indices if 0 <= i < len(chunks) and chunks[i].get("text", "").strip()]

        total = len(indices)

        if total == 0:
            return results

        print(f"Starting batch generation of {total} chunks (batch_size={batch_size}, seed={batch_seed}, "
              f"group_by_type={batch_group_by_type})...")
        voice_config = {}
        if os.path.exists(self.voice_config_path):
            with open(self.voice_config_path, "r", encoding="utf-8") as f:
                voice_config = json.load(f)

        # Get TTS engine
        engine = self.get_engine()
        if not engine:
            for idx in indices:
                results["failed"].append((idx, "TTS engine not initialized"))
            return results

        # Mark all chunks as generating
        def mark_generating(current):
            for idx in indices:
                if idx < len(current):
                    current[idx]["status"] = "generating"

        chunks = self._modify_chunks(mark_generating) or []

        # Optionally reorder indices so same voice-type chunks are contiguous.
        # This produces larger homogeneous batches (e.g. all custom voices
        # together) instead of fragmenting each batch across voice types.
        if batch_group_by_type:
            indices = self._group_indices_by_voice_type(indices, chunks, voice_config)

        # Split indices into batches
        batches = [indices[i:i + batch_size] for i in range(0, len(indices), batch_size)]
        print(f"Processing {len(batches)} batches...")

        for batch_num, batch_indices in enumerate(batches):
            if cancel_check and cancel_check():
                print(f"[CANCEL] Cancellation requested before batch {batch_num + 1}")
                break

            print(f"Batch {batch_num + 1}/{len(batches)}: {len(batch_indices)} chunks")

            # Build batch request data from the current text of the lines
            chunks = self.load_chunks()
            sent = {idx: _spoken(chunks[idx]) for idx in batch_indices if idx < len(chunks)}
            audio = {}  # index -> new audio file
            errors = []  # indices that failed
            batch_chunks = []
            for idx in batch_indices:
                if 0 <= idx < len(chunks):
                    chunk = chunks[idx]
                    # Resolve aliases so batch uses canonical speaker config
                    speaker = chunk.get("speaker", "")
                    canonical = self._resolve_alias(speaker, voice_config)
                    batch_chunks.append({
                        "index": idx,
                        "text": chunk.get("text", ""),
                        "instruct": chunk.get("instruct", ""),
                        "speaker": canonical
                    })

            # Call batch TTS with single seed
            batch_results = engine.generate_batch(batch_chunks, voice_config, self.root_dir, batch_seed)

            # Convert the completed lines to MP3; chunks.json is updated once at the end

            for idx in batch_results["completed"]:
                temp_path = os.path.join(self.root_dir, f"temp_batch_{idx}.wav")

                if not os.path.exists(temp_path):
                    results["failed"].append((idx, "Temp audio file not found"))
                    errors.append(idx)
                    continue

                try:
                    filename_base = _voiceline_name(idx, chunks[idx].get("speaker", "unknown"))

                    try:
                        segment = AudioSegment.from_file(temp_path)
                        if len(segment) == 0:
                            results["failed"].append((idx, "Audio has 0 duration"))
                            errors.append(idx)
                            continue

                        mp3_filename = f"{filename_base}.mp3"
                        mp3_filepath = os.path.join(self.voicelines_dir, mp3_filename)
                        segment.export(mp3_filepath, format="mp3", bitrate=VOICELINE_MP3_BITRATE)

                        # Validate: conda ffmpeg often lacks libmp3lame, producing
                        # a tiny (~428 byte) header-only file without raising an error
                        mp3_size = os.path.getsize(mp3_filepath) if os.path.exists(mp3_filepath) else 0
                        if mp3_size < 1024:
                            print(f"MP3 export produced invalid file ({mp3_size} bytes) for chunk {idx} — ffmpeg likely lacks MP3 encoder (libmp3lame). Falling back to WAV.")
                            os.remove(mp3_filepath)
                            raise RuntimeError("MP3 export produced invalid file")

                        audio[idx] = f"voicelines/{mp3_filename}"

                    except Exception as e:
                        if "invalid file" not in str(e).lower():
                            print(f"MP3 conversion failed for chunk {idx}: {e}")
                        wav_filename = f"{filename_base}.wav"
                        wav_filepath = os.path.join(self.voicelines_dir, wav_filename)
                        shutil.copy(temp_path, wav_filepath)
                        audio[idx] = f"voicelines/{wav_filename}"

                    if os.path.exists(temp_path):
                        for attempt in range(3):
                            try:
                                os.remove(temp_path)
                                break
                            except OSError:
                                if attempt < 2:
                                    time.sleep(0.1 * (attempt + 1))
                                else:
                                    print(f"Warning: Could not delete temp file {temp_path}")

                except Exception as e:
                    print(f"Error processing chunk {idx}: {e}")
                    results["failed"].append((idx, str(e)))
                    errors.append(idx)

            for idx, error in batch_results["failed"]:
                errors.append(idx)
                results["failed"].append((idx, error))

            stored = set(self._store_audio(audio, sent))
            for idx, path in audio.items():
                if idx in stored:
                    results["completed"].append(idx)
                    print(f"Chunk {idx} completed: {path}")
                else:
                    results["failed"].append((idx, LINE_CHANGED))
                    print(f"Chunk {idx}: {LINE_CHANGED}")

            if errors:
                def mark_errors(current):
                    for idx in errors:
                        # a line edited meanwhile is already "pending" again
                        if idx < len(current) and current[idx].get("status") == "generating":
                            current[idx]["status"] = "error"

                self._modify_chunks(mark_errors)

            if progress_callback:
                progress_callback(len(results["completed"]), len(results["failed"]), total)

        # Reset remaining "generating" chunks to "pending" on cancel or completion
        done_indices = set(results["completed"]) | {idx for idx, _ in results["failed"]}
        results["cancelled"] = self.reset_generating(set(indices) - done_indices)

        print(f"Batch generation complete: {len(results['completed'])} succeeded, "
              f"{len(results['failed'])} failed, {results['cancelled']} cancelled")
        return results
