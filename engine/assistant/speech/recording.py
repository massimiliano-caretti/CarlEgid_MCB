"""
Record mode for meetings and lectures: a long recording, a live transcript, notes at the end.

  1. after a consent notice the browser records the microphone in chunks of speech.record_chunk_s seconds (each chunk
     a complete audio file: the recorder restarts on the same stream) and uploads them one by one;
  2. every chunk is transcribed at once in the background with the FAST speech model, one chunk at a time for the
     whole engine, so the transcript grows on screen while the recording goes on;
  3. when the recording stops, the ACCURATE model re-reads the chunks only if it is already on this computer
     (SpeechToText.model_available: never downloaded) and speech.record_accurate_pass is on;
  4. the notes pass: the transcript is read block by block by the long-document reader (engine/agents/specialists/long_document.py)
     and written as summary, decisions, action items and open questions into a document artifact of the chat. When a
     chat turn is running the pass waits ("queued") and then takes its place in the model queue
     (engine/llm/catalogue/model_queue.py), so it never swaps a model out from under a running answer;
  5. every action item is one click to a reminder or a calendar event (routes_record.py, confirmed in a dialog).

Speaker labels (speech.record_speakers, off by default): each chunk is transcribed with word times, and at the end
the whole recording is diarized offline (engine/assistant/speech/diarization) - "Speaker 1 / Speaker 2" (or the names of the
voices the user enrolled) in the transcript, "who said what / who does what" in the notes, and the speaker transcript
(.json, renamed / exported / anonymised by the `speakers` tool) in the chat's outputs folder. When diarization is not
installed the notes are written without speakers and the recording says why. With the setting off nothing changes.

The audio, the transcript and the state live in <home>/media/meeting_recordings/<chat>/<recording>/, the media folder
of the account that records (the framework owner's for no account; engine/storage/media_places.py); a recording made
before stays whole in data/recordings/<chat>/<recording>/ until the media migration moves it. A recording belongs to
the user who owns the chat and is deleted only when that user asks for it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from engine.core.i18n import localization_fields, msg
from engine.core.ids import is_valid_id, new_id, utc_now_iso
from engine.assistant.speech.speech_to_text import ACCURATE, FAST
from engine.domains.everyday.cameras import lease
from engine.storage import media_places
from engine.core.service_views import Recordings

logger = logging.getLogger(__name__)

FOLDER = "recordings"
META_FILE = "meta.json"
TRANSCRIPT_FILE = "transcript.md"
MAX_CHUNK_BYTES = 40 * 1024 * 1024          # a 30 s chunk is well under 1 MB compressed; a WAV minute is ~2 MB
MIN_CHUNK_S = 5.0
BUSY_RECHECK_S = 5.0
AUDIO_SUFFIXES = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/wav": ".wav", "audio/x-wav": ".wav",
                  "audio/mp4": ".m4a", "audio/mpeg": ".mp3"}

SPEAKERS_FILE = "speakers.json"

# States of a recording
RECORDING, FINISHING, ACCURATE_PASS, QUEUED, NOTES, DONE, ERROR = (
    "recording", "finishing", "accurate", "queued", "notes", "done", "error")
SPEAKERS = "speakers"

NOTES_QUESTION = """This is the transcript of a recorded meeting or lecture (no speaker labels). Turn it into notes with
exactly these four Markdown sections, in this order, each a "## " heading:
1. Summary
2. Decisions
3. Action items: one bullet per task ("- task (who, when, if said)")
4. Open questions
Write "- none" under a section that has nothing. Do not invent names, dates or speakers that are not in the transcript."""

NOTES_QUESTION_SPEAKERS = """This is the transcript of a recorded meeting or lecture. Each paragraph starts with its speaker in bold
("Speaker 1", "Speaker 2"... or a name): use these labels to say who said what. Turn it into notes with exactly these
four Markdown sections, in this order, each a "## " heading:
1. Summary (who said what, briefly)
2. Decisions (who proposed or agreed, when the transcript shows it)
3. Action items: one bullet per task ("- task (who does it, when, if said)")
4. Open questions (who asked)
Write "- none" under a section that has nothing. Do not invent names, dates or speakers that are not in the transcript:
a speaker without a name stays "Speaker N"."""

ACTION_HEADING = re.compile(r"action|azion|to.?do|compit|t[aâ]che|aufgab|tarea|a[cç][aã]o|задач|待办|行动", re.IGNORECASE)
NONE_ITEM = re.compile(r"^(none|nessun[oa]?|nothing|niente|aucune?|ninguna?|keine|nenhum[a]?|нет|无|-)\W*$", re.IGNORECASE)
MAX_ACTION_ITEMS = 30


class RecordingError(ValueError):
    """The request cannot be carried out on this recording (the text is shown to the user)."""


def localized(name: str, text: Any) -> dict[str, Any]:
    """A stored text field with its translation key (the interface translates msg() texts; plain texts stay as they are)."""
    return {name: str(text or ""), f"{name}_key": None, f"{name}_params": None, **localization_fields(text, f"{name}_")}


# --------------------------------------------------------------------------- #
# Notes text
# --------------------------------------------------------------------------- #

def action_items(notes: str) -> list[str]:
    """Bullets of the "Action items" section of the notes (the third "## " section when its title is translated)."""
    sections: list[tuple[str, list[str]]] = []
    for line in notes.splitlines():
        heading = re.match(r"^\s*#{1,4}\s+(.*)$", line)
        if heading:
            sections.append((heading.group(1).strip(), []))
        elif sections:
            sections[-1][1].append(line)
    chosen = next((body for title, body in sections if ACTION_HEADING.search(title)), None)
    if chosen is None and len(sections) >= 4:
        chosen = sections[2][1]
    items = []
    for line in chosen or []:
        bullet = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(.*\S)\s*$", line)
        if bullet and not NONE_ITEM.match(bullet.group(1).strip()):
            items.append(bullet.group(1).strip()[:300])
    return items[:MAX_ACTION_ITEMS]


def transcript_markdown(chunks: list[dict], chunk_s: float) -> str:
    """The transcript as Markdown, one "## mm:ss" section per chunk (the reader cites the positions)."""
    parts = []
    for chunk in chunks:
        text = (chunk.get("text") or "").strip()
        if not text:
            continue
        start = int(chunk["index"] * chunk_s)
        parts.append(f"## {start // 3600:02d}:{start // 60 % 60:02d}:{start % 60:02d}\n\n{text}")
    return "\n\n".join(parts)


def speaker_transcript_markdown(transcript, chunk_starts: list[float]) -> str:
    """The speaker transcript as Markdown: one "## hh:mm:ss" section per chunk, "**Name** [hh:mm:ss]: text" paragraphs."""
    from engine.assistant.speech.diarization.exports import clock

    sections: dict[int, list[list]] = {}             # chunk position -> [[start, speaker id, texts]]
    for utterance in transcript.utterances:
        position = max((i for i, begin in enumerate(chunk_starts) if begin <= utterance.start + 1e-6), default=0)
        paragraphs = sections.setdefault(position, [])
        if paragraphs and paragraphs[-1][1] == utterance.speaker:
            paragraphs[-1][2].append(utterance.text)
        else:
            paragraphs.append([utterance.start, utterance.speaker, [utterance.text]])
    return "\n\n".join(
        f"## {clock(chunk_starts[i] if i < len(chunk_starts) else 0)}\n\n" + "\n\n".join(
            f"**{transcript.shown(speaker)}** [{clock(start)}]: {' '.join(texts)}" for start, speaker, texts in paragraphs)
        for i, paragraphs in sorted(sections.items()))


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

class RecordingStore:
    """<chat>/<recording>/: meta.json, the audio chunks, transcript.md (module docstring: where)."""

    def __init__(self, root: Path):
        self.root = root                          # the legacy folder, data/recordings
        self._lock = threading.Lock()

    def _roots(self) -> list[Path]:
        return media_places.every(media_places.RECORDINGS, self.root)

    def _folder(self, conversation_id: str, recording_id: str) -> Path:
        """A recording's folder: where it already is (one unit, never split), else in its chat's home."""
        if not (is_valid_id(conversation_id) and is_valid_id(recording_id)):
            raise RecordingError(msg("Recording not found"))
        for root in self._roots():
            if (root / conversation_id / recording_id).is_dir():
                return root / conversation_id / recording_id
        return media_places.new(media_places.RECORDINGS, self.root, conversation_id) / conversation_id / recording_id

    def create(self, conversation_id: str, user_id: str | None, chunk_s: float, language: str = "") -> dict[str, Any]:
        recording = {"id": new_id(), "conversation_id": conversation_id, "user_id": user_id, "created_at": utc_now_iso(),
                     "state": RECORDING, **localized("detail", ""), **localized("error", ""), "chunk_s": chunk_s, "language": language, "chunks": [],
                     "quality": FAST, "artifact_id": None, "actions": []}
        self._folder(conversation_id, recording["id"])     # both ids checked; his own audio: his account's media
        home = media_places.user_or_owner(user_id)
        folder = media_places.new(media_places.RECORDINGS, self.root, home=home) / conversation_id / recording["id"]
        folder.mkdir(parents=True, exist_ok=True)
        self._write(recording)
        return recording

    def _write(self, recording: dict) -> None:
        folder = self._folder(recording["conversation_id"], recording["id"])
        temporary = folder / (META_FILE + ".tmp")
        temporary.write_text(json.dumps(recording, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(folder / META_FILE)

    def get(self, recording_id: str) -> dict[str, Any] | None:
        if not is_valid_id(recording_id):
            return None
        for root in self._roots():
            for meta in root.glob(f"*/{recording_id}/{META_FILE}") if root.is_dir() else ():
                try:
                    return json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return None
        return None

    def update(self, recording_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            recording = self.get(recording_id)
            if recording is None:
                return None
            recording.update(fields)
            self._write(recording)
            return recording

    def set_chunk(self, recording_id: str, index: int, **fields: Any) -> dict[str, Any] | None:
        """Adds or updates the entry of one chunk (kept in index order)."""
        with self._lock:
            recording = self.get(recording_id)
            if recording is None:
                return None
            chunks = {chunk["index"]: chunk for chunk in recording["chunks"]}
            chunks[index] = {**chunks.get(index, {"index": index, "file": "", "text": "", "status": "pending"}), **fields}
            recording["chunks"] = [chunks[key] for key in sorted(chunks)]
            self._write(recording)
            return recording

    def chunk_path(self, recording: dict, index: int, suffix: str = ".webm") -> Path:
        return self._folder(recording["conversation_id"], recording["id"]) / f"chunk_{index:05d}{suffix}"

    def transcript_path(self, recording: dict) -> Path:
        return self._folder(recording["conversation_id"], recording["id"]) / TRANSCRIPT_FILE

    def speakers_path(self, recording: dict) -> Path:
        return self._folder(recording["conversation_id"], recording["id"]) / SPEAKERS_FILE

    def chat_folders(self, conversation_id: str) -> list[Path]:
        """The chat's recordings folders on disk (its home's, the one of before)."""
        if not is_valid_id(conversation_id):
            return []
        return [root / conversation_id for root in self._roots() if (root / conversation_id).is_dir()]

    def list_for_conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        if not is_valid_id(conversation_id):
            return []
        found = []
        metas = (meta for root in self._roots() for meta in (root / conversation_id).glob(f"*/{META_FILE}"))
        for meta in sorted(metas):
            try:
                found.append(json.loads(meta.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return sorted(found, key=lambda item: item.get("created_at") or "", reverse=True)

    def delete(self, recording: dict) -> bool:
        """Removes the recording folder (CarlEgid's own data; called only on the user's explicit request)."""
        folder = self._folder(recording["conversation_id"], recording["id"])
        if not folder.is_dir():
            return False
        shutil.rmtree(folder)
        return True


def _lease_microphone(recording: dict) -> None:
    """While it records, the microphone is the user's: other readers skip it (cameras/lease.py)."""
    lease.hold("microphone", f"recording:{recording['id']}", 3 * float(recording.get("chunk_s") or 30))


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #

class RecordingService:
    """Transcribes the chunks as they arrive and writes the notes at the end (one per engine, on the services)."""

    def __init__(self, services: Recordings, store: RecordingStore | None = None, busy_recheck_s: float = BUSY_RECHECK_S):
        self._services = services
        self.store = store or RecordingStore(services.settings.paths.data_dir / FOLDER)
        self._busy_recheck_s = busy_recheck_s
        self._stt_lock = asyncio.Lock()             # one transcription at a time for the whole engine
        self._notes_lock = asyncio.Lock()           # one notes pass at a time
        self._pending: dict[str, set[asyncio.Task]] = {}
        self._finishing: set[str] = set()
        self._background: set[asyncio.Task] = set()

    # -- settings ---------------------------------------------------------------------------------------------------

    @property
    def chunk_s(self) -> float:
        return max(MIN_CHUNK_S, float(getattr(self._services.settings.speech, "record_chunk_s", 30) or 30))

    @property
    def max_minutes(self) -> float:
        return max(1.0, float(getattr(self._services.settings.speech, "record_max_minutes", 180) or 180))

    @property
    def speakers_on(self) -> bool:
        return bool(getattr(self._services.settings.speech, "record_speakers", False))

    def max_chunks(self, chunk_s: float) -> int:
        return int(self.max_minutes * 60 / max(MIN_CHUNK_S, chunk_s)) + 2       # the last partial chunk, a margin

    def _spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    # -- recording --------------------------------------------------------------------------------------------------

    def start(self, conversation_id: str, user_id: str | None, language: str = "") -> dict[str, Any]:
        recording = self.store.create(conversation_id, user_id, self.chunk_s, language)
        _lease_microphone(recording)
        return recording

    def add_chunk(self, recording: dict, index: int, data: bytes, content_type: str = "") -> dict[str, Any]:
        """Stores one uploaded chunk and starts its transcription in the background."""
        path = self._chunk_target(recording, index, data, content_type)
        path.write_bytes(data)
        return self._chunk_written(recording, index, path)

    async def add_chunk_async(self, recording: dict, index: int, data: bytes, content_type: str = "") -> dict[str, Any]:
        """add_chunk for the upload route: the write (up to MAX_CHUNK_BYTES) in a worker thread, not on the event
        loop (review 2026-10-29)."""
        path = self._chunk_target(recording, index, data, content_type)
        await asyncio.to_thread(path.write_bytes, data)
        current = self.store.get(recording["id"])         # stopped while the chunk was written: not added
        if current is None or current["state"] != RECORDING:
            path.unlink(missing_ok=True)
            raise RecordingError(msg("This recording has already stopped"))
        return self._chunk_written(recording, index, path)

    def _chunk_target(self, recording: dict, index: int, data: bytes, content_type: str) -> Path:
        if recording["state"] != RECORDING:
            raise RecordingError(msg("This recording has already stopped"))
        if not 0 <= index < self.max_chunks(float(recording.get("chunk_s") or self.chunk_s)):
            raise RecordingError(msg("The recording is too long"))
        if not data:
            raise RecordingError(msg("Empty audio"))
        suffix = AUDIO_SUFFIXES.get((content_type or "").split(";")[0].strip().lower(), ".webm")
        return self.store.chunk_path(recording, index, suffix)

    def _chunk_written(self, recording: dict, index: int, path: Path) -> dict[str, Any]:
        updated = self.store.set_chunk(recording["id"], index, file=path.name, status="pending", text="")
        _lease_microphone(recording)                  # renewed by each chunk (an abandoned one lapses by itself)
        task = self._spawn(self._transcribe_chunk(recording["id"], index, FAST))
        pending = self._pending.setdefault(recording["id"], set())
        pending.add(task)
        task.add_done_callback(pending.discard)
        return updated

    async def _transcribe_chunk(self, recording_id: str, index: int, quality: str) -> str:
        recording = self.store.get(recording_id)
        chunk = next((c for c in (recording or {}).get("chunks", []) if c["index"] == index), None)
        if recording is None or chunk is None or not chunk.get("file"):
            return ""
        path = self.store.chunk_path(recording, index, Path(chunk["file"]).suffix)
        stt = self._services.stt
        timed = self.speakers_on and hasattr(stt, "transcribe_words")       # word times for the speaker labels
        try:
            data = path.read_bytes()
            async with self._stt_lock:
                if timed:
                    segments = await asyncio.to_thread(stt.transcribe_words, data, recording.get("language") or None,
                                                       quality)
                    text = " ".join(segment[2] for segment in segments)
                else:
                    text = await asyncio.to_thread(stt.transcribe, data, recording.get("language") or None, quality)
        except Exception as exc:                      # one bad chunk never stops the recording
            logger.warning("Recording chunk %s not transcribed: %s", index, exc)
            self.store.set_chunk(recording_id, index, status="error")
            return ""
        extra = {"segments": [[s[0], s[1], s[2], [list(w) for w in s[3]]] for s in segments]} if timed else {}
        self.store.set_chunk(recording_id, index, status="done", text=text.strip(), quality=quality, **extra)
        return text

    # -- end: accurate pass and notes -------------------------------------------------------------------------------

    def finish(self, recording: dict, language_name: str = "English") -> dict[str, Any]:
        """Stops the recording and starts the end work (accurate pass if possible, then the notes) in the background."""
        if recording["id"] in self._finishing:
            return recording
        if recording["state"] == DONE:
            raise RecordingError(msg("The notes of this recording are already written"))
        self._finishing.add(recording["id"])
        lease.release("microphone", f"recording:{recording['id']}")
        updated = self.store.update(recording["id"], state=FINISHING, **localized("detail", ""), **localized("error", ""))

        async def work(progress) -> None:
            await self._finish(recording["id"], language_name, progress)

        scheduler = getattr(self._services, "scheduler", None)
        if scheduler is not None and hasattr(scheduler, "start_background_job"):
            scheduler.start_background_job(msg("Notes of a recording"), "record", recording.get("user_id"), work)
        else:
            async def no_progress(_text: str) -> None:
                return None
            self._spawn(work(no_progress))
        return updated

    async def _finish(self, recording_id: str, language_name: str, progress) -> None:
        try:
            await self._finish_steps(recording_id, language_name, progress)
        except Exception as exc:
            logger.exception("Recording notes not written")
            self.store.update(recording_id, state=ERROR, **localized("error", str(exc)[:300]), **localized("detail", ""))
        finally:
            self._finishing.discard(recording_id)

    async def _status(self, recording_id: str, progress, state: str, detail: str = "") -> None:
        self.store.update(recording_id, state=state, **localized("detail", detail))
        if detail:
            await progress(detail)

    def accurate_available(self) -> bool:
        stt = self._services.stt
        if not getattr(self._services.settings.speech, "record_accurate_pass", True):
            return False
        try:
            return stt.model_available(ACCURATE) and stt.model_name(ACCURATE) not in ("", stt.model_name(FAST))
        except Exception:
            return False

    async def _finish_steps(self, recording_id: str, language_name: str, progress) -> None:
        pending = list(self._pending.get(recording_id, ()))
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)        # the last chunks of the fast transcript
        recording = self.store.get(recording_id)
        if recording is None:
            return
        if self.accurate_available() and recording["chunks"]:
            total = len(recording["chunks"])
            for number, chunk in enumerate(recording["chunks"], 1):
                await self._status(recording_id, progress, ACCURATE_PASS,
                                   msg("Accurate transcription: part {number} of {total}", number=number, total=total))
                await self._transcribe_chunk(recording_id, chunk["index"], ACCURATE)
            self.store.update(recording_id, quality=ACCURATE)
        recording = self.store.get(recording_id)
        transcript = transcript_markdown(recording["chunks"], float(recording.get("chunk_s") or self.chunk_s))
        question = NOTES_QUESTION
        if self.speakers_on and transcript.strip():
            with_speakers = await self._speakers(recording_id, progress)
            if with_speakers:
                transcript, question = with_speakers, NOTES_QUESTION_SPEAKERS
        path = self.store.transcript_path(recording)
        path.write_text(transcript, encoding="utf-8")
        if not transcript.strip():
            self.store.update(recording_id, state=DONE, **localized("detail", ""),
                              **localized("error", msg("Nothing was heard in the recording")))
            return
        async with self._notes_lock:
            notes = await self._write_notes(recording_id, path, language_name, progress, question)
        await self._save_notes(recording_id, notes)

    # -- speakers (speech.record_speakers) --------------------------------------------------------------------------

    async def _speakers(self, recording_id: str, progress) -> str | None:
        """Diarizes the whole recording; the Markdown transcript with speakers, or None (the reason is stored)."""
        from engine.assistant.speech.diarization import backends

        settings = self._services.settings
        try:
            choice = backends.choose(settings)
        except backends.DiarizationUnavailable as exc:
            self.store.update(recording_id, speakers_error=str(exc)[:2000])
            return None
        await self._status(recording_id, progress, SPEAKERS, msg("Recognising the speakers"))
        recording = self.store.get(recording_id)
        try:
            transcript, starts = await asyncio.to_thread(self._diarize, recording, choice)
        except Exception as exc:                    # the notes are still written, without speakers
            logger.warning("Recording speakers not recognised: %s", exc)
            self.store.update(recording_id, speakers_error=str(exc)[:2000])
            return None
        self.store.speakers_path(recording).write_text(transcript.to_json(), encoding="utf-8")
        copy = self._copy_to_outputs(recording, transcript)
        self.store.update(recording_id, speakers=[{"label": s.label, "name": s.name} for s in transcript.speakers],
                          speakers_file=str(copy) if copy else "", speakers_backend=choice.backend, speakers_error="")
        return speaker_transcript_markdown(transcript, starts)

    def _diarize(self, recording: dict, choice):
        import numpy as np

        from engine.assistant.speech.diarization import backends
        from engine.assistant.speech.diarization.transcript import (apply_voice_matches, assign_speakers, match_voices,
                                                          raw_speaker_map, suggest_names)
        from engine.assistant.speech.diarization.voiceprints import FOLDER as VOICE_FOLDER, VoiceprintStore
        from engine.assistant.speech.speech_to_text import SAMPLE_RATE, decode_audio

        settings = self._services.settings
        pieces, segments, starts = [], [], []
        offset = 0.0
        for chunk in recording["chunks"]:
            if not chunk.get("file"):
                continue
            samples = decode_audio(self.store.chunk_path(recording, chunk["index"], Path(chunk["file"]).suffix).read_bytes())
            starts.append(offset)
            for start, end, text, words in chunk.get("segments") or []:
                segments.append((start + offset, end + offset, text, [(w0 + offset, w1 + offset, w) for w0, w1, w in words]))
            pieces.append(samples)
            offset += samples.size / SAMPLE_RATE
        audio = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
        result = backends.diarize(audio, settings, None, with_embeddings=True, choice=choice)
        transcript = assign_speakers(segments, result.turns, source=f"recording {recording['created_at'][:16]}",
                                     backend=result.backend)
        if result.centroids and result.embedding_model:
            voices = VoiceprintStore(settings.paths.data_dir / VOICE_FOLDER).voices(recording.get("user_id"),
                                                                                    result.embedding_model)
            mapping = raw_speaker_map(transcript, result.turns)
            centroids = {mapping[raw]: v for raw, v in result.centroids.items() if raw in mapping}
            threshold = float(getattr(settings.speech, "diarization_match_threshold", 0.5) or 0.5)
            apply_voice_matches(transcript, match_voices(centroids, voices, threshold) if voices else {})
        transcript.suggestions = suggest_names(transcript)
        return transcript, starts

    def _copy_to_outputs(self, recording: dict, transcript) -> Path | None:
        """The speaker transcript in the chat's outputs folder, where the `speakers` tool renames / exports it."""
        from engine.storage.temporary_chat import chat_folder
        from engine.tools.media.subtitles import unique_output

        workspace_dir = getattr(self._services.settings.paths, "workspace_dir", None)
        if workspace_dir is None:
            return None
        try:
            folder = chat_folder(Path(workspace_dir), recording["conversation_id"], "workspace") / "outputs"   # its home's
            stamp = recording["created_at"][:16].replace(":", "").replace("-", "").replace("T", "_")
            target = unique_output(folder, f"recording_{stamp}_speakers", ".json")
            target.write_text(transcript.to_json(), encoding="utf-8")
            return target
        except (OSError, ValueError) as exc:
            logger.info("Speaker transcript not copied to the chat outputs: %s", exc)
            return None

    def _model_busy(self) -> bool:
        """A chat turn is running (the residency policy or the model queue says so)."""
        residency = getattr(self._services, "residency", None)
        if residency is not None and getattr(residency, "turn_active", False):
            return True
        queue = getattr(self._services, "model_queue", None)
        try:
            return bool(queue is not None and queue.snapshot()["running"])
        except Exception:
            return False

    async def _write_notes(self, recording_id: str, path: Path, language_name: str, progress,
                           question: str = NOTES_QUESTION) -> str:
        from engine.agents.specialists.long_document import LongDocumentReader
        from engine.llm.catalogue.model_queue import queue_for

        services = self._services
        model = services.settings.memory.summary_model
        recording = self.store.get(recording_id) or {}
        max_wait = max(900.0, float(getattr(services.settings.server, "model_queue_max_wait_s", 900) or 0))
        waited = 0.0
        while self._model_busy() and waited < max_wait:            # a running answer keeps the model: wait our turn
            if waited == 0:
                await self._status(recording_id, progress, QUEUED, msg("Waiting for the model: the notes come next"))
            await asyncio.sleep(self._busy_recheck_s)
            waited += self._busy_recheck_s
        ticket = await queue_for(services).acquire(model, recording.get("user_id"),
                                                   conversation_id=recording.get("conversation_id"))
        try:
            await self._status(recording_id, progress, NOTES, msg("Writing the notes"))

            async def reader_progress(text: str) -> None:
                await self._status(recording_id, progress, NOTES, text)

            reader = LongDocumentReader(services.ollama, model, services.settings.paths.data_dir / "cache" / "summaries")
            notes, _stats = await reader.read(path, question, "detailed", language_name, reader_progress)
            return notes
        finally:
            await queue_for(services).release(ticket)

    async def _save_notes(self, recording_id: str, notes: str) -> None:
        recording = self.store.get(recording_id)
        if recording is None:
            return
        title = str(msg("Notes of the recording of {date}", date=recording["created_at"][:16].replace("T", " ")))
        record = await asyncio.to_thread(self._notes_artifact, recording, title, notes)
        actions = [{"text": text, "done": None, "ref": None} for text in action_items(notes)]
        self.store.update(recording_id, state=DONE, **localized("detail", ""), artifact_id=record["id"], actions=actions,
                          document_title=record["title"])

    def _notes_artifact(self, recording: dict, title: str, notes: str) -> dict:
        """The notes as a document artifact of the recording's chat and account (the artifact store's own checks)."""
        from engine.assistant.artifacts.service import Viewer, artifact_service

        owner = Viewer(user_id=recording.get("user_id"), local=True)
        return artifact_service(self._services).create(owner, title, [{"path": "index.md", "content": notes}],
                                                       "document", conversation_id=recording["conversation_id"],
                                                       author="assistant")


def recording_service(services: Recordings) -> RecordingService:
    """The engine's recording service (created on first use, kept on the services)."""
    service = getattr(services, "recordings", None)
    if service is None:
        service = RecordingService(services)
        try:
            services.recordings = service
        except AttributeError:                      # read-only service views (tests, isolated runs)
            pass
    return service


def public(recording: dict) -> dict[str, Any]:
    """What the interface sees (no user id, no file names)."""
    shown = {key: value for key, value in recording.items() if key not in ("user_id", "speakers_file")}
    shown["chunks"] = [{"index": c["index"], "text": c.get("text", ""), "status": c.get("status", "pending")}
                       for c in recording.get("chunks", [])]
    return shown
