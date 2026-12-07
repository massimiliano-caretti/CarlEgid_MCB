"""
The length a generated video reports and the metadata of its soundtrack (TODO_LIST F067, F068):
  - generate_video probes the MP4 it made: the length told is the file's own, a file that differs from the frames asked
    by more than one frame gets a note; a ComfyUI run that fails or is interrupted gives a clear failure and no file;
    a conversion stopped half-way leaves no half-written MP4;
  - a soundtrack carries title / genre / comment (the muxed MP4 and its music file), its audio is checked with ffprobe
    against the video, and a silent end or an unplanned cut is told.
ComfyUI is never started (a fake run_comfy_workflow); ffmpeg runs for real on tiny synthetic files.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from engine.integrations.comfyui.comfyui_client import ComfyUIClient, ComfyUIError
from engine.tools.media import generation
from engine.tools.media import video as vt
from engine.tools.media import video_editing as ve
from tests.unit.tools.media.test_video_extend_audio import FakeComfy, fake_context, ffmpeg, make_video, run

needs_ffmpeg = pytest.mark.skipif(not ve.ffmpeg_available(), reason="ffmpeg not installed")


def tags(path: Path) -> dict[str, str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return {key.lower(): value for key, value in (json.loads(out).get("format", {}).get("tags") or {}).items()}


# ---------------------------------------------------------------------------
# F067: the real length of a generated video, interrupted runs
# ---------------------------------------------------------------------------

@needs_ffmpeg
def test_the_length_told_is_the_files_own(tmp_path):
    clip = make_video(tmp_path / "clip.mp4", duration=0.5)                       # 12 frames at 24 fps
    length, note = run(generation.checked_length(clip, 12, 24.0))
    assert length == "0.50 s, 12 frames at 24 fps" and note == ""
    length, note = run(generation.checked_length(clip, 13, 24.0))               # one frame off: within tolerance
    assert note == ""
    length, note = run(generation.checked_length(clip, 49, 24.0))
    assert length.startswith("0.50 s") and "49 frames were asked (2.04 s at 24 fps) but the file lasts 0.50 s" in note


def test_a_clip_that_stayed_webp_or_cannot_be_read_says_so(tmp_path):
    length, note = run(generation.checked_length(tmp_path / "video.webp", 49, 24.0))
    assert length == "2.0 s" and "not checked" in note
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    length, note = run(generation.checked_length(broken, 49, 24.0))
    assert length == "2.0 s" and "could not be checked" in note


@needs_ffmpeg
def test_generate_video_reports_the_probed_length(tmp_path, monkeypatch):
    comfy = FakeComfy()                                          # makes a 0.5 s clip whatever the frames asked
    monkeypatch.setattr(generation, "run_comfy_workflow", comfy)
    context, _ = fake_context(tmp_path)
    result = run(generation.GenerateVideoTool().run({"prompt": "a lighthouse"}, context))
    assert result.ok, result.output
    assert "Video generated (0.50 s, 12 frames at 24 fps)" in result.output
    assert "49 frames were asked" in result.output and "tell the person the real length" in result.output


def test_an_interrupted_comfyui_run_fails_clearly_and_leaves_no_file(tmp_path, monkeypatch):
    async def interrupted(context, workflow, start_image=None, uploads=None):
        (context.workspace / "outputs").mkdir(parents=True, exist_ok=True)
        raise ComfyUIError(ComfyUIClient._error_message(
            {"status_str": "error", "messages": [["execution_start", {}],
                                                 ["execution_interrupted", {"node_type": "KSampler"}]]}))

    monkeypatch.setattr(generation, "run_comfy_workflow", interrupted)
    context, _ = fake_context(tmp_path)
    result = run(generation.GenerateVideoTool().run({"prompt": "a lighthouse"}, context))
    assert not result.ok
    assert "Video NOT generated: the run was interrupted in ComfyUI at the node KSampler." in result.output
    assert "No video file was saved" in result.output
    assert list((context.workspace / "outputs").iterdir()) == []


def test_comfyui_error_messages():
    assert ComfyUIClient._error_message({"messages": [["execution_interrupted", {}]]}) == \
        "the run was interrupted in ComfyUI"
    assert ComfyUIClient._error_message(
        {"messages": [["execution_error", {"node_type": "VAEDecode", "exception_message": " OOM "}]]}) == "VAEDecode: OOM"
    assert ComfyUIClient._error_message({}) == "execution error in ComfyUI"


def test_a_conversion_stopped_half_way_leaves_no_half_mp4(tmp_path, monkeypatch):
    webp = tmp_path / "video_00001_.webp"
    webp.write_bytes(b"RIFF....WEBP")

    async def stopped(args, timeout_s=0, stdin_data=None):
        Path(args[-1]).write_bytes(b"half an mp4")                # ffmpeg had started writing
        raise asyncio.CancelledError()                            # the turn was stopped

    monkeypatch.setattr(ve, "run_command", stopped)
    with pytest.raises(asyncio.CancelledError):
        run(ve.ensure_mp4(webp, 24))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["video_00001_.webp"]


# ---------------------------------------------------------------------------
# F068: the soundtrack's metadata and its length checked on the file
# ---------------------------------------------------------------------------

def test_soundtrack_metadata_and_fit_notes():
    meta = vt.soundtrack_metadata("video_00001_", "music", "calm seaside sunset.")
    assert meta["title"] == "video 00001" and meta["genre"] == "instrumental cinematic soundtrack"
    assert meta["comment"].startswith("generated by CarlEgid / ACE-Step; audio: music; mood: calm seaside sunset.")
    assert "tags: instrumental cinematic soundtrack, calm seaside sunset, no vocals" in meta["comment"]
    spoken = vt.soundtrack_metadata("clip", "narration", "", narration=True, music=False)
    assert spoken == {"title": "clip", "genre": "spoken word",
                      "comment": "generated by CarlEgid, narration by Piper; audio: narration"}
    assert ve.metadata_args({"title": "a\nb", "genre": ""}) == ["-metadata", "title=a b"]

    assert vt.soundtrack_fit_notes(2.04, 24, 2.05, 5.0) == []                    # the planned margin, cut and faded
    assert vt.soundtrack_fit_notes(2.0, 24, 2.0, 1.0) == ["the music lasts 1.0s: the last 1.0s of the video have no music"]
    assert vt.soundtrack_fit_notes(2.0, 24, 2.0, 30.0) == ["the music (30.0s) was cut to the video's 2.0s, with a fade-out"]
    assert vt.soundtrack_fit_notes(2.0, 24, 2.5, None) == ["the audio track lasts 2.50s, longer than the video's 2.00s"]


@needs_ffmpeg
def test_a_soundtrack_carries_coherent_metadata_and_fits_the_video(tmp_path, monkeypatch):
    comfy = FakeComfy()
    monkeypatch.setattr(vt, "run_comfy_workflow", comfy)
    context, _ = fake_context(tmp_path)
    video = make_video(tmp_path / "sea_clip.mp4", duration=1.5)
    output, notes = run(vt.add_soundtrack(context, video, "music", mood="calm seaside sunset"))
    assert notes == []
    assert comfy.calls[0]["workflow"]["8"]["inputs"]["filename_prefix"] == "carlegid/soundtrack"
    video_s, audio_s = run(ve.stream_durations(output))
    assert audio_s <= video_s + 1 / 24 + 0.05 and abs(video_s - 1.5) < 0.05
    mp4 = tags(output)
    assert mp4["title"] == "sea clip" and mp4["genre"] == "instrumental cinematic soundtrack"
    assert mp4["comment"].startswith("generated by CarlEgid / ACE-Step; audio: music; mood: calm seaside sunset")
    music = next((context.workspace / "outputs").glob("soundtrack_*.mp3"))
    mp3 = tags(music)
    assert mp3["title"] == "sea clip soundtrack" and mp3["genre"] == mp4["genre"] and "ACE-Step" in mp3["comment"]
    assert not list((context.workspace / "outputs").glob(".*"))                  # no temporary file of the tagging


@needs_ffmpeg
def test_music_shorter_than_the_video_is_told(tmp_path, monkeypatch):
    async def short_music(context, workflow, start_image=None, uploads=None):
        target = context.workspace / "outputs" / "soundtrack_00001_.mp3"
        target.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=1", str(target))      # 1 s for a 3 s video
        return [target]

    monkeypatch.setattr(vt, "run_comfy_workflow", short_music)
    context, _ = fake_context(tmp_path)
    video = make_video(tmp_path / "long.mp4", duration=3)
    output, notes = run(vt.add_soundtrack(context, video, "music", mood="storm"))
    assert len(notes) == 1 and notes[0].startswith("the music lasts 1.0s: the last 2.0s of the video have no music")
    video_s, audio_s = run(ve.stream_durations(output))
    assert audio_s <= video_s + 0.1                                              # padded with silence, never longer
