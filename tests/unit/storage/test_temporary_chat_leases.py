"""
Work that outlives a temporary turn (engine/core/temporary_scope.py work_lease / outside, process_hooks.py): a thread
started lazily in the turn (a service's worker, a reader, a proxy) works for the chat only until the task or thread
that started it ends, then saves and writes as ordinary work; a pool's workers are never bound; a service started
on first use (outside) is ordinary from its start, programs included; the turn's own after-turn tasks keep the scope.
"""

from __future__ import annotations

import asyncio
import queue
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from engine.core import temporary_scope
from engine.core.ids import new_id
from engine.storage import temporary_chat
from engine.storage.temporary_chat import registry


@pytest.fixture()
def chat(tmp_path):
    before = registry._data_dir, set(registry._known)
    folder = tmp_path / "data"
    folder.mkdir()
    temporary_chat.configure(folder)
    cid = new_id()
    temporary_chat.mark(cid)
    yield folder, temporary_chat.layout_of(cid)
    registry._data_dir = before[0]
    registry._known.clear()
    registry._known.update(before[1])


class _Worker(threading.Thread):
    """A long-lived worker with its own loop (as a service's thread, an anyio worker, a reader): asked, it answers
    whether its work is a temporary chat's and tries an ordinary write in the data folder."""

    def __init__(self, data):
        super().__init__(daemon=True)
        self.data, self.asks, self.answers = data, queue.Queue(), queue.Queue()

    def run(self):
        while (name := self.asks.get()) is not None:
            try:
                (self.data / name).write_text("kept", encoding="utf-8")
                written = True
            except PermissionError:
                written = False
            self.answers.put((temporary_scope.active(), written))

    def ask(self, name):
        self.asks.put(name)
        return self.answers.get(timeout=10)


def test_a_thread_started_lazily_in_a_turn_is_ordinary_once_the_turn_ends(chat):
    data, layout = chat
    with temporary_chat.turn(layout):
        worker = _Worker(data)
        worker.start()
        assert worker.ask("during.json") == (True, False)             # the chat's own work while the turn runs
    assert worker.ask("after.json") == (False, True)                  # later work: ordinary, saved
    assert (data / "after.json").exists() and not (data / "during.json").exists()
    worker.asks.put(None)


def test_a_thread_started_by_a_task_of_the_turn_ends_with_that_task(chat):
    data, layout = chat
    workers = []

    async def tool():                                  # a tool's task inside the turn starts the service
        workers.append(_Worker(data))
        workers[0].start()
        return workers[0].ask("in_task.json")

    async def turn():
        with temporary_chat.turn(layout):
            during = await asyncio.create_task(tool())
            await asyncio.sleep(0)                     # the task's done callbacks have run
            return during, workers[0].ask("after_task.json")

    during, after = asyncio.run(turn())
    assert during == (True, False) and after == (False, True)
    workers[0].asks.put(None)


def test_the_turns_after_turn_task_keeps_the_scope(chat):
    _data, layout = chat

    async def turn():
        release = asyncio.Event()

        async def after_turn():                         # the chat's own after-turn work: still the chat's
            await release.wait()
            return temporary_scope.keeps_nothing()

        with temporary_chat.turn(layout):
            task = asyncio.create_task(after_turn())
        assert not temporary_scope.active()
        release.set()
        return await task

    assert asyncio.run(turn()) is True


def test_a_thread_started_by_a_scoped_thread_ends_with_its_starter(chat):
    data, layout = chat
    inner: list[_Worker] = []
    with temporary_chat.turn(layout):
        def start_inner():
            inner.append(_Worker(data))
            inner[0].start()
        starter = threading.Thread(target=start_inner)
        starter.start()
        starter.join()
        assert inner[0].ask("nested_during.json") == (True, False)
    assert inner[0].ask("nested_after.json") == (False, True)
    inner[0].asks.put(None)


def test_a_pool_whose_first_worker_starts_in_the_turn_serves_ordinary_work_after(chat):
    data, layout = chat
    pool = ThreadPoolExecutor(max_workers=1)          # its worker thread is created by the first submit, in the turn

    def write(name):
        try:
            (data / name).write_text("kept", encoding="utf-8")
            return temporary_scope.active(), True
        except PermissionError:
            return temporary_scope.active(), False

    with temporary_chat.turn(layout):
        assert pool.submit(write, "pool_during.json").result() == (True, False)
    assert pool.submit(write, "pool_after.json").result() == (False, True)
    pool.shutdown()


def test_a_connection_opened_in_the_turn_writes_freely_afterwards(chat):
    data, layout = chat
    sqlite3.connect(data / "store.sqlite3").execute("CREATE TABLE kept (value TEXT)").connection.close()
    with temporary_chat.turn(layout):                  # a store's connection opened lazily in the turn, kept open
        connection = sqlite3.connect(data / "store.sqlite3", check_same_thread=False)
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("INSERT INTO kept VALUES ('the chat')")
    connection.execute("INSERT INTO kept VALUES ('ordinary')")
    connection.commit()
    assert connection.execute("SELECT value FROM kept").fetchall() == [("ordinary",)]
    connection.close()


def test_a_service_started_outside_the_chat_is_ordinary_from_its_start(chat):
    data, layout = chat
    show = [sys.executable, "-c", "import os; print(os.environ.get('HF_HOME', '-'))"]

    async def turn():
        with temporary_chat.turn(layout):
            with temporary_scope.outside():
                service = asyncio.create_task(asyncio.sleep(0, result=None))
                worker = _Worker(data)
                worker.start()
                program = subprocess.run(show, capture_output=True, text=True).stdout.strip()
                inside = temporary_scope.active()
            back = temporary_scope.active()            # the turn's own scope again after the start
            await service
            answer = worker.ask("service.json")
            worker.asks.put(None)
            return inside, back, answer, program

    inside, back, answer, program = asyncio.run(turn())
    assert inside is False and back is True
    assert answer == (False, True)                     # its worker writes as ordinary work, even during the turn
    assert str(layout.tmp_dir) not in program          # the program keeps this process's own cache folders


def test_outside_a_temporary_chat_nothing_changes():
    assert temporary_scope.current() is None
    with temporary_scope.outside():
        assert temporary_scope.current() is None
    assert temporary_scope.subprocess_env() == {}
