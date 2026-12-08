"""A second transcription of the same file never replaces the first transcript (outputs are the user's)."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.tools.media.generation import TranscribeAudioTool


class FakeStt:
    def __init__(self):
        self.count = 0

    def transcribe(self, data, language):
        self.count += 1
        return f"text {self.count}"


def test_second_transcript_gets_a_new_name(tmp_path):
    audio = tmp_path / "talk.wav"
    audio.write_bytes(b"RIFF....WAVE")
    workspace = tmp_path / "workspace"

    async def status(_text):
        return None

    context = SimpleNamespace(services=SimpleNamespace(stt=FakeStt()), workspace=workspace, status=status)
    tool = TranscribeAudioTool()
    first = asyncio.run(tool.run({"path": str(audio)}, context))
    second = asyncio.run(tool.run({"path": str(audio)}, context))
    names = sorted(p.name for p in (workspace / "outputs").iterdir())
    assert names == ["talk_transcript.txt", "talk_transcript_2.txt"], names
    assert (workspace / "outputs" / "talk_transcript.txt").read_text() == "text 1"
    assert first.files != second.files


def test_text_to_audio_checks_the_format_and_delivers_the_wav_without_ffmpeg(tmp_path, monkeypatch):
    from engine.tools.media.generation import TextToAudioTool

    async def status(_text):
        return None

    async def no_ffmpeg(*args, **kwargs):
        raise FileNotFoundError("ffmpeg")

    workspace = tmp_path / "workspace"
    tts = SimpleNamespace(synthesize=lambda text, voice: b"RIFF....WAVE")
    context = SimpleNamespace(services=SimpleNamespace(tts=tts), workspace=workspace, status=status)
    wrong = asyncio.run(TextToAudioTool().run({"text": "ciao", "format": "/../../x"}, context))
    assert not wrong.ok and "unknown audio format" in wrong.output
    from engine.core.platform import spawn
    monkeypatch.setattr(spawn, "start", no_ffmpeg)                     # ffmpeg starts off the loop (PERF1)
    result = asyncio.run(TextToAudioTool().run({"text": "ciao", "filename": "hello"}, context))
    assert result.ok and "Conversion failed" in result.output
    assert (workspace / "outputs" / "hello.wav").read_bytes() == b"RIFF....WAVE"
