"""
Frames -> delivered files of a 3D scene (engine/formats/scene3d/render.py): broken and temporary frames removed before
a resume, the ffmpeg command (H.264, yuv420p, even size, +faststart, quality by preset), and a real delivery of three
tiny frames: MP4 + poster in outputs/, both carrying the AI-generated mark (engine/storage/ai_mark.py), the frames
removed unless kept.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.formats.scene3d import render


def _png(path: Path, shade: int) -> None:
    from PIL import Image

    Image.new("RGB", (34, 20), (shade, 120, 200)).save(path)


def test_broken_and_temporary_frames_are_removed(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    _png(frames / "frame_0001.png", 10)
    whole = (frames / "frame_0001.png").read_bytes()
    (frames / "frame_0002.png").write_bytes(whole[:-20])            # cut mid-write
    (frames / "part_0003.png").write_bytes(whole)
    assert render.tidy_frames(frames) == 2
    assert sorted(p.name for p in frames.iterdir()) == ["frame_0001.png"]
    assert render.tidy_frames(tmp_path / "missing") == 0


def test_a_black_lower_half_is_found_and_later_frames_dropped(tmp_path):
    from PIL import Image

    frames = tmp_path / "frames"
    frames.mkdir()
    good = Image.new("RGB", (320, 180), (150, 170, 190))
    good.save(frames / "frame_0001.png")
    black = good.copy()
    black.paste((1, 1, 2), (0, 90, 320, 180))                   # sky kept, ground and sea black
    for frame in (2, 3):
        black.save(frames / f"frame_{frame:04d}.png")
    dark_sunset = Image.new("RGB", (320, 180), (40, 22, 12))
    dark_sunset.save(frames / "frame_0004.png")
    assert render.black_frame(frames, 1) == "" and render.black_frame(frames, 4) == ""
    assert "came out black" in render.black_frame(frames, 2) and render.black_frame(frames, 9) == ""
    assert render.drop_frames_from(frames, 2) == 3
    assert sorted(p.name for p in frames.iterdir()) == ["frame_0001.png"]


def test_the_encode_command():
    command = render.encode_command(Path("/j/frames"), 24, "high", Path("/o/v.mp4"))
    text = " ".join(command)
    assert "-c:v libx264 -preset slow -crf 17" in text and "-pix_fmt yuv420p" in text
    assert "-movflags +faststart" in text and "scale=trunc(iw/2)*2:trunc(ih/2)*2" in text
    assert "/j/frames/frame_%04d.png" in text and command[-1] == "/o/v.mp4"
    assert "-crf 19" in " ".join(render.encode_command(Path("f"), 24, "unknown", Path("v.mp4")))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
@pytest.mark.parametrize("keep", [False, True])
def test_a_delivery_is_marked_and_tidy(tmp_path, keep):
    from engine.storage import ai_mark

    job = tmp_path / "job"
    (job / "frames").mkdir(parents=True)
    for frame in (1, 2, 3):
        _png(job / "frames" / f"frame_{frame:04d}.png", 40 * frame)
    (job / "scene.glb").write_bytes(b"glTF")
    context = SimpleNamespace(workspace=tmp_path / "chat", services=None, conversation_id="c")
    plan = {"fps": 24, "quality": "preview", "frame_start": 1, "frame_end": 3, "outputs": {"poster": True}}
    done = asyncio.run(render.deliver(context, job, plan, "beach", keep_frames=keep))
    assert done.error == "" and done.video == tmp_path / "chat" / "outputs" / "beach.mp4" and done.size_bytes > 0
    assert done.poster.name == "beach_poster.png" and done.glb.name == "beach.glb"
    assert [path.name for path in done.files] == ["beach.mp4", "beach_poster.png", "beach.glb"]
    assert ai_mark.TEXT.encode() in done.video.read_bytes() and ai_mark.TEXT.encode() in done.poster.read_bytes()
    assert (job / "frames").exists() is keep


def test_without_ffmpeg_nothing_is_delivered(tmp_path, monkeypatch):
    monkeypatch.setattr(render.shutil, "which", lambda name: None)
    context = SimpleNamespace(workspace=tmp_path, services=None)
    plan = {"fps": 24, "quality": "preview", "frame_start": 1, "frame_end": 1}
    done = asyncio.run(render.deliver(context, tmp_path / "job", plan, "x"))
    assert done.error == "ffmpeg is not installed" and done.video is None and done.files == []
