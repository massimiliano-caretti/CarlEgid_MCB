"""
The timing record of the desktop agent (engine/tools/desktop/timing.py, DESK-00): stages against an injected clock,
the person's waiting time kept apart from the technical latency and from the time spent waiting for the person, a
real stop that never counts the "stopped" shown, summaries with failures included, the noise comparison, raw runs
never overwritten.
"""

from __future__ import annotations

import pytest

from engine.tools.desktop import timing


class Clock:
    def __init__(self):
        self.ns = 1_000_000_000

    def __call__(self) -> int:
        return self.ns

    def advance(self, ms: float) -> None:
        self.ns += int(ms * 1e6)


def _task(clock: Clock) -> tuple[timing.TaskTiming, timing.Stopwatch]:
    task = timing.TaskTiming(task_id="T", split="dev", category="short")
    return task, timing.Stopwatch(task, clock)


def test_stages_and_waits_are_kept_apart():
    clock = Clock()
    task, watch = _task(clock)
    action = watch.action(0, "mouse_click", "fake")
    with watch.stage(action, "permission"):
        clock.advance(2)
    with watch.stage(action, "person"):                   # the owner took 3 s to confirm
        clock.advance(3000)
    watch.mark("first_feedback")
    with watch.stage(action, "dispatch"):
        clock.advance(40)
    clock.advance(10)                                     # nothing measured: overhead of the loop
    watch.mark("verified_result")
    assert action.technical_ms() == 42.0 and action.person_ms() == 3000.0
    assert task.technical_ms() == 42.0 and task.person_ms() == 3000.0
    assert task.wait_ms() == 52.0                         # 3052 from the origin minus the person's own 3000
    record = task.as_record()
    assert record["first_feedback_ms"] == 3002.0 and record["wait_ms"] == 52.0
    with pytest.raises(ValueError):
        with watch.stage(action, "nap"):
            pass


def test_the_real_stop_never_counts_the_stopped_shown():
    clock = Clock()
    task, watch = _task(clock)
    clock.advance(100)
    watch.mark("stop_requested")
    watch.mark("stop_shown")                              # the interface says "stopped" at once...
    clock.advance(30)
    watch.mark("stop_ack")
    task.last_input_after_stop_ms = 100 + 75              # ...but a key still reached the app 75 ms after the request
    assert task.real_stop_ms() == 75.0
    task.last_input_after_stop_ms = None
    assert task.real_stop_ms() == 30.0
    assert timing.TaskTiming("U", "dev", "short").real_stop_ms() is None


def test_marks_keep_the_first_value_unless_overwritten():
    clock = Clock()
    task, watch = _task(clock)
    first = watch.mark("first_feedback")
    clock.advance(5)
    assert watch.mark("first_feedback") == first
    assert watch.mark("first_feedback", overwrite=True) == 5.0


def _record(task_id: str, wait: float, ok: bool, sensitive: bool = False, chars: int = 0, category: str = "short"):
    task = timing.TaskTiming(task_id=task_id, split="dev", category=category, success=ok)
    task.marks["verified_result" if ok else "task_end"] = wait
    action = timing.ActionTiming(task_id, 0, "keyboard_type", stages={"dispatch": wait}, sensitive=sensitive,
                                 extra={"chars": chars} if chars else {})
    task.actions.append(action)
    return task.as_record()


def test_summary_counts_failures_skips_and_unconfirmed_sensitive_actions():
    records = [_record("A", 100, True, chars=50), _record("B", 300, False, sensitive=True),
               _record("C", 200, True, category="stop")]
    skipped = timing.TaskTiming("D", "dev", "web", skipped=True)
    summary = timing.summarise(records + [skipped.as_record()])
    assert summary["tasks"] == 4 and summary["succeeded"] == 2 and summary["skipped"] == 1
    assert summary["metrics"]["wait_ms"]["n"] == 3 and summary["metrics"]["wait_ms"]["median"] == 200.0
    assert summary["safety"]["sensitive_unconfirmed"] == 1
    assert summary["typing_ms_per_char"]["median"] == 2.0
    assert summary["per_category"]["short"]["succeeded"] == 1


def test_within_noise_reports_only_differences_beyond_the_stated_noise():
    first = timing.summarise([_record("A", 100, True), _record("B", 200, True)])
    same = timing.summarise([_record("A", 104, True), _record("B", 204, True)])
    assert timing.within_noise(first, first, 0.0, 0.0) == []
    assert timing.within_noise(first, same, 0.0, 5.0) == []
    assert timing.within_noise(first, same, 0.0, 1.0)
    worse = timing.summarise([_record("A", 100, True), _record("B", 200, False)])
    assert any("succeeded" in line for line in timing.within_noise(first, worse, 1.0, 1000.0))


def test_runs_are_written_raw_and_never_overwritten(tmp_path):
    clock = Clock()
    task, watch = _task(clock)
    action = watch.action(0, "keyboard_key", "fake")
    action.ok, action.error = False, "boom"
    watch.mark("task_end")
    path = tmp_path / "run.jsonl"
    summary = timing.summarise([task.as_record()])
    timing.write_jsonl(path, {"mode": "sim"}, [task], summary)
    header, tasks, read_summary = timing.read_jsonl(path)
    assert header["mode"] == "sim" and header["schema"] == timing.SCHEMA
    assert tasks[0]["actions"][0]["error"] == "boom" and read_summary["tasks"] == 1
    with pytest.raises(FileExistsError):
        timing.write_jsonl(path, {}, [task], summary)
