"""
GRK-19, a video at a chosen resolution (engine/tools/media/video_resize.py): the short side is the resolution (a
portrait video stays portrait), keep / pad / crop give the asked size with square pixels, the audio is copied (same
length), the original is never touched and a second copy gets a free name; the Media studio offers it as an operation
of the Video tab and the chat finds the tool by its words only.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess

import pytest

from engine.agents.tool_choice.tool_selector.keywords import keyword_tool_names
from engine.api.media_studio.operations import OPERATIONS, arguments
from engine.tools.media.video_editing import probe_media
from engine.tools.media.video_resize import RESOLUTIONS, filter_chain, resize, target_size

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg missing")


def test_the_short_side_is_the_resolution_and_the_frame_is_even():
    assert target_size(1920, 1080, 720, "keep") == (1280, 720)
    assert target_size(1080, 1920, 720, "keep") == (720, 1280)            # portrait stays portrait
    assert target_size(1440, 1080, 720, "keep") == (960, 720)             # 4:3 kept, no bars
    assert target_size(1001, 563, 480, "keep")[0] % 2 == 0
    assert target_size(1440, 1080, 1080, "pad") == (1920, 1080)
    assert target_size(1080, 1350, 1080, "crop") == (1080, 1920)
    with pytest.raises(ValueError):
        target_size(0, 0, 720, "keep")
    assert "pad=1920:1080" in filter_chain(1920, 1080, "pad") and "crop=1920:1080" in filter_chain(1920, 1080, "crop")
    assert set(RESOLUTIONS) == {"480p", "720p", "1080p", "1440p", "2160p"}


@needs_ffmpeg
@pytest.mark.parametrize("fit,size", [("keep", (960, 720)), ("pad", (1280, 720)), ("crop", (1280, 720))])
def test_a_copy_at_the_resolution_keeps_audio_and_length(tmp_path, fit, size):
    source = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x480:rate=25:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", "-metadata", "comment=AI generated", str(source)], check=True)
    before = source.read_bytes()
    output, got, original = asyncio.run(resize(source, "720p", fit))
    info = asyncio.run(probe_media(output))
    assert got == size and (info.width, info.height) == size and original == (640, 480)
    assert info.has_audio and abs(info.duration - 2.0) < 0.15 and abs(info.fps - 25) < 0.01
    assert output.name == "clip_720p.mp4" and source.read_bytes() == before
    tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", "-of", "csv=p=0",
                           str(output)], capture_output=True, text=True).stdout
    assert "AI generated" in tags                                         # the AI mark travels with the copy
    second, _, _ = asyncio.run(resize(source, "720p", fit))
    assert second != output and second.exists() and output.exists()


@needs_ffmpeg
def test_a_bad_choice_leaves_nothing_behind(tmp_path):
    source = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=1",
                    "-pix_fmt", "yuv420p", str(source)], check=True)
    for resolution, fit in (("999p", "keep"), ("720p", "stretch")):
        with pytest.raises(ValueError):
            asyncio.run(resize(source, resolution, fit))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.mp4"]


def test_the_studio_operation_and_the_words_that_find_the_tool():
    operation = OPERATIONS["video_resize"]
    assert operation.tool == "resize_video" and operation.tab == "video" and operation.gpu == ""
    built = arguments(operation, {"resolution": "1080p", "fit": "pad", "ignored": "x"}, {"file": "/v/a.mp4"})
    assert built == {"resolution": "1080p", "fit": "pad", "path": "/v/a.mp4"}
    for text in ("ridimensiona questo video a 1080p", "resize the video to 720p", "porta il filmato in 4k"):
        assert "resize_video" in keyword_tool_names(text), text
    for text in ("fammi un video di un gatto", "che risoluzione ha il mio monitor?"):
        assert "resize_video" not in keyword_tool_names(text), text
