"""
Drafts count as probes (agent.probe_drafts, engine/coding/strategies/probe_scripts.py). Night trial 2026-12-20 v2/16
(docs/research/2026-12-21-ca0-new3arm-forensics.md): qwen3.5:9b wrote eight run_python scripts defining
moving_median_heap, moving_median_bisect... and never edited sensors/stats.py; they printed little, so the print rule
never counted them.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.coding.strategies.probe_scripts import ProbeCounter, counter_for, is_draft, request_names

REQUEST_16 = ("Il report giornaliero dei sensori ci mette troppo: sensors.stats.moving_median su una serie di 300.000 "
              "letture con finestra 1001 impiega decine di secondi. Rendila veloce mantenendo gli stessi risultati.")
DRAFT = ("import time\nimport heapq\n\ndef moving_median_heap(values, window):\n    result = []\n    return result\n\n"
         "start = time.perf_counter()\nprint(len(moving_median_heap(list(range(1000)), 11)))\n")
BENCHMARK = ("import time\nfrom sensors.stats import moving_median\nstart = time.perf_counter()\n"
             "moving_median(list(range(300000)), 1001)\nprint(time.perf_counter() - start)\n")


def test_the_request_names_are_its_code_words():
    assert request_names(REQUEST_16) == {"moving_median"}
    assert request_names("Change formatMoney(cents) in money.js; find_duplicates too") == {"formatMoney",
                                                                                           "find_duplicates"}
    assert request_names("Make the report faster, please") == frozenset()


def test_a_draft_defines_the_requested_function_a_benchmark_only_calls_it():
    names = request_names(REQUEST_16)
    assert is_draft(DRAFT, names)
    assert is_draft("def moving_median(values, window):\n    return []\n", names)
    assert not is_draft(BENCHMARK, names)
    assert not is_draft("def moving_mean(values):\n    pass\n", names)
    assert not is_draft(DRAFT, frozenset())


def loop_with(mode: str, request: str = REQUEST_16):
    agent = SimpleNamespace(probe_nudge="on", probe_cap=3, probe_cap_strict=True, probe_drafts=mode)
    settings = SimpleNamespace(agent=agent)
    model = SimpleNamespace(name="qwen3.5:9b", parameter_size="9.0B", size_bytes=6_900_000_000)
    loop = SimpleNamespace(_request_text=request, _config=SimpleNamespace(model=model), notes=[],
                           _trace=SimpleNamespace(event=lambda *a, **k: None), _step_progress=False)
    loop.add_note = loop.notes.append
    return counter_for(settings), loop, settings


def run_drafts(counter, loop, count: int) -> list[str]:
    refused = []
    for _ in range(count):
        call = {"name": "run_python", "arguments": {"code": DRAFT}}
        text = counter.refuse(loop, call)
        if text:
            refused.append(text)
            continue
        counter.after_call(loop, call, edited=False, progress_before=False)
    return refused


def test_drafts_in_a_row_meet_the_nudge_and_the_cap_when_on():
    counter, loop, _ = loop_with("on")
    refused = run_drafts(counter, loop, 8)
    assert len(loop.notes) == 2 and len(refused) == 5          # nudge at 2, closed at 3, the next five not run
    counter.after_call(loop, {"name": "edit_file", "arguments": {"path": "sensors/stats.py"}}, edited=True,
                       progress_before=False)
    assert not run_drafts(counter, loop, 1)                     # an edit reopens the scripts


def test_off_keeps_the_print_rule_alone():
    counter, loop, _ = loop_with("off")
    assert not run_drafts(counter, loop, 8) and not loop.notes


def test_a_benchmark_never_counts():
    counter, loop, _ = loop_with("on")
    for _ in range(6):
        call = {"name": "run_python", "arguments": {"code": BENCHMARK}}
        assert not counter.refuse(loop, call)
        counter.after_call(loop, call, edited=False, progress_before=False)
    assert not loop.notes


def test_probe_counter_default_has_no_targets():
    assert ProbeCounter(cap=3, strict=True).targets == frozenset()


def test_auto_is_on_for_a_small_model():
    counter, loop, _ = loop_with("auto")
    assert len(run_drafts(counter, loop, 8)) == 5
