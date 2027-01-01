"""
Cameras: unattended capture (camera_watch, engine/domains/everyday/cameras/watch.py) so "what happened last night?" has pictures:

  - the loop with a fake clock: a snapshot only on motion, at most N per camera per hour, a failing camera left out
    after M failures in a row (the others go on), the end at the end time, stop by the user;
  - the tool: start asks every time (even with full access), the bounds of the settings, a second watch on a busy
    camera refused; status / stop; a real (mocked ffmpeg) start writes "motion" items into the archive.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from engine.domains.everyday.cameras import watch as watching
from tests.unit.domains.everyday.cameras.test_cameras_agent import _context, _fake_ffmpeg


@pytest.fixture(autouse=True)
def no_watches():
    watching.WATCHES.clear()
    yield
    for item in list(watching.WATCHES.values()):
        if item.task is not None:
            item.task.cancel()
    watching.WATCHES.clear()


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 10, 11, 22, 0).astimezone()

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)


def _watch(cameras=("a", "b"), hours=1.0, interval=60.0, per_hour=3):
    start = datetime(2026, 10, 11, 22, 0).astimezone()
    return watching.Watch("w1", list(cameras), {c: c.upper() for c in cameras}, start, start + timedelta(hours=hours),
                          interval, per_hour)


def test_loop_snapshots_on_motion_rate_limited_and_drops_failing_cameras():
    clock = FakeClock()
    captured = []

    async def check(camera):
        if camera == "b":
            raise RuntimeError("no answer from the camera")
        return True, 0.2, False                                  # always motion: the hourly limit must hold

    async def capture(camera, data):
        captured.append((camera, data))
        return "id"

    item = _watch()
    asyncio.run(watching.run_watch(item, check, capture, max_failures=3, clock=clock, sleep=clock.sleep))
    assert item.stopped == "ended at its end time" and clock.now == item.until
    assert item.checks == 60 and item.captures == 3 == len(captured)       # 60 checks of 'a', 3 per hour at most
    assert captured[0] == ("a", {"score": 0.2, "global_change": False, "watch": "w1"})
    assert item.dropped == ["b"] and "B: no answer" in item.last_error


def test_loop_without_motion_captures_nothing_and_all_failing_ends():
    clock = FakeClock()

    async def still(camera):
        return False, 0.001, False

    async def capture(camera, data):
        raise AssertionError("no capture without motion")

    item = _watch(cameras=("a",))
    asyncio.run(watching.run_watch(item, still, capture, 3, clock, clock.sleep))
    assert item.captures == 0 and item.checks == 60

    async def broken(camera):
        raise RuntimeError("down")

    clock = FakeClock()
    item = _watch(cameras=("a",))
    asyncio.run(watching.run_watch(item, broken, capture, 2, clock, clock.sleep))
    assert item.stopped == "ended: every camera failed"


def test_start_bounds():
    from engine.core.settings import CameraSettings

    settings = CameraSettings()

    async def go():
        async def check(camera):
            return False, 0.0, False

        async def capture(camera, data):
            return ""
        with pytest.raises(ValueError, match="up to 12"):
            watching.start(["a"], {}, 20, 30, settings, check, capture)
        first = watching.start(["a"], {"a": "Garden"}, 1, 1, settings, check, capture)
        assert first.interval_s == settings.watch_min_interval_s          # never closer than the minimum
        with pytest.raises(ValueError, match="already running on Garden"):
            watching.start(["a"], {"a": "Garden"}, 1, 30, settings, check, capture)
        assert watching.stop(first.id).stopped == "stopped by the user"
        await asyncio.sleep(0)
        assert watching.listing()[0]["state"] == "stopped by the user"
    asyncio.run(go())


def test_tool_asks_and_records_motion_items(services, monkeypatch):
    from engine.domains.everyday.cameras import motion
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.domains.everyday.cameras.tools import CameraWatchTool

    tool = CameraWatchTool()
    assert tool.requires_confirmation({"action": "start"}, None) and tool.always_confirm({"action": "start"}, None)
    assert not tool.requires_confirmation({"action": "status"}, None)
    CameraStore.for_services(services).add("Garden", rtsp_url="rtsp://10.0.0.6/live")
    _fake_ffmpeg(monkeypatch)
    monkeypatch.setattr(motion, "check", lambda frames, threshold: motion.MotionResult(0.3, True, False, 3))
    context, _ = _context(services)

    async def go():
        started = await tool.run({"action": "start", "cameras": ["Garden"], "hours": 1, "interval_s": 60}, context)
        assert started.ok, started.output
        for _ in range(50):
            await asyncio.sleep(0.01)
            if CameraArchive.for_services(services).search(kind="motion"):
                break
        status = await tool.run({"action": "status"}, context)
        watch_id = next(iter(watching.WATCHES))
        stopped = await tool.run({"action": "stop", "id": watch_id}, context)
        return started, status, stopped
    started, status, stopped = asyncio.run(go())
    assert '"cameras": [\n  "Garden"' in started.output and "camera_events kind=motion" in started.output
    assert '"state": "running"' in status.output and '"state": "stopped by the user"' in stopped.output
    items = CameraArchive.for_services(services).search(kind="motion")
    assert items and items[0].data["watch"] and items[0].data["score"] == 0.3
    missing = asyncio.run(tool.run({"action": "start", "cameras": ["Nope"], "hours": 1}, context))
    assert not missing.ok and "No camera named" in missing.output


def test_declared_in_the_agent():
    from engine.domains.framework import registry

    agent = registry.get("cameras")
    assert "camera_watch" in {f().name for f in agent.agent_tools} and "camera_watch" not in agent.auto_tools
