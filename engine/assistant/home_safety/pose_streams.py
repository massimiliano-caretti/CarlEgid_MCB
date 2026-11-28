"""
Where the skeleton streams (pose_watch.py) start and stop (HS2):

  attach_watch(watch, services, cameras)   a camera_watch started on RTSP / ONVIF cameras: one stream per camera,
                                           ending with the watch (its end time, a stop, CarlEgid stopping); [] and
                                           nothing started unless home_safety is on, armed, and sense_pose on
  sync_webcam(services)                    the webcam's stream follows the armed state: started when armed with
                                           sense_pose and pose_webcam on, stopped otherwise (arm / disarm / the panel)
  stop_all(why)                            every stream (disarm)
  listing()                                the streams' public state (the status)

Each stream's counted fall goes to the voice check (HS5) when home_safety.voice_check is on at that moment.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.assistant.home_safety import monitor
from engine.assistant.home_safety.pose_watch import STREAMS, WEBCAM, PoseStream, watching
from engine.assistant.home_safety.signals import switched_on
from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)


def armed_watching(services: MediaBackends) -> bool:
    settings = services.settings
    return watching(settings) and monitor.monitor_for(settings.paths.data_dir).armed()


async def _after_fall(stream: PoseStream, row: dict) -> None:
    if not switched_on(monitor.section(stream.settings), "voice_check"):
        return
    from engine.assistant.home_safety import voice_check

    await voice_check.after_fall(stream.services, stream, row)


def start(stream: PoseStream) -> PoseStream:
    """The stream's task (one per key: a running stream with the same key is kept)."""
    running = STREAMS.get(stream.key)
    if running is not None and running.task is not None and not running.task.done():
        return running
    stream.task = asyncio.get_running_loop().create_task(stream.run(), name=f"safety-pose-{stream.key}")
    STREAMS[stream.key] = stream
    logger.info("Home safety: skeleton stream on %s (%s)", stream.name, stream.profile.public())
    return stream


def stop(key: str) -> bool:
    stream = STREAMS.get(key)
    if stream is None or stream.task is None or stream.task.done():
        return False
    stream.task.cancel()
    return True


def stop_all() -> int:
    return sum(stop(key) for key in list(STREAMS))


def listing() -> list[dict]:
    return [stream.public() for stream in STREAMS.values()]


# ---------------------------------------------------------------------------
# The cameras of a camera_watch
# ---------------------------------------------------------------------------

def attach_watch(watch: Any, services: MediaBackends, cameras: list[Any]) -> list[str]:
    if not armed_watching(services):
        return []
    from engine.domains.everyday.cameras.ffmpeg import _input
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.domains.everyday.cameras.tool_helpers import settings_of

    transport = settings_of(services).rtsp_transport
    keys = []
    for camera in cameras:
        async def inputs(_attempt: int, camera=camera) -> list[str]:
            return _input(CameraStore.for_services(services).stream_url(camera), transport)
        stream = start(PoseStream(f"camera:{camera.id}", camera.name, inputs, services, _after_fall,
                                  until=watch.until))
        keys.append(stream.key)
    if keys and getattr(watch, "task", None) is not None:
        watch.task.add_done_callback(lambda _task: [stop(key) for key in keys])
    return keys


# ---------------------------------------------------------------------------
# This computer's webcam
# ---------------------------------------------------------------------------

async def _webcam_inputs(attempt: int) -> list[str]:
    from engine.domains.everyday.cameras import local_webcam

    sources = await local_webcam._sources(local_webcam._ffmpeg())
    if not sources:
        raise RuntimeError("no webcam found on this computer")
    return sources[attempt % len(sources)]


def sync_webcam(services: MediaBackends) -> bool:
    """True when the webcam's stream runs after the call."""
    wanted = armed_watching(services) and getattr(monitor.section(services.settings), "pose_webcam", False) is True
    if not wanted:
        stop(WEBCAM)
        return False
    try:
        start(PoseStream(WEBCAM, WEBCAM, _webcam_inputs, services, _after_fall, device="camera"))
    except RuntimeError:                       # no running loop (a sync caller): nothing started
        return False
    return True


__all__ = ["armed_watching", "attach_watch", "listing", "start", "stop", "stop_all", "sync_webcam"]
