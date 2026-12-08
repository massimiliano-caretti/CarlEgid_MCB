"""
PERF1: the tools' children start off the event loop (core/platform/spawn.start), never by uvloop's fork of the whole
engine on the loop's thread (about 40 ms of stall each at 1 GB): every ffmpeg / ffprobe step of the video and audio
editing, a MIDI's MP3, a /v1/audio/speech conversion, the font lookups of the document tools and the headless
browser of the web tools. asyncio's create_subprocess_exec / _shell are made to fail here.
"""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import wave

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the thread start is POSIX only (Windows keeps asyncio's)")
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg on this computer")


@pytest.fixture
def no_loop_fork(monkeypatch):
    async def refused(*args, **kwargs):
        raise AssertionError("a tool's child was started by asyncio on the loop, not by spawn.start")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", refused)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", refused)


def _wav(seconds: float = 0.2, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\0\0" * int(seconds * rate))
    return buffer.getvalue()


def test_the_editing_tools_run_command_feeds_reads_and_times_out_off_the_loop(no_loop_fork):
    from engine.tools.media.video_editing import run_command

    async def scenario():
        fed = await run_command(["sh", "-c", "tr a-z A-Z; echo note >&2; exit 5"], 30, b"frames")
        quiet = await run_command(["sh", "-c", "echo plain"], 30)
        late = await run_command(["sh", "-c", "sleep 30"], 0.3)
        return fed, quiet, late
    fed, quiet, late = asyncio.run(scenario())
    assert fed == (5, "FRAMES", "note\n") and quiet == (0, "plain\n", "")
    assert late[0] == -1 and "timed out" in late[2]


@needs_ffmpeg
def test_ffmpeg_conversions_of_the_speech_api_and_a_midi_rendering_start_off_the_loop(no_loop_fork, tmp_path):
    from engine.api.compat.audio_formats import convert
    from engine.tools.media.midi import _encode_mp3

    wav = tmp_path / "piece.wav"
    wav.write_bytes(_wav())

    async def scenario():
        return await convert(_wav(), "mp3"), await _encode_mp3(wav, tmp_path / "piece.mp3")
    mp3, (encoded, reason) = asyncio.run(scenario())
    assert mp3[:3] == b"ID3" or mp3[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
    assert encoded == tmp_path / "piece.mp3" and encoded.stat().st_size > 0 and reason == ""


def test_the_document_tools_font_lookups_start_off_the_loop(no_loop_fork, monkeypatch):
    from engine.tools.files import documents

    started = []

    async def start(*argv, **kwargs):
        started.append(argv[0])
        raise FileNotFoundError(argv[0])               # neither program here: the fallbacks answer
    monkeypatch.setattr(documents.spawn, "start", start)
    monkeypatch.setattr(documents, "_font_families_without_fontconfig", lambda: ["Noto Sans"])

    async def scenario():
        return await documents.installed_font_families(), await documents.font_known_to_lualatex("TeX Gyre Pagella")
    assert asyncio.run(scenario()) == (["Noto Sans"], False) and started == ["fc-list", "luaotfload-tool"]


def test_the_indexing_ocr_runs_off_the_loop_and_a_stopped_page_leaves_no_child(no_loop_fork, monkeypatch, tmp_path):
    """Every scanned page is a pdftoppm and a tesseract (knowledge/ocr.py); a stopped indexing kills and reaps it."""
    from engine.core.platform import spawn
    from engine.core.platform.os_support import pid_alive
    from engine.knowledge import ocr

    program = tmp_path / "fake-tesseract"
    program.write_text("#!/bin/sh\nprintf 'List of available languages (3):\\neng\\nosd\\nita\\n'\n")
    program.chmod(0o755)
    monkeypatch.setattr(ocr, "_LANGUAGES", {})
    started = []
    real_start = spawn.start

    async def start(*argv, **kwargs):
        child = await real_start(*argv, **kwargs)
        started.append(child)
        return child
    monkeypatch.setattr(ocr.spawn, "start", start)

    async def scenario():
        languages = await ocr.tesseract_languages(str(program))
        read = await ocr._run(["sh", "-c", "echo page text"], 30)
        failed = await ocr._run(["sh", "-c", "echo broken >&2; exit 2"], 30)
        stopped = asyncio.create_task(ocr._run(["sh", "-c", "sleep 30"], 30))
        await asyncio.sleep(0.3)
        stopped.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopped
        return languages, read, failed
    languages, read, failed = asyncio.run(scenario())
    assert sorted(languages) == ["eng", "ita"]                                        # osd is never a language
    assert read == (0, "page text\n") and failed == (2, "broken\n")
    assert not pid_alive(started[-1].pid)              # killed and reaped at once: no zombie left (kill(pid, 0))
    assert started[-1].returncode is not None
