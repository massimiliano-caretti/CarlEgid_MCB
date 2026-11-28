"""
The live skeleton streams of home safety (HS2, HS3): one per camera of a camera_watch and, with pose_webcam, one on
this computer's webcam while armed. Each stream is two child programs joined by an OS pipe, nothing passes through
the engine but the landmarks:

    ffmpeg (the camera: credentials stay in the engine, cameras/feed.py)  --raw RGB frames-->  pose_stream.py
    (the shared pose helper in the agent's Python, its network cut when bwrap can, HS0)  --one JSON line a frame-->
    PoseSession (fall rules + long lie)  -->  Signals  -->  the monitor (event model, labels logged)

A frame never reaches the engine and nothing is written but the monitor's labels. A fall counted as a suspicion or
an alarm starts the voice check (HS5, voice_check.py) when it is on. Frame rate, size and model come from the CPU
(pose_profile.py). A stream that fails is restarted with a growing pause, at most MAX_FAILURES times in a row; a
missing package ends it (status: what it needs). Streams end with their watch, on disarm, or when CarlEgid stops.

The same frames feed the distress gesture (HS6) and the two-skeleton interaction (HS8) through skeletons.py (the
helper is asked for two people a frame while the interaction is on), and an alarm of a camera's stream gets the
optional second look (HS9, second_look.py: one frame grabbed again from the camera, never from the helper).

Everything here starts only with home_safety.enabled, armed, and a skeleton sense on (sense_pose, sense_gesture
with a gesture chosen, or sense_interaction).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.assistant.home_safety import monitor, pose_profile
from engine.assistant.home_safety.pose_session import PoseSession
from engine.assistant.home_safety.signals import ALARM, SUSPICION, switched_on
from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "pose_stream.py"
FRAME, RESULT = "CARLEGID_POSE_FRAME ", "CARLEGID_POSE_RESULT "
THUDS = ("incident.thud", "incident.crash")
MAX_FAILURES = 5
BACKOFF_S = (5.0, 15.0, 30.0, 60.0)
STALL_S = 30.0                       # no frame line for this long = the stream failed
START_S = 120.0                      # the helper's first line (the model loaded) within this time
WEBCAM = "webcam"

STREAMS: dict[str, "PoseStream"] = {}
_PROBES: dict[str, dict] = {}
_PROBE_LOCK = threading.Lock()


class PoseUnavailable(RuntimeError):
    """A package or the model is missing: the stream ends, its status says what it needs."""


# ---------------------------------------------------------------------------
# What a stream needs (the agent's Python with MediaPipe, ffmpeg)
# ---------------------------------------------------------------------------

def python_of(settings: Any) -> Path:
    return Path(str(getattr(getattr(settings, "agent", None), "python_executable", "") or "python3"))


def model_of(settings: Any) -> str:
    own = str(getattr(monitor.section(settings), "pose_model_path", "") or "")
    fitness = str(getattr(getattr(settings, "fitness", None), "pose_model_path", "") or "")
    chosen = own or fitness
    return str(Path(chosen).expanduser()) if chosen else ""


def _probe(python: Path) -> dict:
    code = "import mediapipe as m, numpy; print(int(hasattr(getattr(m, 'solutions', None), 'pose')))"
    try:
        done = subprocess.run([str(python), "-I", "-c", code], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "why": f"python:{type(exc).__name__}"}
    if done.returncode != 0:
        return {"ok": False, "why": "mediapipe"}
    return {"ok": True, "bundled": done.stdout.strip().endswith("1")}


def probe_async(python: Path) -> None:
    """The agent's Python checked once, in a thread (the status never waits for it)."""
    key = str(python)
    with _PROBE_LOCK:
        if key in _PROBES:
            return
        _PROBES[key] = {"ok": False, "why": "checking"}

    def run() -> None:
        found = _probe(python)
        with _PROBE_LOCK:
            _PROBES[key] = found
    threading.Thread(target=run, name="home-safety-pose-probe", daemon=True).start()


def needs(settings: Any) -> list[str]:
    from engine.formats.audio.decode import find_ffmpeg

    found = [] if find_ffmpeg() else ["ffmpeg"]
    python = python_of(settings)
    probe_async(python)
    with _PROBE_LOCK:
        probe = dict(_PROBES.get(str(python)) or {})
    if not probe.get("ok"):
        found.append(f"pose:{probe.get('why', 'checking')}")
    elif not probe.get("bundled") and not model_of(settings):
        found.append("home_safety.pose_model_path")
    return found


def watching(settings: Any) -> bool:
    """A stream is wanted: the falls (sense_pose), or the distress gesture / the interaction on the same frames."""
    if not monitor.enabled(settings):
        return False
    from engine.assistant.home_safety import skeletons

    return switched_on(monitor.section(settings), "pose") or skeletons.streams_wanted(settings)


# ---------------------------------------------------------------------------
# The two programs
# ---------------------------------------------------------------------------

def ffmpeg_args(ffmpeg: str, inputs: list[str], profile: pose_profile.PoseProfile) -> list[str]:
    from engine.domains.everyday.cameras.ffmpeg import BASE

    w, h = profile.width, profile.height
    scale = f"fps={profile.fps:g},scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    return [ffmpeg, *BASE, *inputs, "-an", "-vf", scale, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]


def helper_command(python: Path, profile: pose_profile.PoseProfile, model: str,
                   offline: list[str] | None, poses: int = 1) -> list[str]:
    command = [str(python), "-I", str(HELPER), "--raw", str(profile.width), str(profile.height), f"{profile.fps:g}",
               str(profile.complexity)] + ([model] if model else [])
    if poses > 1 and model:                       # several people a frame: the PoseLandmarker model (HS8)
        command.append(f"--poses={int(poses)}")
    return [*(offline or []), *command]


def parse(line: str) -> tuple[str, dict] | None:
    for marker, kind in ((FRAME, "frame"), (RESULT, "result")):
        if line.startswith(marker):
            try:
                found = json.loads(line[len(marker):])
            except ValueError:
                return None
            return (kind, found) if isinstance(found, dict) else None
    return None


# ---------------------------------------------------------------------------
# One stream
# ---------------------------------------------------------------------------

InputsFn = Callable[[int], Awaitable[list[str]]]          # attempt -> ffmpeg's input arguments
FallFn = Callable[["PoseStream", dict], Awaitable[Any]]   # a counted fall's decision row -> the voice check


class PoseStream:
    def __init__(self, key: str, name: str, inputs: InputsFn, services: MediaBackends, on_fall: FallFn | None = None,
                 until: datetime | None = None, device: str | None = None):
        self.key, self.name, self.inputs, self.services = key, name, inputs, services
        self.on_fall, self.until, self.device = on_fall, until, device
        self.profile = pose_profile.choose(monitor.section(services.settings))
        self.session = PoseSession(monitor.section(services.settings), name, self.profile.aspect)
        self.state, self.api, self.last_error, self.failures, self.restarts = "starting", "", "", 0, 0
        self.t0 = time.time()
        self.thud_seen: float | None = None
        self.task: asyncio.Task | None = None
        self.checks: set[asyncio.Task] = set()

    @property
    def settings(self) -> Any:
        return self.services.settings

    def public(self) -> dict:
        return {"key": self.key, "camera": self.name, "state": self.state, "api": self.api, **self.profile.public(),
                "frames": self.session.frames, "with_person": self.session.with_person, "restarts": self.restarts,
                "last_error": self.last_error, "until": self.until.isoformat(timespec="seconds") if self.until else None}

    def _over(self) -> bool:
        return self.until is not None and datetime.now().astimezone() >= self.until

    async def handle(self, kind: str, data: dict) -> list[dict]:
        """One line of the helper; the decisions logged for it (frames with no signal log nothing)."""
        if kind == "result":
            if data.get("missing"):
                raise PoseUnavailable(f"pose:{data['missing']}")
            if data.get("ready"):
                self.state, self.api, self.t0, self.failures = "running", str(data.get("api") or ""), time.time(), 0
            return []
        at = self.t0 + float(data.get("t") or 0) / 1000.0
        mon = monitor.monitor_for(self.settings.paths.data_dir)
        heard = mon.last_counted("sound", THUDS)
        if heard is not None and heard != self.thud_seen:
            self.thud_seen = heard
            self.session.thud(heard)
        points = {int(k): tuple(v) for k, v in (data.get("p") or {}).items()}
        signals = self.session.frame(points, at)
        rows = await asyncio.to_thread(mon.observe, self.settings, signals, at) if signals else []
        rows += await self._skeletons(data, points, at)
        for row in rows:
            signal = row.get("signal") or {}
            if signal.get("source") == "pose" and signal.get("kind") == "fall" and \
                    row.get("decision") in (SUSPICION, ALARM) and self.on_fall is not None:
                task = asyncio.get_running_loop().create_task(self.on_fall(self, row), name=f"safety-check-{self.key}")
                self.checks.add(task)
                task.add_done_callback(self.checks.discard)
        if any(row.get("decision") == ALARM for row in rows):
            self._second_look(rows)
        return rows

    async def _skeletons(self, data: dict, points: dict, at: float) -> list[dict]:
        """The distress gesture and the interaction on this frame (HS6, HS8): [] unless one of them is on."""
        from engine.assistant.home_safety import skeletons

        if not any(skeletons.wanted(self.settings)):
            return []
        people = [{int(k): tuple(v) for k, v in person.items()} for person in data.get("ps") or [] if person]
        bodies = people or ([points] if points else [])
        return await asyncio.to_thread(skeletons.frame, self.settings, self.settings.paths.data_dir, self.name, at,
                                       bodies, self.profile.aspect)

    def _second_look(self, rows: list[dict]) -> None:
        """HS9: one frame of this camera to the local vision model, in a task (off: nothing; the webcam is held by
        this stream, so its look is logged as without a frame)."""
        from engine.assistant.home_safety import second_look

        if not second_look.active(self.settings):
            return
        task = asyncio.get_running_loop().create_task(
            second_look.of_stream(self.services, self.settings, self.inputs if self.device is None else None, rows),
            name=f"safety-look-{self.key}")
        self.checks.add(task)
        task.add_done_callback(self.checks.discard)

    async def run(self) -> None:
        from engine.domains.everyday.cameras import lease

        if self.device:
            lease.hold(self.device, f"home_safety:{self.key}")
        try:
            while not self._over() and watching(self.settings) and \
                    monitor.monitor_for(self.settings.paths.data_dir).armed():
                try:
                    await self._once(self.restarts)
                    self.last_error = "the stream ended"
                except PoseUnavailable as exc:
                    self.state, self.last_error = "needs", str(exc)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:                  # a camera off line: counted, retried with a pause
                    self.last_error = str(exc)[:300]
                self.failures += 1
                if self.failures >= MAX_FAILURES:
                    self.state = "failed"
                    return
                self.restarts += 1
                self.state = "restarting"
                await asyncio.sleep(BACKOFF_S[min(self.failures - 1, len(BACKOFF_S) - 1)])
            self.state = "ended"
        except asyncio.CancelledError:
            self.state = "stopped"
            raise
        finally:
            if self.device:
                lease.release(self.device, f"home_safety:{self.key}")

    async def _once(self, attempt: int) -> None:
        from engine.core.platform import spawn as spawn_child
        from engine.core.platform.os_support import new_session_options
        from engine.core.platform.processes import terminate_process_group
        from engine.domains.everyday.cameras import ffmpeg as ff
        from engine.domains.everyday.cameras.tool_helpers import _ffmpeg
        from engine.sandbox.core.plan import offline_prefix

        inputs = await self.inputs(attempt)
        from engine.assistant.home_safety.skeletons import poses_wanted

        poses = poses_wanted(self.settings)
        command = helper_command(python_of(self.settings), self.profile, model_of(self.settings),
                                 await asyncio.to_thread(offline_prefix), *([poses] if poses > 1 else []))
        read_end, write_end = os.pipe()
        camera = feed = helper = None
        try:
            camera, feed = await ff.spawn(ffmpeg_args(_ffmpeg(), inputs, self.profile), stdout=write_end,
                                          stderr=asyncio.subprocess.DEVNULL)
            helper = await spawn_child.start(*command, stdin=read_end, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.DEVNULL, **new_session_options())
        except BaseException:
            if camera is not None:
                await asyncio.shield(terminate_process_group(camera))
            if feed is not None:
                await asyncio.shield(feed.finish())
            raise
        finally:
            os.close(read_end)                            # the children hold their own copies
            os.close(write_end)
        try:
            first = True
            while not self._over():
                line = await asyncio.wait_for(helper.stdout.readline(), START_S if first else STALL_S)
                if not line:
                    break
                first = False
                parsed = parse(line.decode("utf-8", "replace"))
                if parsed is not None:
                    await self.handle(*parsed)
        except asyncio.TimeoutError:
            raise RuntimeError("no frame from the pose helper (stalled)") from None
        finally:
            for process in (helper, camera):
                await asyncio.shield(terminate_process_group(process))
            if feed is not None:
                await asyncio.shield(feed.finish())


__all__ = ["HELPER", "MAX_FAILURES", "STREAMS", "WEBCAM", "PoseStream", "PoseUnavailable", "ffmpeg_args",
           "helper_command", "model_of", "needs", "parse", "python_of", "watching"]
