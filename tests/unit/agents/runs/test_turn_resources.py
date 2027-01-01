"""
BENCH-HONEST: a coding turn's machine cost (engine/agents/runs/turn_resources.py) and the false completion of the
solution costs (engine/agents/runs/solution_cost.py summary), with fake readers: no GPU, no nvidia-smi.

  - the sampler runs in its own thread only while a window is open; begin / end cost well under 1 ms on the turn's
    path; what was not measured is None (no GPU, a turn shorter than two GPU readings), never 0;
  - the summary's false completion keeps claimed done, contradicted, reopened and unknown apart (a turn with no claim
    check is unknown, never "did not claim"), its rate None when no turn claimed done;
  - the entry carries attempts, the claim check and the resources; the summary their peaks and sums.
"""

from __future__ import annotations

import threading
import time

from engine.agents.runs import solution_cost, turn_resources
from engine.agents.runs.delivery_outcome import FIELD as AFTER_DELIVERY


def _sampler(gpu=None, rss=100.0):
    readings = {"gpu": gpu}
    return turn_resources.Sampler(sample_s=0.01, gpu_every=1, nvidia_smi="",
                                  read_rss=lambda: (rss, ""), read_gpu=lambda _: readings["gpu"]), readings


def test_the_sampler_measures_while_a_window_is_open_and_stops_after():
    sampler, readings = _sampler(gpu=(3000.0, 0.5))
    window = sampler.begin()
    deadline = time.monotonic() + 5
    while window.gpu_seconds is None and time.monotonic() < deadline:
        time.sleep(0.01)
    readings["gpu"] = (4200.0, 1.0)
    time.sleep(0.05)
    found = sampler.end(window)
    assert found["peak_rss_mb"] == 100.0 and found["peak_vram_mb"] == 4200.0
    assert found["gpu_seconds"] is not None and found["gpu_seconds"] >= 0
    deadline = time.monotonic() + 5
    while sampler._thread is not None and time.monotonic() < deadline:     # no window: the thread ends
        time.sleep(0.01)
    assert sampler._thread is None


def test_no_gpu_is_not_measured_never_zero():
    sampler, _ = _sampler(gpu=None)
    window = sampler.begin()
    time.sleep(0.05)
    found = sampler.end(window)
    assert found["peak_vram_mb"] is None and found["gpu_seconds"] is None and found["peak_rss_mb"] == 100.0
    assert turn_resources.end(None) == {"peak_rss_mb": None, "peak_vram_mb": None, "gpu_seconds": None}
    assert turn_resources.end_run("never-opened")["peak_rss_mb"] is None


def test_begin_and_end_cost_well_under_a_millisecond_on_the_turns_path():
    """The event loop only opens and closes a window (the sampling is in the thread): < 1 ms per turn."""
    sampler, _ = _sampler(gpu=None)
    keep = sampler.begin()                       # the thread already running, as after the first coding turn
    rounds = 200
    started = time.perf_counter()
    for _ in range(rounds):
        sampler.end(sampler.begin())
    per_turn_ms = (time.perf_counter() - started) / rounds * 1000
    sampler.end(keep)
    assert per_turn_ms < 1.0, per_turn_ms


def test_the_real_rss_reader_and_the_run_windows():
    value, _source = turn_resources.rss_mb()
    assert value is None or value > 1.0
    turn_resources.begin_run("run-1")
    found = turn_resources.end_run("run-1")
    assert set(found) >= {"peak_rss_mb", "peak_vram_mb", "gpu_seconds"}
    assert "run-1" not in turn_resources._BY_RUN
    turn_resources.begin_run(None)               # no run id: nothing opened
    assert not any(isinstance(key, type(None)) for key in turn_resources._BY_RUN)
    assert all(thread.name != "turn-resources" or thread.daemon for thread in threading.enumerate())


def _entry(outcome, claims=None, after=None, **extra):
    entry = {"outcome": outcome, "seconds": 10.0, "claims": claims, **extra}
    if after:
        entry[AFTER_DELIVERY] = {"outcome": after, "reason": "x", "at": 1.0}
    return entry


def test_false_completion_keeps_claimed_contradicted_reopened_and_unknown_apart():
    done = {"claimed_done": True, "verified": True, "contradicted": 0}
    entries = [_entry("accepted", done),                                             # a true completion
               _entry("failed", {**done, "verified": False}),                        # claimed done, the turn failed
               _entry("accepted", {**done, "contradicted": 1}),                      # the evidence contradicts it
               _entry("accepted", done, after="reopened"),                           # came back later
               _entry("accepted", {"claimed_done": False, "verified": False, "contradicted": 0}),
               _entry("accepted", None)]                                             # no claim check: unknown
    found = solution_cost.false_completion(entries)
    assert found == {"claimed_done": 4, "contradicted": 2, "reopened": 1, "unknown": 1, "false": 3, "rate": 0.75}
    nothing = solution_cost.false_completion([_entry("accepted", None)])
    assert nothing["rate"] is None and nothing["unknown"] == 1 and nothing["claimed_done"] == 0
    summary = solution_cost.summary(entries)
    assert summary["false_completion"] == found and "resources" in summary


def test_the_machine_cost_of_the_measured_turns_only():
    entries = [_entry("accepted", attempts=1, peak_rss_mb=900.0, peak_vram_mb=5000.0, gpu_seconds=30.0),
               _entry("failed", attempts=3, peak_rss_mb=1200.0, peak_vram_mb=None, gpu_seconds=None),
               _entry("accepted")]                                                   # an older entry: unknown
    found = solution_cost.machine_cost(entries)
    assert found == {"peak_rss_mb": 1200.0, "peak_vram_mb": 5000.0, "gpu_seconds": 30.0, "gpu_measured_turns": 1,
                     "attempts": 4, "attempts_per_accepted": 2.0, "unmeasured_turns": 1}
    assert solution_cost.machine_cost([_entry("accepted")])["gpu_seconds"] is None


def test_the_entry_carries_attempts_claims_and_resources():
    from types import SimpleNamespace

    loop = SimpleNamespace(_config=SimpleNamespace(coding=True, model=SimpleNamespace(name="m")), tool_log=[("edit_file", True)], last_test_ok=True,
                           prompt_tokens=10, output_tokens=5, model="m", status="ok")
    selections = [{"selector": "best_of_n", "candidates": 3, "valid": 2, "chosen_valid": True}]
    entry = solution_cost.turn_entry(loop, "done", {"selections": selections}, 12.0, "full", "r1",
                                     claims={"claimed_done": True, "verified": True, "contradicted": 0, "claims": []},
                                     resources={"peak_rss_mb": 800.0, "peak_vram_mb": None, "gpu_seconds": None})
    assert entry["attempts"] == 3
    assert entry["claims"] == {"claimed_done": True, "verified": True, "contradicted": 0}
    assert entry["peak_rss_mb"] == 800.0 and entry["peak_vram_mb"] is None and entry["gpu_seconds"] is None
    unchecked = solution_cost.turn_entry(loop, "done", None, 1.0, "full", "r2")
    assert unchecked["claims"] is None and unchecked["attempts"] == 1 and unchecked["peak_rss_mb"] is None
