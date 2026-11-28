"""
No ffmpeg child outlives a cancelled capture (TODO_PERSONALITY R11.5; runtime review 2026-10-13, 3.E): cameras'
ffmpeg.run and local_webcam._run start the child in its own session and, on a timeout AND on a cancellation (engine
stop, a deadline, a scheduler stop, an interruption), kill its process group and reap it exactly once
(engine/core/platform/processes.terminate_process_group, moved from engine/tools/code/execution.py: the old import
still works). One real ffmpeg on a synthetic lavfi source (no device) is cancelled and its pid is gone.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.assistant.scheduler import scheduler_service as ss
from engine.core.platform import processes, spawn
from engine.domains.everyday.cameras import ffmpeg as camera_ffmpeg
from engine.domains.everyday.cameras import local_webcam


class FakeProcess:
    def __init__(self, hang=True, code=0, out=b"frames"):
        self.hang, self.returncode, self.out, self.pid = hang, None, out, 987_654_321
        self.code, self.waited = code, 0

    async def communicate(self):
        if self.hang:
            await asyncio.sleep(3600)
        self.returncode = self.code
        return self.out, b""

    def kill(self):
        raise AssertionError("the group is killed, not the child alone")

    async def wait(self):
        self.waited += 1
        self.returncode = -9
        return -9


@pytest.fixture()
def fake(monkeypatch):
    made: list[FakeProcess] = []
    killed: list[int] = []
    options: list[dict] = []
    template = {"hang": True}

    async def fake_exec(*args, **kwargs):
        options.append(kwargs)
        made.append(FakeProcess(**template))
        return made[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)       # local_webcam
    monkeypatch.setattr(spawn, "start", fake_exec)                          # cameras' ffmpeg (started off the loop)
    monkeypatch.setattr(processes, "kill_tree", lambda pid, **kwargs: killed.append(pid))
    return made, killed, options, template


def test_completion_kills_nothing(fake):
    made, killed, options, template = fake
    template["hang"] = False
    assert asyncio.run(camera_ffmpeg.run(["ffmpeg"], 5)) == b"frames"
    assert killed == [] and made[0].waited == 0
    assert options[0].get("start_new_session") or options[0].get("creationflags") is not None


def test_a_timeout_kills_and_reaps_once(fake):
    made, killed, _, _ = fake
    with pytest.raises(camera_ffmpeg.FfmpegError):
        asyncio.run(camera_ffmpeg.run(["ffmpeg"], 1.0))
    assert killed == [made[0].pid] and made[0].waited == 1
    assert asyncio.run(local_webcam._run(["ffmpeg"], 0.05)) == (124, "timed out")
    assert killed == [made[0].pid, made[1].pid] and made[1].waited == 1


@pytest.mark.parametrize("runner", ["cameras", "webcam"])
def test_a_cancellation_kills_and_reaps_once_then_propagates(fake, runner):
    made, killed, _, _ = fake

    async def main():
        call = camera_ffmpeg.run(["ffmpeg"], 20) if runner == "cameras" else local_webcam._run(["ffmpeg"], 20)
        task = asyncio.create_task(call)
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(main())
    assert killed == [made[0].pid] and made[0].waited == 1


def test_the_scheduler_stop_kills_a_capture_in_a_system_job(fake):
    made, killed, _, _ = fake

    async def main():
        service = ss.SchedulerService(None, None)

        async def capture():
            await camera_ffmpeg.run(["ffmpeg"], 20)

        service.add_system_job("Personality", 30, capture, run_soon=True)
        service.tasks = type("Tasks", (), {"due": staticmethod(lambda now: [])})()
        await service._tick()
        await asyncio.sleep(0.05)
        await service.stop()
    asyncio.run(main())
    assert killed == [made[0].pid] and made[0].waited == 1


def test_an_interrupted_activity_kills_its_capture(fake):
    """An activity cancelled by its owner (a turn interrupts it, a deadline) leaves no child behind."""
    made, killed, _, _ = fake

    async def main():
        activity = asyncio.create_task(asyncio.wait_for(camera_ffmpeg.run(["ffmpeg"], 20), timeout=0.1))
        with pytest.raises(asyncio.TimeoutError):
            await activity
    asyncio.run(main())
    assert killed == [made[0].pid] and made[0].waited == 1


def test_the_old_import_path_still_works():
    from engine.tools.code import execution

    assert execution.terminate_process_group is processes.terminate_process_group


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_real_ffmpeg_on_a_synthetic_source_is_gone_after_the_cancellation(monkeypatch):
    from engine.core.platform.os_support import pid_alive

    pids: list[int] = []
    original = spawn.start

    async def recording(*args, **kwargs):
        process = await original(*args, **kwargs)
        pids.append(process.pid)
        return process

    monkeypatch.setattr(spawn, "start", recording)
    args = [shutil.which("ffmpeg"), *camera_ffmpeg.BASE, "-f", "lavfi", "-i", "testsrc=size=64x36:rate=5",
            "-f", "rawvideo", "pipe:1"]

    async def main():
        task = asyncio.create_task(camera_ffmpeg.run(args, 60))
        for _ in range(50):
            await asyncio.sleep(0.05)
            if pids:
                break
        await asyncio.sleep(0.3)
        assert pid_alive(pids[0])
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(main())
    assert pids and not pid_alive(pids[0])
