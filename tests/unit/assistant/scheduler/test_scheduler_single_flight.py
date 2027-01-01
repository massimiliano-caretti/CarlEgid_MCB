"""
Single-flight system jobs (engine/assistant/scheduler/scheduler_service.py; R11.3, runtime review
2026-10-13, 3.C): a system job never runs twice at once, a tick that falls due while it runs is skipped and counted
(late ticks coalesce, never queue); distinct jobs stay independent; per job the metrics (last start, last / max
duration, runs, skipped ticks, failures, the class of the last error) and the Activity panel's detail.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.assistant.scheduler import scheduler_service as ss


def _service():
    return ss.SchedulerService(SimpleNamespace(), SimpleNamespace(due=lambda now: []))


async def _due_again(service):
    for job in service._system_jobs:
        job.last_run -= job.interval_s + 1                 # the interval elapsed while the run is still active
    await service._tick()
    await asyncio.sleep(0)


def test_three_ticks_of_a_slow_job_give_one_run_and_two_skipped():
    async def main():
        service = _service()
        release = asyncio.Event()
        active = {"now": 0, "peak": 0}

        async def slow():
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
            await release.wait()
            active["now"] -= 1

        service.add_system_job("Personality", 30, slow, run_soon=True)
        await service._tick()
        await asyncio.sleep(0)
        await _due_again(service)
        await _due_again(service)
        running = [job.title for job in service.running.values()]
        release.set()
        await asyncio.sleep(0.01)
        return active["peak"], running, service.system_jobs()[0]
    peak, running, metrics = asyncio.run(main())
    assert peak == 1 and running == ["Personality"]
    assert metrics["skipped"] == 2 and metrics["runs"] == 1 and metrics["running"] is False
    assert metrics["last_duration_s"] is not None and metrics["max_duration_s"] >= metrics["last_duration_s"]


def test_two_different_slow_jobs_run_together():
    async def main():
        service = _service()
        release = asyncio.Event()
        started = []

        def job(name):
            async def action():
                started.append(name)
                await release.wait()
            return action

        service.add_system_job("A", 30, job("A"), run_soon=True)
        service.add_system_job("B", 30, job("B"), run_soon=True)
        await service._tick()
        await asyncio.sleep(0)
        together = sorted(item.title for item in service.running.values())
        release.set()
        await asyncio.sleep(0.01)
        return together, started
    together, started = asyncio.run(main())
    assert together == ["A", "B"] and sorted(started) == ["A", "B"]


def test_failures_are_counted_with_the_class_only_and_the_job_runs_again():
    async def main():
        service = _service()

        async def broken():
            raise ValueError("a secret path /home/someone")

        service.add_system_job("Broken", 30, broken, run_soon=True)
        await service._tick()
        await asyncio.sleep(0.01)
        await _due_again(service)
        await asyncio.sleep(0.01)
        return service.system_jobs()[0], service._job_detail(service._system_jobs[0])
    metrics, detail = asyncio.run(main())
    assert metrics["runs"] == 2 and metrics["failures"] == 2 and metrics["skipped"] == 0
    assert metrics["last_error"] == "ValueError" and "secret" not in str(metrics)
    assert detail.startswith("last run ")


def test_the_activity_panel_detail_says_the_skipped_ticks():
    job = ss.SystemJob("Personality", 30, None, runs=3, skipped=2, last_duration_s=1.25, max_duration_s=4.0)
    assert ss.SchedulerService._job_detail(job) == "last run 1.2 s, longest 4.0 s, 2 late ticks skipped"
    assert ss.SchedulerService._job_detail(ss.SystemJob("New", 30, None)) == ""


def test_a_name_registered_twice_is_one_job_updated_never_a_second_heartbeat():
    """TM6: a second register_system_jobs (or a second add of one name) never doubles a job such as the heartbeat."""
    async def main():
        service = _service()
        calls = []

        async def first():
            calls.append("first")

        async def second():
            calls.append("second")

        service.add_system_job("Personality", 30, first, run_soon=True)
        service._system_jobs[0].runs = 4                     # its metrics survive the second registration
        service.add_system_job("Personality", 60, second, run_soon=True)
        service.add_system_job("Presence", 30, first, run_soon=True)
        await service._tick()
        await asyncio.sleep(0.01)
        return calls, service.system_jobs()
    calls, metrics = asyncio.run(main())
    assert [job["name"] for job in metrics] == ["Personality", "Presence"]
    assert metrics[0]["interval_s"] == 60 and metrics[0]["runs"] == 5
    assert sorted(calls) == ["first", "second"]              # the heartbeat ran once, with the newer action


def test_the_jobs_due_at_the_first_tick_start_spread_and_a_due_one_stays_single_flight():
    """PERF1: the run_soon jobs of the start-up start STARTUP_SPREAD_S apart (here 0.05 s), not all at once."""
    async def main():
        service = _service()
        loop = asyncio.get_running_loop()
        started: dict[str, float] = {}

        def job(name):
            async def action():
                started.setdefault(name, loop.time())
            return action

        for name in ("A", "B", "C"):
            service.add_system_job(name, 30, job(name), run_soon=True)
        begun = loop.time()
        await service._tick(spread_s=0.05)
        await asyncio.sleep(0.01)                          # A (no wait) has run; B and C are waiting
        await _due_again(service)                          # due again while B and C still wait: skipped, not doubled
        await asyncio.sleep(0.2)
        return {name: at - begun for name, at in started.items()}, [job["skipped"] for job in service.system_jobs()]
    started, skipped = asyncio.run(main())
    assert started["A"] < 0.04 <= started["B"] < started["C"] and started["C"] - started["B"] >= 0.04
    assert skipped == [0, 1, 1] and ss.STARTUP_SPREAD_S > 0
