"""
AR-18: lifecycle hardening (engine/app/main.py lifespan / shutdown_services, engine/core/background_tasks.py,
ChannelManager.stop_all). Fault injection: channels.start_all raises after a push notification was scheduled, and
one stop step hangs -> the shutdown still runs every step; afterwards only the test's own task is alive, the database
is closed, and the whole start + stop takes less than the sum of the step deadlines.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from types import SimpleNamespace

import pytest

from engine.app import main
from engine.core.background_tasks import TaskTracker, background
from engine.integrations.push_notifications import PushService
from engine.storage.database import Database

DEADLINE_S, GRACE_S, BACKGROUND_S = 0.3, 0.1, 0.3


@pytest.fixture
def short_deadlines(monkeypatch):
    monkeypatch.setattr(main, "SHUTDOWN_STEP_DEADLINE_S", DEADLINE_S)
    monkeypatch.setattr(main, "SHUTDOWN_CANCEL_GRACE_S", GRACE_S)
    monkeypatch.setattr(main, "BACKGROUND_TASKS_TIMEOUT_S", BACKGROUND_S)


def _services(tmp_path, done: list[str]):
    async def hang():
        done.append("scheduler: stopping")
        await asyncio.Event().wait()                         # never returns: the deadline cancels it

    def record(name: str, value=None):
        def action():
            done.append(name)
            return value
        return action

    async def async_record_coro(name: str):
        done.append(name)

    def async_record(name: str):
        return lambda: async_record_coro(name)

    database = Database(tmp_path / "engine.db")
    push = PushService.__new__(PushService)

    async def send_forever(*args, **kwargs):
        await asyncio.Event().wait()                         # a push in flight that never completes by itself
    push.send = send_forever
    return SimpleNamespace(
        database=database, push=push, settings=SimpleNamespace(mcp_servers={}), kernels=None,
        shells=SimpleNamespace(shutdown=async_record("shells")), browsers=SimpleNamespace(shutdown=async_record("browsers")),
        comfy_server=SimpleNamespace(stop=record("comfy")), llamacpp=None, steering=None, mcp=None, scheduler=None,
        ollama=SimpleNamespace(aclose=async_record("ollama")),
        long_term_memory=SimpleNamespace(flush_mirror=record("memory")),
        hang=hang)


class FakeScheduler:
    def __init__(self, services, store):
        self.services = services
        self.tasks = SimpleNamespace(on_notify=None)

    def attach_runner(self, runner):
        pass

    def start(self):
        self.services.done.append("scheduler: started")

    def stop(self):
        return self.services.hang()


class FailingChannels:
    def __init__(self, services, runner):
        self.services = services

    def get(self, name):
        return None

    async def start_all(self):
        self.services.push.schedule_send(None, "title", "body")       # a push now in flight
        raise RuntimeError("channel start failed")

    async def stop_all(self):
        self.services.done.append("channels")


def _patch_start_up(monkeypatch, services):
    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(main, "build_services", lambda settings: services)
    monkeypatch.setattr(main, "ChatRunner", lambda s: SimpleNamespace(
        journal=None, shutdown=lambda: services.done.append("turns")))
    monkeypatch.setattr(main, "SchedulerService", FakeScheduler)
    monkeypatch.setattr(main, "TaskStore", lambda database: None)
    monkeypatch.setattr(main, "register_system_jobs", lambda s: None)
    monkeypatch.setattr("engine.integrations.openai_api_key.migrate_api_key", lambda settings: None)
    monkeypatch.setattr("engine.agents.runs.turn_journal.recover_interrupted_work", lambda s, journal: None)
    monkeypatch.setattr("engine.integrations.channels.manager.ChannelManager", FailingChannels)
    monkeypatch.setattr("engine.domains.computing.julia.session.shutdown_all", nothing)
    monkeypatch.setattr("engine.coding.lsp.shutdown_all", nothing)


async def _append_async(done: list[str], name: str) -> None:
    done.append(name)


def test_a_failed_start_up_still_stops_everything_within_the_deadlines(tmp_path, monkeypatch, short_deadlines):
    done: list[str] = []
    services = _services(tmp_path, done)
    services.done = done
    _patch_start_up(monkeypatch, services)
    app = SimpleNamespace(state=SimpleNamespace())

    async def scenario() -> float:
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="channel start failed"):
            async with main.lifespan(app):
                pass                                          # never reached: the start-up raises
        elapsed = time.monotonic() - started
        alive = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        assert alive == []                                    # the push, the hung step: all gone
        return elapsed

    elapsed = asyncio.run(scenario())
    assert done == ["scheduler: started", "scheduler: stopping", "channels", "turns", "shells",
                    "browsers", "comfy", "ollama", "memory"]
    with pytest.raises(sqlite3.ProgrammingError):
        services.database.query("SELECT 1")                  # the database closed
    awaited_steps = 12                                        # every step that may await (an upper bound)
    assert elapsed < awaited_steps * (DEADLINE_S + GRACE_S)
    assert elapsed >= DEADLINE_S                              # the hung step did wait for its deadline


def test_shutdown_skips_components_never_started_and_stops_a_live_session(tmp_path, short_deadlines, monkeypatch):
    done: list[str] = []
    services = _services(tmp_path, done)

    async def stop_live():
        done.append("garmin live")
    services.garmin_live = SimpleNamespace(stop=stop_live)
    monkeypatch.setattr("engine.domains.computing.julia.session.shutdown_all", lambda: _append_async(done, "julia"))
    monkeypatch.setattr("engine.coding.lsp.shutdown_all", lambda: _append_async(done, "lsp"))
    asyncio.run(main.shutdown_services(services, None))      # no scheduler, channels, runner, MCP: skipped
    assert done == ["garmin live", "julia", "shells", "browsers", "lsp", "comfy", "ollama", "memory"]
    with pytest.raises(sqlite3.ProgrammingError):
        services.database.query("SELECT 1")


def test_channel_tasks_are_awaited_after_their_cancellation():
    from engine.integrations.channels.manager import ChannelManager

    cleaned: list[str] = []

    async def scenario():
        manager = ChannelManager(SimpleNamespace(), adapters=[])

        async def replica():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)                     # cleanup after the cancellation
                cleaned.append("replica")
                raise
        task = asyncio.get_running_loop().create_task(replica())
        manager._background.add(task)
        task.add_done_callback(manager._finished)
        await asyncio.sleep(0)
        await manager.stop_all()
        assert task.done() and cleaned == ["replica"]

    asyncio.run(scenario())


def test_the_tracker_cancels_awaits_and_reports_stubborn_tasks(caplog):
    tracker = TaskTracker()
    release = asyncio.Event()

    async def stubborn():
        while not release.is_set():
            try:
                await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                continue                                      # ignores cancellation until released

    async def failing():
        raise ValueError("push failed")

    async def scenario():
        tracker.spawn(asyncio.sleep(10), name="sleeper")
        stuck = tracker.spawn(stubborn(), name="stubborn")
        tracker.spawn(failing(), name="failing")
        await asyncio.sleep(0)
        assert len(tracker.pending()) == 2                   # the failed one is finished (its error retrieved)
        assert await tracker.cancel_all(0.05) == 1
        assert tracker.pending() == [stuck]
        release.set()
        await stuck
        assert tracker.pending() == []

    asyncio.run(scenario())
    gone = asyncio.new_event_loop()
    tracker.track(gone.create_future())                       # a task-like left on a loop that is gone
    gone.close()

    async def other_loop():
        assert tracker.pending() == []                        # forgotten, never awaited on the wrong loop

    asyncio.run(other_loop())
    assert "did not stop within" in caplog.text


def test_the_engine_tracker_is_the_one_used_by_push_and_the_saved_voice():
    from engine.assistant.speech import cloned_voice
    from engine.integrations import push_notifications

    assert push_notifications.background is background and cloned_voice.background is background
