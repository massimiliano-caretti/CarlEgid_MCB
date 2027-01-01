"""
UNS-17: the guarded restart (engine/app/idle_restart.py) waits while a chat runs or a person sleeps, stops and starts
CarlEgid once nobody does, waits again when the stop is refused, gives up after its limit, and runs one at a time.
No process is started and no engine is stopped: the stop, the start and the spawn are fakes.
"""

from __future__ import annotations

import json
import os

from engine.app import idle_restart
from engine.app.stop_guard import BUSY


def never(*args, **kwargs):
    raise AssertionError("CarlEgid must not be stopped or started here")


def config(tmp_path) -> dict:
    return {"paths": {"data_dir": str(tmp_path)}}


def test_it_waits_until_nobody_chats_or_sleeps_then_restarts(tmp_path):
    answers = [["a chat turn is running (c1)"], ["a person is asleep"], []]
    calls, slept = [], []

    def stop(cfg):
        calls.append("stop")
        return 0

    def start(cfg, browser=True):
        calls.append(("start", browser))
        return 0
    code = idle_restart.run(config(tmp_path), check_every_s=30, sleep=slept.append,
                            reasons=lambda cfg: answers.pop(0), stop=stop, start=start, running=lambda cfg: True)
    assert code == 0 and calls == ["stop", ("start", False)] and slept == [30, 30]
    state = idle_restart.status(tmp_path)
    assert state["state"] == "done" and state["pid"] == os.getpid() and state["waiting_for"] == []


def test_a_refused_stop_waits_again_and_the_limit_gives_up(tmp_path):
    answers, stops = [[], [], ["a person is asleep"]], [BUSY, 0]
    started = []
    idle_restart.run(config(tmp_path), sleep=lambda s: None, reasons=lambda cfg: answers.pop(0) if answers else [],
                     stop=lambda cfg: stops.pop(0), start=lambda cfg, browser=True: started.append(browser),
                     running=lambda cfg: True)
    assert started == [False] and stops == []
    code = idle_restart.run(config(tmp_path), max_wait_s=0, sleep=lambda s: None,
                            reasons=lambda cfg: ["a chat turn is running (c2)"], stop=never, start=never)
    state = idle_restart.status(tmp_path)
    assert code == 1 and state["state"] == "gave_up" and state["waiting_for"] == ["a chat turn is running (c2)"]
    # CarlEgid stopped meanwhile (no engine behind this data folder): never started from here
    code = idle_restart.run(config(tmp_path), sleep=lambda s: None, reasons=lambda cfg: [], stop=never, start=never)
    assert code == 1 and idle_restart.status(tmp_path)["state"] == "not_running"


def test_one_request_at_a_time_and_a_dead_helper_reads_as_cancelled(tmp_path):
    spawned = []

    def spawn(data_dir):
        spawned.append(data_dir)
        return os.getpid()                      # "alive": this test's own process
    first = idle_restart.schedule(tmp_path, spawn=spawn)
    assert first["state"] == "waiting" and first["pid"] == os.getpid()
    path = idle_restart.state_path(tmp_path)
    state = json.loads(path.read_text())
    path.write_text(json.dumps({**state, "pid": os.getpid()}))
    assert idle_restart.schedule(tmp_path, spawn=spawn)["state"] == "waiting" and len(spawned) == 1
    path.write_text(json.dumps({**state, "pid": 2 ** 22 + 12345, "requested_at": 0}))   # gone long ago
    assert idle_restart.status(tmp_path)["state"] == "cancelled"
    assert idle_restart.cancel(tmp_path)["state"] == "cancelled"                       # nothing to kill
    assert idle_restart.status(tmp_path / "nothing") == {"state": ""}
