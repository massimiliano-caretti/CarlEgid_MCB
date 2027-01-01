"""
ffmpeg for the cameras: every image / clip is produced by ffmpeg (found through the agent's dependency check), never
by the model. Commands are lists (no shell), outputs never overwrite an existing file (-n), errors are masked
(store.masked: no credential of a stream URL ever reaches the model or the log).

    snapshot_args   one JPEG / PNG frame of a stream (or of a clip at a given second)
    clip_args       N seconds of a stream copied as MP4 / MKV (no re-encoding: H.264 / H.265 as the camera sends)
    gif_args        a GIF export of a clip (fps / width reduced)
    gray_args       small grey frames (raw bytes) for the local motion check (motion.py)
    live_args       the MJPEG stream of the live view (multipart/x-mixed-replace, boundary "ffmpeg")
    hls_args        the HLS of a live view (a rolling index.m3u8 and its segments in a folder: hls.py)
    spawn()         starts ffmpeg (own session) from a worker thread (core/platform/spawn.py: under uvloop the fork on
                    the loop held it 50-450 ms); an input URL with credentials is opened in this process by PyAV
                    and fed through stdin (feed.py, I176): no credential ever appears in ffmpeg's argv / ps
    run()           runs one command with a timeout; the process (in its own session) and its children are killed
                    and reaped past the timeout AND when the caller is cancelled (engine stop, a deadline, a Stop);
                    the PyAV feed, if any, is stopped and its containers closed in every case
    produce()       run() for a command that writes `output`: refused when the file exists (ffmpeg's -n alone
                    exits 0 without writing), an error when ffmpeg wrote nothing
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.platform import spawn as spawn_child
from engine.core.platform.os_support import new_session_options
from engine.core.platform.processes import terminate_process_group
from engine.domains.everyday.cameras.feed import CredentialLeak, Feed, prepare
from engine.domains.everyday.cameras.store import masked

MOTION_WIDTH, MOTION_HEIGHT = 64, 36
LIVE_BOUNDARY = "ffmpeg"
HLS_PLAYLIST = "index.m3u8"
HLS_SEGMENT_S, HLS_LIST_SIZE = 2, 6               # 2-second segments, the last 6 listed (older ones deleted)
BASE = ["-hide_banner", "-loglevel", "error", "-nostdin"]


def _input(url: str, transport: str = "tcp", seek: float | None = None) -> list[str]:
    args = []
    if str(url).lower().startswith(("rtsp://", "rtsps://")):
        args += ["-rtsp_transport", "udp" if transport == "udp" else "tcp"]
    if seek is not None:
        args += ["-ss", f"{max(float(seek), 0.0):.3f}"]
    return args + ["-i", str(url)]


def snapshot_args(ffmpeg: str, url: str, output: Path, transport: str = "tcp", seek: float | None = None) -> list[str]:
    quality = ["-q:v", "2"] if output.suffix.lower() in (".jpg", ".jpeg") else []
    return [ffmpeg, *BASE, "-n", *_input(url, transport, seek), "-frames:v", "1", *quality, str(output)]


def clip_args(ffmpeg: str, url: str, output: Path, seconds: float, transport: str = "tcp") -> list[str]:
    extra = ["-movflags", "+faststart"] if output.suffix.lower() == ".mp4" else []
    return [ffmpeg, *BASE, "-n", *_input(url, transport), "-t", f"{float(seconds):.1f}", "-map", "0:v:0",
            "-map", "0:a?", "-c", "copy", *extra, str(output)]


def gif_args(ffmpeg: str, source: Path, output: Path, fps: int = 8, width: int = 480) -> list[str]:
    return [ffmpeg, *BASE, "-n", "-i", str(source), "-vf",
            f"fps={max(1, min(int(fps), 15))},scale={max(64, min(int(width), 1280))}:-1:flags=lanczos", str(output)]


def gray_args(ffmpeg: str, url: str, frames: int, fps: float, transport: str = "tcp") -> list[str]:
    return [ffmpeg, *BASE, *_input(url, transport), "-vf",
            f"fps={fps},scale={MOTION_WIDTH}:{MOTION_HEIGHT},format=gray", "-frames:v", str(int(frames)),
            "-f", "rawvideo", "pipe:1"]


def live_args(ffmpeg: str, url: str, fps: int = 5, width: int = 960, transport: str = "tcp") -> list[str]:
    return [ffmpeg, *BASE, *_input(url, transport), "-an", "-vf", f"fps={max(1, min(int(fps), 15))},scale={width}:-2",
            "-q:v", "7", "-f", "mpjpeg", "pipe:1"]


def hls_args(ffmpeg: str, url: str, folder: Path, seconds: float, transport: str = "tcp",
             transcode: bool = False) -> list[str]:
    """
    HLS of a live stream into `folder`: index.m3u8 and seg_NNNNN.ts. The video is copied as the camera sends it
    (H.264 plays in the browsers), or encoded to H.264 with cameras.hls_transcode (an H.265 camera); no audio (the
    cameras' G.711 / PCM is not HLS audio). ffmpeg ends by itself after `seconds` (-t), a second deadline beside the
    session's own.
    """
    video = ["-c:v", "copy"] if not transcode else [
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
        "-force_key_frames", f"expr:gte(t,n_forced*{HLS_SEGMENT_S})"]
    folder = Path(folder)
    return [ffmpeg, *BASE, *_input(url, transport), "-map", "0:v:0", "-an", *video,
            "-t", f"{max(float(seconds), 1.0):.0f}", "-f", "hls", "-hls_time", str(HLS_SEGMENT_S),
            "-hls_list_size", str(HLS_LIST_SIZE), "-hls_flags", "delete_segments+omit_endlist+temp_file",
            "-hls_segment_filename", str(folder / "seg_%05d.ts"), str(folder / HLS_PLAYLIST)]


class FfmpegError(RuntimeError):
    pass


Runner = Callable[[list[str], float], Awaitable[bytes]]


async def spawn(args: list[str], stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE) -> tuple[asyncio.subprocess.Process, Feed | None]:
    """
    Starts ffmpeg in its own session; (process, Feed or None). An input URL with credentials never reaches the
    argument list: PyAV opens it here and feeds ffmpeg's stdin (feed.py). The caller ends the Feed (Feed.finish).
    """
    try:
        args, feed = prepare(args)
    except CredentialLeak as error:
        raise FfmpegError(str(error)) from None
    stdin = feed.open_pipe() if feed is not None else asyncio.subprocess.DEVNULL
    try:
        process = await spawn_child.start(*args, stdin=stdin, stdout=stdout, stderr=stderr,   # off the loop (PERF1)
                                          **new_session_options())
    except BaseException:
        if feed is not None:
            feed.abort()
        raise
    if feed is not None:
        feed.start()
    return process, feed


async def run(args: list[str], timeout: float) -> bytes:
    """
    Runs ffmpeg; its stdout, or FfmpegError with the (masked) error text. Killed past the timeout; a cancellation
    kills and reaps the child before it propagates (no ffmpeg outlives its caller, R11.5); the PyAV feed of an
    authenticated stream is stopped and closed in every case.
    """
    process, feed = await spawn(args)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=max(float(timeout), 1.0))
    except asyncio.TimeoutError:
        await terminate_process_group(process)
        raise FfmpegError(f"no answer from the camera within {timeout:.0f} s") from None
    except asyncio.CancelledError:
        await asyncio.shield(terminate_process_group(process))
        raise
    finally:
        if feed is not None:
            await asyncio.shield(feed.finish())
    if process.returncode != 0:
        text = masked(err.decode("utf-8", "replace").strip().splitlines()[-1] if err.strip() else "")
        if feed is not None and feed.error:
            text = feed.error                                   # the camera's own failure, not "pipe:0: EOF"
        raise FfmpegError(text or f"ffmpeg ended with code {process.returncode}")
    return out


async def produce(args: list[str], output: Path, timeout: float) -> Path:
    if output.exists():
        raise FfmpegError(f"{output.name} already exists: nothing is overwritten")
    await run(args, timeout)
    if not output.exists() or output.stat().st_size == 0:
        raise FfmpegError("ffmpeg produced no file (no frame received?)")
    return output


def split_frames(data: bytes, width: int = MOTION_WIDTH, height: int = MOTION_HEIGHT) -> list[bytes]:
    size = width * height
    return [data[i:i + size] for i in range(0, len(data) - size + 1, size)]
