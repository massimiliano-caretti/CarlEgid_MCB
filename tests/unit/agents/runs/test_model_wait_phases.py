"""
A model wait told only afterwards (a llama-server started inside the call while the phase said "reading_prompt",
Ollama's load_duration) moves to the waiting phase of the turn's ledger, so the phases record shows it as waiting_s,
not as overhead (measured 2026-12-17: waiting_s 0.0, overhead_s 180 for a turn whose model took 85 s to start).
"""

from __future__ import annotations

from engine.agents.runs import activity
from engine.agents.runs.phase_ledger import PhaseLedger
from engine.agents.runs.phase_split import PhaseTotals, ledger_times
from engine.llm.residency.model_waits import ModelWaits


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_a_start_up_inside_reading_the_prompt_moves_to_loading():
    ledger = PhaseLedger("working", 0.0)
    ledger.switch("reading_prompt", 1.0)                   # the call starts; the server starts inside it
    ledger.switch("writing", 101.0)                        # 85 s start-up + 15 s reading
    assert ledger.moved_to_waiting(1.0, 86.0) == 85.0
    seconds = ledger.categories(110.0)
    assert seconds["waiting_loading"] == 85.0 and seconds["prefill"] == 15.0
    assert sum(seconds.values()) == 110.0                  # the turn's total never changes


def test_a_wait_already_shown_as_loading_or_permission_stays_where_it_is():
    ledger = PhaseLedger("reading_prompt", 0.0)
    ledger.switch("loading_model", 60.0)                   # the slow-first-token check saw the load after 60 s
    ledger.switch("waiting_permission", 85.0)
    ledger.switch("writing", 90.0)
    assert ledger.moved_to_waiting(0.0, 85.0) == 60.0      # only the part shown as reading
    seconds = ledger.categories(95.0)
    assert seconds["waiting_loading"] == 85.0 and seconds["prefill"] == 0.0 and seconds["permission"] == 5.0


def test_a_wait_in_the_running_phase_is_moved_too():
    ledger = PhaseLedger("reading_prompt", 0.0)
    assert ledger.moved_to_waiting(0.0, 40.0) == 40.0
    raw = ledger.raw(50.0)
    assert raw["loading_model"] == 40.0 and raw["reading_prompt"] == 10.0


def test_the_turns_meter_feeds_the_trackers_ledger_and_the_phases_record():
    clock, sent = Clock(), []
    tracker = activity.ActivityTracker(sent.append, clock=clock)
    tracker.activate()
    tracker.step_start("inkling", 32768, 9000, True, None, False)      # llama.cpp: loaded unknown -> reading_prompt
    meter = ModelWaits(clock=clock, on_wait=tracker.model_waited)
    clock.now += 85.0
    meter.add(clock.now - 85.0, clock.now)                 # the server is up (note_load)
    clock.now += 15.0
    totals = PhaseTotals()
    totals.add_call(9000, 100, {"prompt_eval_duration": 15e9, "eval_duration": 5e9}, 20.0)
    clock.now += 5.0
    phases = totals.summary(**ledger_times(tracker))
    assert phases["waiting_s"] == 85.0
    assert phases["overhead_s"] == 0.0
    tracker.close()
    tracker.model_waited(0.0, 1.0)                         # after the end of the turn: nothing, no error
