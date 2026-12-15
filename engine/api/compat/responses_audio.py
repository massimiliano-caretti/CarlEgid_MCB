"""
A63-11: input_audio parts of a /v1/responses request (forward_to_model: a model on this computer only). With
audio.native_input off they are ignored as before (only the text parts are read). On: a model the owner listed in
audio.native_input_models gets each part checked (type, decoded duration, size: engine/llm/context/audio_input.py
probe) and sent as native audio; any other model is refused with a 400 that points to /v1/audio/transcriptions, the
transcription path, so a recording is never silently dropped.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import tempfile
from pathlib import Path
from typing import Any

from engine.llm.context.audio_input import AUDIO_FORMATS, NATIVE, AudioRejected, probe, route

# input_audio "format" -> the file extension it is checked as
_SUFFIX = {"wav": ".wav", "mp3": ".mp3", "flac": ".flac", "ogg": ".ogg", "opus": ".opus", "m4a": ".m4a"}
TRANSCRIPTION_HINT = "transcribe it with POST /v1/audio/transcriptions and send the text"


class AudioInputError(ValueError):
    """A 400 for the client: the message says why and, when the model takes no audio, the transcription path."""


def audio_parts_of(content: Any) -> list[dict]:
    """The input_audio payloads ({"data", "format"}) of a message's content parts."""
    found = []
    for part in content if isinstance(content, list) else []:
        if isinstance(part, dict) and part.get("type") == "input_audio" and isinstance(part.get("input_audio"), dict):
            found.append(part["input_audio"])
    return found


def _checked(payload: dict, audio: Any) -> dict:
    fmt = str(payload.get("format") or "").lower()
    if fmt not in _SUFFIX:
        raise AudioInputError(f"input_audio.format must be one of {', '.join(sorted(_SUFFIX))}")
    limit = float(audio.native_input_max_mb) * 1024 * 1024
    data = str(payload.get("data") or "")
    if len(data) * 3 / 4 > limit + 4:
        raise AudioInputError(f"input_audio: larger than {float(audio.native_input_max_mb):g} MB")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AudioInputError("input_audio.data is not valid base64") from exc
    with tempfile.TemporaryDirectory(prefix="carlegid-audio-") as folder:
        path = Path(folder) / f"input{_SUFFIX[fmt]}"
        path.write_bytes(raw)
        try:
            meta = probe(path, float(audio.native_input_max_s), float(audio.native_input_max_mb))
        except AudioRejected as exc:
            raise AudioInputError(f"input_audio: {exc}") from exc
    return {"data": data, "format": AUDIO_FORMATS[_SUFFIX[fmt]], "duration_s": meta["duration_s"]}


async def attach(body: dict, messages: list[dict], audio: Any, model: Any) -> None:
    """Puts the checked native audio on the matching user messages (in place); raises AudioInputError. Off, or no
    input_audio part: nothing changes."""
    if not getattr(audio, "native_input", False):
        return
    items = body.get("input") if isinstance(body.get("input"), list) else []
    users = [item for item in items if isinstance(item, dict) and (item.get("type") or "message") == "message"
             and item.get("role") not in ("assistant", "system", "developer")]
    found = [audio_parts_of(item.get("content")) for item in users]
    if not any(found):
        return
    path, why = route(audio, model)
    if path != NATIVE:
        raise AudioInputError(f"input_audio is not available for {getattr(model, 'name', '')} ({why}): "
                              f"{TRANSCRIPTION_HINT}")
    targets = [m for m in messages if m.get("role") == "user"]
    for message, payloads in zip(targets, found):
        if payloads:
            message["audio"] = [await asyncio.to_thread(_checked, payload, audio) for payload in payloads]
