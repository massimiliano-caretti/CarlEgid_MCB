"""
analyze_video watching and listening (engine/tools/media/video_watch.py, settings.video; the owner, 2026-10-27:
"analyse a video, its images AND its audio"): frames in the middle of the shots, the speech with its times and the
sounds woven into one timeline; off = the tool as before.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import VideoSettings
from engine.tools.media import understanding, video_watch

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


async def _quiet(*args, **kwargs):
    return None


def test_one_frame_in_the_middle_of_each_shot():
    assert video_watch.pick_moments(10.0, [2.0, 7.0], 3) == [1.0, 4.5, 8.5]


def test_more_shots_than_frames_keeps_the_longest_and_a_flash_is_never_a_shot():
    cuts = [1.0, 1.2, 5.0, 6.0, 9.0]                  # 1.0-1.2 is a flash
    assert video_watch.pick_moments(10.0, cuts, 2) == [3.1, 7.5]


def test_fewer_shots_than_frames_splits_the_longest_stretch():
    assert video_watch.pick_moments(40.0, [10.0], 3) == [5.0, 17.5, 32.5]
    assert video_watch.pick_moments(40.0, [], 4) == [5.0, 15.0, 25.0, 35.0]   # no cut: the fixed steps of before


def test_equal_neighbouring_sounds_are_one_span():
    found = [(0.0, 10.0, ["Music"]), (10.0, 20.0, ["Music"]), (20.0, 30.0, ["Laughter"]), (40.0, 50.0, ["Laughter"])]
    assert video_watch.join_equal(found) == [(0.0, 20.0, ["Music"]), (20.0, 30.0, ["Laughter"]),
                                             (40.0, 50.0, ["Laughter"])]


def test_the_timeline_is_in_time_order_and_the_speech_is_capped():
    text, cut = video_watch.weave([(5.0, "a red  wall"), (65.0, "a dog")], [(3.0, 4.0, "hello"), (66.0, 67.0, "x" * 50)],
                                  [(0.0, 20.0, ["Music"])], max_speech_chars=20)
    assert text.splitlines() == ["[00:00-00:20] SOUNDS: Music", "[00:03] SAID: “hello”",
                                 "[00:05] SEEN: a red wall", "[01:05] SEEN: a dog"]
    assert cut


def test_the_sounds_need_the_model(tmp_path):
    settings = SimpleNamespace(video=VideoSettings(sound_events=True), paths=SimpleNamespace(models_dir=tmp_path))
    assert not video_watch.sound_model_present(settings)
    assert asyncio.run(video_watch.sound_events(tmp_path / "v.mp4", settings)) == []


def _three_shots(path: Path) -> None:
    """2 s red, 3 s blue, 2 s green, with a tone: shots 0-2, 2-5, 5-7."""
    colours = "".join(f"color=c={colour}:s=160x120:d={seconds}:r=25[v{index}];"
                      for index, (colour, seconds) in enumerate((("red", 2), ("blue", 3), ("green", 2))))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex",
                    colours + "[v0][v1][v2]concat=n=3:v=1:a=0[v];sine=f=440:d=7[a]", "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-g", "250", "-c:a", "aac", str(path)], check=True)


def _context(tmp_path, video: VideoSettings, seen: list):
    async def describe(path, prompt):
        seen.append(path.name)
        return f"frame {len(seen)}"

    stt = SimpleNamespace(transcribe=lambda data, language, **options: "plain words",
                          transcribe_segments=lambda data, language, **options: [(2.5, 3.5, "ciao"), (5.5, 6.0, "ecco")])
    settings = SimpleNamespace(video=video, paths=SimpleNamespace(models_dir=tmp_path / "models"))
    services = SimpleNamespace(vision=SimpleNamespace(describe_path=describe), stt=stt, settings=settings)
    return SimpleNamespace(workspace=tmp_path / "ws", status=_quiet, services=services)


def _run(tmp_path, monkeypatch, video: VideoSettings) -> tuple[str, list]:
    async def no_download(context, quality):
        return ""

    from engine.assistant.speech import model_download

    monkeypatch.setattr(model_download, "ensure_speech_model", no_download)
    monkeypatch.setattr(understanding, "resolve_code_path", lambda raw, context: Path(raw))
    clip = tmp_path / "clip.mp4"
    if not clip.exists():
        _three_shots(clip)
    (tmp_path / "ws").mkdir(exist_ok=True)
    seen: list = []
    result = asyncio.run(understanding.AnalyzeVideoTool().run({"path": str(clip), "quality": "fast"},
                                                              _context(tmp_path, video, seen)))
    assert result.ok, result.output
    return result.output, seen


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
def test_the_frames_follow_the_shots_and_the_speech_keeps_its_times(tmp_path, monkeypatch):
    cuts = asyncio.run(video_watch.scene_cuts(_clip(tmp_path), tmp_path, 0.3, tmp_path))
    assert [round(cut) for cut in cuts] == [2, 5]
    output, seen = _run(tmp_path, monkeypatch, VideoSettings(scene_frames=True, timed_transcript=True))
    assert len(seen) == 3                                       # the frame budget of before (7 s: 3 frames)
    lines = output.split("TIMELINE")[1].splitlines()[1:]
    assert lines == ["[00:01] SEEN: frame 1", "[00:02] SAID: “ciao”", "[00:03] SEEN: frame 2",
                     "[00:05] SAID: “ecco”", "[00:06] SEEN: frame 3"]
    assert list((tmp_path / "ws" / "scripts").iterdir()) == []      # scratch removed


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
def test_off_the_tool_answers_as_before(tmp_path, monkeypatch):
    output, seen = _run(tmp_path, monkeypatch, VideoSettings())
    assert "WHAT IS SEEN (key frames):\n[00:01] frame 1\n[00:03] frame 2\n[00:05] frame 3" in output
    assert "WHAT IS HEARD (transcript):\nplain words" in output and "TIMELINE" not in output


def _clip(tmp_path: Path) -> Path:
    clip = tmp_path / "clip.mp4"
    if not clip.exists():
        _three_shots(clip)
    return clip
