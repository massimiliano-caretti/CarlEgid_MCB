"""
A63-11 direct audio input: a chat's audio attachment sent to the model as a native input part, or left to the
transcription path as today. Off by default (audio.native_input); wired into the context builder only when on.

  native     audio.native_input on, the chat model listed by the owner in audio.native_input_models (never guessed
             from a name or a capability list), served by a backend that takes input_audio parts (llama.cpp, or an
             OpenAI-compatible server), the file one of AUDIO_FORMATS, decoded by ffprobe within
             native_input_max_s seconds and native_input_max_mb MB. A model that is not on this computer also needs
             audio.native_input_cloud (the owner's word), and its request still passes the remote-model gate
             (engine/agents/loop/remote_gate.py) like every other request to it
  transcript every other case: the attachment reference is the same as with the switch off, the model transcribes
             it with its tools as today

Each audio attachment carries the path used ("input_path": "native audio" | "transcript", with "input_reason") and,
once probed, its decoded duration ("duration_s"): the stored file is never moved or copied (its access rules stay).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

NATIVE = "native audio"
TRANSCRIPT = "transcript"
# file extension -> the format named in the input_audio part
AUDIO_FORMATS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".opus": "ogg", ".m4a": "m4a"}
# ffprobe's format_name words each extension may decode as (a renamed file is refused)
_DECODED_AS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".opus": "ogg", ".m4a": "mp4"}
# backends whose request takes input_audio parts (Ollama's API has no audio field)
_AUDIO_SOURCES = ("llamacpp", "remote")
PROBE_TIMEOUT_S = 20
_CACHE_LOCK = threading.Lock()


class AudioRejected(ValueError):
    """The file is not sent as audio: wrong type, undecodable, too long or too large (the reason in English)."""


def probe(path: str | Path, max_s: float, max_mb: float, ffprobe: str = "ffprobe") -> dict:
    """{"format", "duration_s", "bytes"} of an audio file checked by type, decoded duration and size."""
    file = Path(path)
    suffix = file.suffix.lower()
    if suffix not in AUDIO_FORMATS:
        raise AudioRejected(f"type {suffix or '(none)'} is not one of {', '.join(sorted(AUDIO_FORMATS))}")
    try:
        size = file.stat().st_size
    except OSError as exc:
        raise AudioRejected("the file cannot be read") from exc
    if size > max_mb * 1024 * 1024:
        raise AudioRejected(f"{size / 1048576:.1f} MB is over the {max_mb:g} MB limit")
    try:
        done = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a",
                               "-show_entries", "format=format_name,duration:stream=codec_type", "-of", "json", str(file)],
                              capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioRejected("ffprobe is not available") from exc
    try:
        shown = json.loads(done.stdout or "{}")
    except ValueError:
        shown = {}
    names = str((shown.get("format") or {}).get("format_name") or "").split(",")
    if done.returncode != 0 or not shown.get("streams"):
        raise AudioRejected("no audio stream could be decoded")
    if _DECODED_AS[suffix] not in names and not (suffix == ".m4a" and "mov" in names):
        raise AudioRejected(f"the content decodes as {','.join(names)}, not {suffix}")
    try:
        duration = float((shown.get("format") or {}).get("duration"))
    except (TypeError, ValueError) as exc:
        raise AudioRejected("no decoded duration") from exc
    if duration > max_s:
        raise AudioRejected(f"{duration:.1f} s is over the {max_s:g} s limit")
    return {"format": AUDIO_FORMATS[suffix], "duration_s": round(duration, 3), "bytes": size}


def is_on_this_computer(model: Any) -> bool:
    """llama.cpp, or an OpenAI-compatible server on this computer (colibrì, vLLM, Strata: stays_local)."""
    source = getattr(model, "source", "")
    return source == "llamacpp" or (source == "remote" and bool(getattr(model, "stays_local", False)))


def route(audio: Any, model: Any) -> tuple[str, str]:
    """(NATIVE | TRANSCRIPT, why) for this chat model under the audio settings; never raises."""
    if not getattr(audio, "native_input", False):
        return TRANSCRIPT, "direct audio input is off"
    name = getattr(model, "name", "")
    if name not in (getattr(audio, "native_input_models", None) or []):
        return TRANSCRIPT, f"{name} is not configured as audio-capable"
    if getattr(model, "source", "") not in _AUDIO_SOURCES:
        return TRANSCRIPT, f"the {getattr(model, 'source', '')} backend takes no audio input"
    if not is_on_this_computer(model) and not getattr(audio, "native_input_cloud", False):
        return TRANSCRIPT, "a recording is not sent off this computer without audio.native_input_cloud"
    return NATIVE, "configured audio-capable model"


def _is_audio(attachment: dict) -> bool:
    return attachment.get("kind") == "audio" and bool(attachment.get("path"))


_CACHE: "OrderedDict[tuple, tuple[dict, str]]" = OrderedDict()   # (path, size, mtime, limits) -> (probe, base64)
MAX_CACHED = 8                            # the history's audio is re-sent at every step: probed and read once


def _checked_audio(path: str, max_s: float, max_mb: float, ffprobe: str) -> tuple[dict, str]:
    """(probe(...), the file's base64), cached by path, size, modification time and limits; raises AudioRejected."""
    try:
        info = Path(path).stat()
    except OSError as exc:
        raise AudioRejected("the file cannot be read") from exc
    key = (str(path), info.st_size, info.st_mtime_ns, max_s, max_mb)
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    meta = probe(path, max_s, max_mb, ffprobe)
    try:
        encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    except OSError as exc:
        raise AudioRejected("the file cannot be read") from exc
    with _CACHE_LOCK:
        _CACHE[key] = (meta, encoded)
        while len(_CACHE) > MAX_CACHED:
            _CACHE.popitem(last=False)
    return meta, encoded


class AudioInput:
    """The context builder's hook (ContextBuilder.audio_input): None there = off, the messages as before."""

    def __init__(self, audio_settings: Callable[[], Any], ffprobe: str = "ffprobe",
                 record: Callable[[str, list[dict]], None] | None = None):
        self._settings = audio_settings
        self._ffprobe = ffprobe
        # record(message_id, attachments): stores the path used on the message (ConversationStore.set_attachments),
        # so the interface shows it; called only when it changed
        self._record = record

    async def apply(self, message: dict, stored: dict, model: Any) -> dict:
        """The user message with its audio attachments as native parts ("audio": [{data, format, duration_s}]) when
        routed so; every audio attachment marked with the path used. Never raises."""
        attachments = [a for a in stored.get("attachments") or [] if _is_audio(a)]
        if not attachments:
            return message
        audio = self._settings()
        path, why = route(audio, model)
        parts: list[dict] = []
        notes: list[str] = []
        before = [(a.get("input_path"), a.get("duration_s")) for a in attachments]
        for attachment in attachments:
            chosen, reason = path, why
            if chosen == NATIVE:
                try:
                    meta, data = await asyncio.to_thread(_checked_audio, attachment["path"],
                                                         float(audio.native_input_max_s),
                                                         float(audio.native_input_max_mb), self._ffprobe)
                except AudioRejected as exc:
                    chosen, reason = TRANSCRIPT, str(exc)
                else:
                    attachment["duration_s"] = meta["duration_s"]
                    parts.append({"data": data, "format": meta["format"], "duration_s": meta["duration_s"]})
                    notes.append(f"[Audio {attachment.get('name') or Path(attachment['path']).name} heard directly "
                                 f"({meta['duration_s']:.1f} s): it is the recording itself, not a transcript]")
            attachment["input_path"] = chosen
            attachment["input_reason"] = reason
        if self._record is not None and stored.get("id") and \
                before != [(a.get("input_path"), a.get("duration_s")) for a in attachments]:
            try:
                await asyncio.to_thread(self._record, stored["id"], stored["attachments"])
            except Exception:                     # the label is a convenience: the turn goes on without it
                logger.warning("The audio input path of message %s was not stored", stored.get("id"), exc_info=True)
        if not parts:
            return message
        result = dict(message)
        result["content"] = (str(message.get("content") or "") + "\n" + "\n".join(notes)).strip()
        result["audio"] = parts
        return result


def audio_parts(audio: list[dict]) -> list[dict]:
    """OpenAI input_audio content parts of a message's native audio."""
    return [{"type": "input_audio", "input_audio": {"data": part["data"], "format": part["format"]}}
            for part in audio if part.get("data")]


def with_audio(original: list[dict], converted: list[dict]) -> list[dict]:
    """User messages with native audio (engine/llm/context/audio_input.py, audio.native_input) as input_audio
    content parts after their text and images; converted unchanged when no message carries audio."""
    if not any(m.get("audio") for m in original):
        return converted
    users = iter(m for m in original if m.get("role", "user") not in ("assistant", "tool"))
    out = []
    for message in converted:
        if message["role"] not in ("assistant", "tool"):
            source = next(users, {})
            if source.get("audio"):
                content = message.get("content")
                head = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
                message = {**message, "content": [*head, *audio_parts(source["audio"])]}
        out.append(message)
    return out


def input_path_of(stored: dict) -> str | None:
    """The path a stored user message's audio took ("native audio" if any part was native), None without audio."""
    paths = [a.get("input_path") for a in stored.get("attachments") or [] if _is_audio(a) and a.get("input_path")]
    if not paths:
        return None
    return NATIVE if NATIVE in paths else TRANSCRIPT
