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


# ---------------------------------------------------------------------------
# A closer look at a range (A63-12, engine/tools/media/video_inspect.py)
# ---------------------------------------------------------------------------

def test_a_range_is_read_in_seconds_or_minutes():
    from engine.tools.media import video_inspect

    assert video_inspect.parse_range("7-9") == (7.0, 9.0)
    assert video_inspect.parse_range("1:05 - 1:12.5") == (65.0, 72.5)
    assert video_inspect.parse_range("soon") is None and video_inspect.parse_range("1-2-3") is None
    assert video_inspect.fine_stamp(67.32) == "01:07.32"


def test_the_changes_come_first_within_the_budget():
    from engine.tools.media import video_inspect

    assert video_inspect.range_moments(6.0, 9.0, [7.32, 7.36], 4) == [6.75, 7.32, 7.36, 8.25]
    assert video_inspect.range_moments(0.0, 4.0, [0.5, 1.0, 1.5, 2.0], 2) == [0.5, 1.5]


def _flash(path: Path) -> None:
    """10 s of grey at 25 fps with ONE red frame at 7.32 s (frame 183), and a tone."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=160x120:d=10:r=25",
                    "-f", "lavfi", "-i", "sine=f=440:d=10",
                    "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=red:t=fill:enable='eq(n,183)'",
                    "-c:v", "libx264", "-g", "250", "-c:a", "aac", "-shortest", str(path)], check=True)


def _look(tmp_path, monkeypatch, arguments: dict, video: VideoSettings | None = None):
    async def no_download(context, quality):
        return ""

    from engine.assistant.speech import model_download

    monkeypatch.setattr(model_download, "ensure_speech_model", no_download)
    monkeypatch.setattr(understanding, "resolve_code_path", lambda raw, context: Path(raw))
    clip = tmp_path / "flash.mp4"
    if not clip.exists():
        _flash(clip)
    (tmp_path / "ws").mkdir(exist_ok=True)
    seen: list = []
    calls: list = []

    async def describe(path, prompt):                 # a fake recognizer: it tells what the decoded frame shows
        from PIL import Image

        calls.append(path.name)
        red, green, blue = Image.open(path).convert("RGB").resize((1, 1)).getpixel((0, 0))
        return "a red flash fills the frame" if red > 150 and green < 100 else "a plain grey frame"

    context = _context(tmp_path, video or VideoSettings(), seen)
    context.services.vision = SimpleNamespace(describe_path=describe)
    context.services.stt = SimpleNamespace(transcribe_segments=lambda data, language, **options: [(0.4, 1.0, "via")])
    result = asyncio.run(understanding.AnalyzeVideoTool().run({"path": str(clip), "quality": "fast", **arguments},
                                                              context))
    return result, calls


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
def test_the_timeline_misses_the_flash_and_a_closer_look_finds_it(tmp_path, monkeypatch):
    result, calls = _look(tmp_path, monkeypatch, {})
    assert result.ok and "red" not in result.output and len(calls) == 3     # 1 frame / 20 s, at least 3: missed
    result, calls = _look(tmp_path, monkeypatch, {"range": "6-9"})
    assert result.ok, result.output
    assert "[00:07.32] SEEN: a red flash fills the frame" in result.output
    assert "[00:06.40] SAID: “via”" in result.output              # the speech of the range, at its absolute time
    assert len(calls) <= 6                                          # model-call budget: 7 = 6 frames + 1 transcription
    assert "3.0 s decoded" in result.output
    assert list((tmp_path / "ws" / "scripts").iterdir()) == []      # scratch removed


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")
def test_a_look_outside_the_budget_or_the_video_is_refused(tmp_path, monkeypatch):
    result, calls = _look(tmp_path, monkeypatch, {"range": "0-10"}, VideoSettings(inspect_max_s=5))
    assert not result.ok and "decoding budget is 5 s" in result.output and calls == []
    result, calls = _look(tmp_path, monkeypatch, {"range": "8-14"})
    assert not result.ok and "not inside the video" in result.output and calls == []
    result, calls = _look(tmp_path, monkeypatch, {"range": "6-9"}, VideoSettings(inspect_max_calls=3))
    assert result.ok and len(calls) == 2 and "[00:07.32] SEEN: a red flash" in result.output
    result, calls = _look(tmp_path, monkeypatch, {"range": "later"})
    assert not result.ok and "range not understood" in result.output
