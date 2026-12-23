"""Quiet benchmark mode (B1, engine/llm/residency/quiet.py): while a bench runs, CarlEgid starts no background work."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.residency import quiet
from engine.llm.residency.residency import ResidencyPolicy


class Client:
    async def list_running(self):
        return []


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(quiet.ENV, raising=False)
    quiet.release()
    yield
    quiet.release()


def test_hold_renew_expire_and_release():
    assert not quiet.active(1000.0)
    first = quiet.hold("coding bench r1", 60, now=1000.0)
    assert first["on"] and first["label"] == "coding bench r1" and first["since"] == 1000.0
    quiet.deferred("system_job")
    renewed = quiet.hold("coding bench r1", 60, now=1050.0)               # a renewal keeps the start and the counts
    assert renewed["since"] == 1000.0 and renewed["until"] == 1110.0 and renewed["deferred"] == {"system_job": 1}
    assert quiet.active(1100.0) and not quiet.active(1111.0)             # ends by itself if the bench dies
    again = quiet.hold("next", 60, now=2000.0)
    assert again["since"] == 2000.0 and again["deferred"] == {}           # a new run starts its own counts
    ended = quiet.release(now=2010.0)
    assert not ended["on"] and ended["ended"] == 2010.0 and not quiet.active(2010.0)


def test_the_ttl_is_bounded_and_the_environment_switch_holds_for_the_process(monkeypatch):
    state = quiet.hold("x", 10**9, now=0.0)
    assert state["until"] == quiet.MAX_TTL_S
    quiet.release()
    monkeypatch.setenv(quiet.ENV, "1")
    assert quiet.active() and quiet.state()["env"]


def test_residency_sees_a_busy_machine():
    residency = ResidencyPolicy(Client(), idle_seconds=0)
    assert residency.is_idle()
    quiet.hold("bench")
    assert not residency.is_idle()
    quiet.release()
    assert residency.is_idle()


def test_the_scheduler_starts_nothing_and_counts_what_waited():
    from engine.assistant.scheduler.scheduler_service import SchedulerService

    started = []
    scheduler = SchedulerService.__new__(SchedulerService)
    scheduler.tasks = SimpleNamespace(due=lambda now: [{"id": "t1"}])
    scheduler.running, scheduler._job_tasks = {}, set()

    async def backup():
        started.append("backup")

    scheduler._system_jobs = []
    SchedulerService.add_system_job(scheduler, "Daily backup", 3600, backup, run_soon=True)
    scheduler._spawn = lambda coroutine, job_id=None: (coroutine.close(), started.append(job_id))[0]
    quiet.hold("bench")
    asyncio.run(scheduler._tick())
    assert started == [] and quiet.state()["deferred"] == {"user_task": 1, "system_job": 1}
    quiet.release()
    asyncio.run(scheduler._tick())
    assert started == ["t1", "Daily backup"]                                 # the due work runs once the mode ends


def test_the_route_turns_it_on_and_off():
    from engine.api.routes.system import quiet_bench

    on = asyncio.run(quiet_bench.set_quiet(quiet_bench.QuietBody(on=True, label="L3", ttl_s=120)))
    assert on["on"] and on["label"] == "L3" and asyncio.run(quiet_bench.quiet_state())["on"]
    off = asyncio.run(quiet_bench.set_quiet(quiet_bench.QuietBody(on=False)))
    assert not off["on"] and "ended" in off


def test_a_held_gpu_trial_lock_makes_the_machine_quiet_and_the_probe_never_takes_it(tmp_path):
    """2026-12-23: the live CarlEgid's chat-topic pass and daily backup asked Ollama in the middle of a GPU trial and
    stopped a measured task. A watched lock file held by another program now turns the quiet mode on by itself."""
    import fcntl
    import subprocess
    import sys

    from engine.llm.residency import quiet

    lock = tmp_path / "gpu.lock"
    lock.write_text("")
    quiet.release()
    quiet.watch([str(lock)])
    try:
        assert not quiet.active()                                                        # nobody holds it
        quiet.watch([str(lock)])                                                         # (a fresh probe clock)
        assert not quiet.lock_held(now=0.0)
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl,sys,time; f=open(sys.argv[1]);"
                                   "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)", str(lock)],
                                  stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout.readline().strip() == "held"
            assert not quiet.lock_held(now=1.0)                                          # the answer kept 5 s
            assert quiet.lock_held(now=1.0 + quiet.LOCK_CACHE_S)
            quiet.watch([str(lock)])
            assert quiet.active() and quiet.state()["label"] == quiet.LOCK_LABEL
        finally:
            holder.kill()
            holder.wait()
        with open(lock) as handle:                                                       # the probe left it free
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        quiet.watch([str(tmp_path / "missing.lock")])
        assert not quiet.active()                                                        # a missing file: not held
    finally:
        quiet.watch([])
