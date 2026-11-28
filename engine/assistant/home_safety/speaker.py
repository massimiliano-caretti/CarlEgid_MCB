"""
A WAV said aloud on THIS computer's speakers (HS5: the voice check speaks in the room, not in a browser tab). The
best free player per OS, nothing installed:

  Linux    ffmpeg to PulseAudio / PipeWire ("-f pulse"), else ALSA ("-f alsa default"); the WAV goes through stdin
  macOS    afplay on a temporary file
  Windows  PowerShell's System.Media.SoundPlayer on a temporary file
A temporary file lives only while it plays (deleted after, in every case). play() raises SpeakerError with the
reason when no player worked.
"""

from __future__ import annotations

import asyncio
import os
import platform
import tempfile
from pathlib import Path

TIMEOUT_S = 30.0


class SpeakerError(RuntimeError):
    pass


def _ffmpeg() -> str | None:
    from engine.formats.audio.decode import find_ffmpeg

    return find_ffmpeg()


def players(system: str | None = None) -> list[tuple[list[str], bool]]:
    """(argument list, True = the WAV on stdin / False = "{file}" in the list), best first."""
    system = system or platform.system()
    if system == "Linux":
        ffmpeg = _ffmpeg()
        if not ffmpeg:
            return []
        base = [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
        return [([*base, "-f", "pulse", "CarlEgid"], True), ([*base, "-f", "alsa", "default"], True)]
    if system == "Darwin":
        return [(["afplay", "{file}"], False)]
    if system == "Windows":
        script = "(New-Object System.Media.SoundPlayer '{file}').PlaySync()"
        return [(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], False)]
    return []


async def _run(args: list[str], data: bytes | None) -> tuple[int, str]:
    from engine.core.platform import spawn as spawn_child
    from engine.core.platform.os_support import new_session_options
    from engine.core.platform.processes import terminate_process_group

    process = await spawn_child.start(*args, stdin=asyncio.subprocess.PIPE if data is not None else
                                      asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                      stderr=asyncio.subprocess.PIPE, **new_session_options())
    try:
        _, err = await asyncio.wait_for(process.communicate(data), TIMEOUT_S)
    except asyncio.TimeoutError:
        await terminate_process_group(process)
        return 124, "timed out"
    except asyncio.CancelledError:
        await asyncio.shield(terminate_process_group(process))
        raise
    return process.returncode or 0, (err or b"").decode("utf-8", "replace")[-300:]


async def play(wav: bytes) -> str:
    """Plays the WAV; the player that worked (its program name)."""
    found = players()
    if not found:
        raise SpeakerError("no audio player on this computer (Linux needs ffmpeg)")
    errors = []
    for args, on_stdin in found:
        if on_stdin:
            code, text = await _run(args, wav)
        else:
            handle, name = tempfile.mkstemp(prefix="carlegid_check_", suffix=".wav")
            try:
                with os.fdopen(handle, "wb") as out:
                    out.write(wav)
                code, text = await _run([part.replace("{file}", name) for part in args], None)
            finally:
                Path(name).unlink(missing_ok=True)
        if code == 0:
            return Path(args[0]).name
        errors.append(text.strip() or f"exit {code}")
    raise SpeakerError("the speakers did not play: " + "; ".join(errors)[-300:])


__all__ = ["SpeakerError", "play", "players"]
