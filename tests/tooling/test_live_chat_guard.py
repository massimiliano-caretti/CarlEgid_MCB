"""
The long benches yield the GPU to the live CarlEgid (scripts/bench/live_chat_guard.py; the owner's decisions of
2026-12-01): they refuse the live engine as their own, wait while someone chats there, stop the STAGING turns when a
live chat starts mid-run, and never count such a run (discarded and rerun, or skipped). Fakes only: no engine.
"""

from __future__ import annotations

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import live_chat_guard as guard_module  # noqa: E402
from live_chat_guard import LiveChatGuard, NoGuard, bench_guard, live_chats, live_engine_problem, rerun_yielded  # noqa: E402

STAGING = "https://127.0.0.1:8783"


class Live:
    """The live engine's chats, scripted: each call pops the next answer (the last one stays)."""
    def __init__(self, *answers: list[str]):
        self.answers = list(answers)

    def __call__(self) -> list[str]:
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def make(live: Live, stopped: list[str]) -> LiveChatGuard:
    return LiveChatGuard(staging=STAGING, chats=live, stop=lambda base: stopped.append(base) or {"conversation_ids": ["b"]},
                         sleep=lambda seconds: None, log=lambda text: None)


def test_the_live_engine_is_never_the_bench_s_own():
    assert "live CarlEgid" in live_engine_problem("https://127.0.0.1:8780")
    assert "live CarlEgid" in live_engine_problem("http://localhost:8781/")
    assert live_engine_problem(STAGING) == "" and live_engine_problem("http://127.0.0.1:8784") == ""
    assert LiveChatGuard(staging="https://127.0.0.1:8780").staging == ""        # never stops a turn there


def test_an_unreachable_or_switched_off_live_engine_has_no_chats(monkeypatch):
    def broken(url: str) -> dict:
        raise OSError("connection refused")
    assert live_chats(["https://127.0.0.1:1"], get=broken) == []
    assert live_chats(["https://x", "http://x"], get=lambda url: {"conversation_ids": ["c1"]}) == ["c1"]
    monkeypatch.setenv("CARLEGID_LIVE_ENGINE", "off")
    assert live_chats() == [] and isinstance(bench_guard(STAGING), NoGuard)


def test_bench_guard_is_off_on_the_live_engine_and_without_an_engine_only_waits(monkeypatch):
    monkeypatch.setenv("CARLEGID_LIVE_ENGINE", "https://127.0.0.1:8780")
    monkeypatch.setattr(guard_module, "live_chats", lambda bases=None: [])
    assert isinstance(bench_guard("https://127.0.0.1:8780"), NoGuard)    # its own turns would be "live chats"
    assert isinstance(bench_guard(STAGING, off=True), NoGuard)           # grading another tool: no model
    minimal = bench_guard("")                                             # the minimal loop: waits, stops nothing
    try:
        assert minimal is not None and minimal.staging == ""
    finally:
        minimal.close()


def test_a_live_chat_before_a_run_is_waited_for_and_recorded():
    guard = make(Live(["c1"], ["c1"], []), [])
    guard.wait_idle()
    assert guard.summary()["pauses"] == 1 and guard.wait_idle() == 0.0


def test_a_live_chat_mid_run_stops_the_staging_turns_once_and_the_run_is_yielded():
    stopped: list[str] = []
    guard = make(Live([]), stopped)
    guard.run_started()
    guard.chats = Live(["c1"])
    assert guard.check() and guard.check()
    assert stopped == [STAGING]                                           # once per run
    assert guard.run_ended() == {"contended": True, "yielded": True}
    guard.chats = Live([])
    guard.run_started()
    assert guard.run_ended() == {"contended": False, "yielded": False} and guard.summary()["yields"] == 1


def test_a_contended_run_is_discarded_and_run_again_never_counted():
    stopped: list[str] = []
    guard = make(Live([]), stopped)
    calls: list[int] = []

    def one_run() -> int:
        calls.append(1)
        if len(calls) == 1:
            guard.chats = Live(["c1"], ["c1"], [])                       # a live chat during the first run, then over
            raise ConnectionError("the stopped turn's stream broke")
        guard.chats = Live([])
        return 42

    assert guard.measure(one_run, (ConnectionError,)) == 42
    assert len(calls) == 2 and guard.summary()["discarded"] == 1
    with pytest.raises(ConnectionError):                                  # an error with no live chat is a real one
        guard.measure(lambda: (_ for _ in ()).throw(ConnectionError("down")), (ConnectionError,))


def test_a_yielded_coding_task_is_skipped_not_failed():
    guard = make(Live([]), [])
    pause = guard.task_started()
    guard.chats = Live(["c1"])
    fields = guard.row_fields(pause)
    assert fields["live_contended"] and "yielded to a live chat" in fields["skipped"] and fields["live_yielded"]
    guard.chats = Live([])
    guard.task_started()
    assert guard.row_fields(0.0) == {"live_pause_s": 0.0, "live_contended": False}


def test_a_minimal_loop_task_a_live_chat_overlapped_is_skipped_too():
    """Nothing to stop (the minimal loop talks to Ollama): the task shared the GPU, so it is not counted either (the
    full arm's overlapped tasks are rerun: the minimal arm's must be too, or the A/B is biased)."""
    guard = LiveChatGuard(staging="", chats=Live([]), stop=lambda base: {}, sleep=lambda seconds: None,
                          log=lambda text: None)
    pause = guard.task_started()
    guard.chats = Live(["c1"])
    fields = guard.row_fields(pause)
    assert fields["live_yielded"] and "shared the GPU" in fields["skipped"] and guard.summary()["yields"] == 0


def test_no_guard_never_waits_and_adds_nothing_to_a_row():
    guard = NoGuard().start()
    assert guard.task_started() == 0.0 and guard.row_fields(0.0) == {} and guard.summary() is None
    assert guard.wait_idle() == 0.0 and guard.run_started() is None
    assert guard.run_ended() == {"contended": False, "yielded": False}
    assert guard.measure(lambda: 7, (ConnectionError,)) == 7


def test_a_yielded_attempt_runs_again_in_its_own_folder_at_most_three_times():
    rows: list[dict] = []
    seen = []
    for attempt, rerun in rerun_yielded(range(1, 3), rows):
        seen.append((attempt, rerun))
        rows.append({"live_yielded": attempt == 1 and rerun == 0})        # attempt 1 yields once, then is graded
    assert seen == [(1, 0), (1, 1), (2, 0)]
    rows, seen = [], []
    for attempt, rerun in rerun_yielded([1], rows):
        seen.append(rerun)
        rows.append({"live_yielded": True})                               # yields every time: stays skipped
    assert seen == [0, 1, 2, 3]


def test_the_address_that_answered_is_asked_first(monkeypatch):
    """A plain-http live engine logged an invalid request at every poll of a trial (the https attempt before it)."""
    monkeypatch.setattr(guard_module, "_answered", [])
    monkeypatch.setattr(guard_module, "owner_paused", lambda: False)
    bases, asked, down = ["https://live", "http://live"], [], {"https://live"}

    def get(url):
        asked.append(url.split("/api")[0])
        if asked[-1] in down:
            raise OSError("wrong version number")
        return {"conversation_ids": ["a"], "on": True}

    assert live_chats(bases, get) == ["a"] and asked == ["https://live", "http://live"]
    assert guard_module.live_quiet(bases, get) and live_chats(bases, get) == ["a"] and asked[2:] == ["http://live"] * 2
    down = {"http://live"}                                  # the engine now answers on https: found at the next poll
    assert live_chats(bases, get) == ["a"] and live_chats(bases, get) == ["a"]
    assert asked[4:] == ["http://live", "https://live", "https://live"]
    down = {"http://live", "https://live"}
    assert live_chats(bases, get) == [] and guard_module.live_quiet(bases, get) is False
