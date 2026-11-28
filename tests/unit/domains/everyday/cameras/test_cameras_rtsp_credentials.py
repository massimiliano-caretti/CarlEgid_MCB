"""
RTSP camera credentials never reach a command line (TODO I176; docs/AGENT_REVIEW_2026-10-10.md 1.1).

An authenticated stream URL is opened in this process by PyAV (cameras/feed.py) and fed as NUT through ffmpeg's
stdin, so /proc/<pid>/cmdline and ps show "-f nut -i pipe:0" instead of "rtsp://user:password@...". No real camera:
the "camera" is a synthetic clip (ffmpeg lavfi), opened in place of the credentialed URL by a patched opener, and
every child argv is recorded. Checked: the argv is clean for the snapshot / clip / motion / live view commands,
the outputs are identical to ffmpeg reading the same source directly, the camera's failure is reported (masked),
nothing secret is logged, and a timeout / cancellation kills the child and closes the PyAV containers (R11.5).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import time

import pytest

from engine.core.platform import spawn
from engine.domains.everyday.cameras import feed as camera_feed
from engine.domains.everyday.cameras import ffmpeg as ff

FFMPEG = shutil.which("ffmpeg")
av = pytest.importorskip("av")
SECRET = "s3cr3t-Pa55"
URL = f"rtsp://admin:{SECRET}@192.168.1.20:554/stream1"
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("ffmpeg not installed")
    path = tmp_path_factory.mktemp("camera") / "camera.mp4"
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=3:size=160x120:rate=10", "-f", "lavfi", "-i", "sine=duration=3",
                    "-pix_fmt", "yuv420p", "-shortest", str(path)], check=True, timeout=60)
    return path


class SlowSource:
    """A PyAV input that delivers a packet every `delay` seconds (a live camera) and records its close()."""

    def __init__(self, real, delay):
        self.real, self.delay, self.closed = real, delay, False

    @property
    def streams(self):
        return self.real.streams

    def demux(self, *streams):
        for packet in self.real.demux(*streams):
            time.sleep(self.delay)
            yield packet

    def close(self):
        self.closed = True
        self.real.close()


@pytest.fixture()
def camera(monkeypatch, source):
    """The credentialed URL opens the synthetic clip; records the opener's calls, every argv and every source."""
    seen = {"argv": [], "opened": [], "sources": [], "processes": [], "delay": 0.0}
    real_open, real_exec = av.open, spawn.start

    def fake_open(target, *args, **kwargs):
        if isinstance(target, str) and target == URL:
            seen["opened"].append(kwargs)
            container = SlowSource(real_open(str(source)), seen["delay"])
            seen["sources"].append(container)
            return container
        return real_open(target, *args, **kwargs)

    async def recording_exec(*argv, **kwargs):
        seen["argv"].append([str(a) for a in argv])
        process = await real_exec(*argv, **kwargs)
        seen["processes"].append(process)
        return process

    monkeypatch.setattr(av, "open", fake_open)
    monkeypatch.setattr(spawn, "start", recording_exec)                  # ffmpeg is started off the loop
    return seen


def _clean(argv_list):
    return argv_list and all(SECRET not in a and "admin:" not in a for argv in argv_list for a in argv)


# --------------------------------------------------------------------------- #
# The argument list
# --------------------------------------------------------------------------- #

def test_prepare_moves_the_credentialed_input_off_the_command_line(tmp_path):
    for args in (ff.snapshot_args("ffmpeg", URL, tmp_path / "a.jpg", "udp"),
                 ff.clip_args("ffmpeg", URL, tmp_path / "c.mp4", 5, "udp"),
                 ff.gray_args("ffmpeg", URL, 4, 2.0, "udp"), ff.live_args("ffmpeg", URL, transport="udp")):
        prepared, feed = camera_feed.prepare(args)
        assert feed is not None and feed.transport == "udp" and SECRET not in " ".join(prepared)
        assert "-rtsp_transport" not in prepared and prepared[prepared.index("-i") - 2:][:4] == camera_feed.PIPE_INPUT
        assert prepared[-1] == args[-1] and SECRET not in repr(feed)
    for args in (ff.snapshot_args("ffmpeg", "rtsp://192.168.1.20/s", tmp_path / "a.jpg"),
                 ff.snapshot_args("ffmpeg", "/tmp/x.mp4", tmp_path / "a.jpg", seek=1.0),
                 ["ffmpeg", "-f", "v4l2", "-i", "/dev/video0", "-f", "rawvideo", "pipe:1"]):
        assert camera_feed.prepare(args) == (args, None)                   # unauthenticated / local: unchanged
    with pytest.raises(camera_feed.CredentialLeak):
        camera_feed.prepare(["ffmpeg", "-i", "/tmp/x.mp4", "-metadata", f"comment={URL}", "out.mp4"])
    with pytest.raises(ff.FfmpegError, match="refused"):
        asyncio.run(ff.run(["ffmpeg", "-i", "x", "-headers", URL, "pipe:1"], 5))


# --------------------------------------------------------------------------- #
# Real ffmpeg, synthetic camera
# --------------------------------------------------------------------------- #

@needs_ffmpeg
def test_outputs_identical_and_no_credential_in_any_argv(camera, source, tmp_path):
    async def scenario():
        direct, piped = tmp_path / "direct.jpg", tmp_path / "piped.jpg"
        await ff.produce(ff.snapshot_args(FFMPEG, str(source), direct), direct, 30)
        await ff.produce(ff.snapshot_args(FFMPEG, URL, piped, "udp"), piped, 30)
        gray_direct = await ff.run(ff.gray_args(FFMPEG, str(source), 3, 2.0), 30)
        gray_piped = await ff.run(ff.gray_args(FFMPEG, URL, 3, 2.0), 30)
        clip = tmp_path / "clip.mp4"
        await ff.produce(ff.clip_args(FFMPEG, URL, clip, 1.0), clip, 30)
        return direct, piped, gray_direct, gray_piped, clip

    direct, piped, gray_direct, gray_piped, clip = asyncio.run(scenario())
    assert piped.read_bytes() == direct.read_bytes() and piped.read_bytes()[:2] == b"\xff\xd8"
    assert gray_piped == gray_direct and len(ff.split_frames(gray_piped)) == 3
    with av.open(str(clip)) as made, av.open(str(source)) as original:            # copied as sent: same codecs
        assert [s.codec_context.name for s in made.streams] == [s.codec_context.name for s in original.streams]
        assert 0.8 <= float(made.duration) / 1_000_000 <= 1.5
    assert _clean(camera["argv"]) and sum("pipe:0" in argv for argv in camera["argv"]) == 3
    assert camera["opened"][0]["options"] == {"rtsp_transport": "udp"} and camera["opened"][1]["options"] == {
        "rtsp_transport": "tcp"}
    assert all(s.closed for s in camera["sources"])                     # every PyAV input closed
    assert all(p.returncode is not None for p in camera["processes"])   # every child reaped


@needs_ffmpeg
def test_camera_failure_is_reported_masked_and_never_logged(monkeypatch, caplog, tmp_path):
    def refusing_open(target, *args, **kwargs):
        raise av.error.HTTPUnauthorizedError(401, f"Server returned 401 Unauthorized for {target}")

    monkeypatch.setattr(av, "open", refusing_open)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ff.FfmpegError) as error:
        asyncio.run(ff.run(ff.snapshot_args(FFMPEG, URL, tmp_path / "a.jpg"), 30))
    assert "401" in str(error.value) and SECRET not in str(error.value) and "***@" in str(error.value)
    assert SECRET not in caplog.text and not (tmp_path / "a.jpg").exists()


@needs_ffmpeg
def test_timeout_kills_ffmpeg_and_closes_the_feed(camera, tmp_path):
    camera["delay"] = 0.2                                               # a stream slower than the deadline
    with pytest.raises(ff.FfmpegError, match="no answer"):
        asyncio.run(ff.run(ff.gray_args(FFMPEG, URL, 1000, 2.0), 1.0))
    assert camera["sources"][0].closed and camera["processes"][0].returncode is not None
    assert _clean(camera["argv"])


@needs_ffmpeg
def test_cancellation_kills_ffmpeg_and_closes_the_feed(camera, monkeypatch):
    camera["delay"] = 0.05
    feeds = []
    real_prepare = ff.prepare

    def recording_prepare(args):
        prepared, feed = real_prepare(args)
        feeds.append(feed)
        return prepared, feed

    monkeypatch.setattr(ff, "prepare", recording_prepare)

    async def scenario():
        task = asyncio.create_task(ff.run(ff.gray_args(FFMPEG, URL, 1000, 2.0), 60))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert camera["processes"][0].returncode is not None and camera["sources"][0].closed
    assert feeds[0].closed and not feeds[0]._thread.is_alive() and _clean(camera["argv"])


@needs_ffmpeg
def test_live_view_streams_without_credentials_and_closes_the_feed(camera):
    from engine.api.routes.devices import security_cameras

    camera["delay"] = 0.02

    async def scenario():
        stream = security_cameras._stream(ff.live_args(FFMPEG, URL, fps=5, width=160), 30)
        first = await stream.__anext__()
        await stream.aclose()                                           # the page closes
        return first

    assert asyncio.run(scenario()).startswith(b"--" + ff.LIVE_BOUNDARY.encode())
    assert _clean(camera["argv"]) and camera["sources"][0].closed
    assert camera["processes"][0].returncode is not None and not security_cameras._live
