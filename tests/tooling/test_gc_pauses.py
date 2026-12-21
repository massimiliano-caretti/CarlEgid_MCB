"""
The full-collection bench of the chat turns (bench/latency/gc_pauses.py, PERF-14): the pure parts on fabricated
values (a collection placed inside a turn or between turns, the 20 ms target, the report) and the leak check, which
finds a reference cycle a freeze had hidden from the collector.
"""

from __future__ import annotations

import gc

from bench.latency import gc_pauses


def recorder_with(windows, collections) -> gc_pauses.Recorder:
    recorder = gc_pauses.Recorder()
    recorder.windows = list(windows)
    recorder.collections = [{"at": at, "ms": ms, "collected": freed} for at, ms, freed in collections]
    return recorder


def test_collections_are_placed_inside_a_turn_or_between_turns_after_the_start_up():
    recorder = recorder_with([(10.0, 11.0), (12.0, 13.0)],
                             [(5.0, 90.0, 1), (10.5, 40.0, 100), (11.5, 3.0, 7), (12.9, 25.0, 50), (14.0, 2.0, 0)])
    found = gc_pauses.split(recorder, after=9.0)                     # the start-up's collection at 5.0 is left out
    assert found["inside_turns"] == {"n": 2, "median": 32.5, "max": 40.0, "total": 65.0}
    assert found["between_turns"] == {"n": 2, "median": 2.5, "max": 3.0, "total": 5.0}
    assert found["freed_inside"] == 150


def test_the_target_is_no_full_collection_over_20_ms_inside_a_turn():
    met = {"collections": {"inside_turns": {"max": 20.0}}}
    missed = {"collections": {"inside_turns": {"max": 20.1}}}
    assert gc_pauses.verdict(met)["full_collection_in_turn_ms"]["met"] is True
    assert gc_pauses.verdict(missed)["full_collection_in_turn_ms"]["met"] is False


def test_the_recorder_times_only_full_collections():
    recorder = gc_pauses.Recorder()
    recorder.on_gc("start", {"generation": 0})
    recorder.on_gc("stop", {"generation": 0, "collected": 3})
    recorder.on_gc("start", {"generation": 2})
    recorder.on_gc("stop", {"generation": 2, "collected": 5})
    assert len(recorder.collections) == 1 and recorder.collections[0]["collected"] == 5


def test_the_report_names_the_numbers_and_the_verdict():
    result = {"turns": 3, "pause_ms": 1100.0, "loop": "uvloop", "settings": [],
              "collections": {"inside_turns": gc_pauses.spread([30.0]), "between_turns": gc_pauses.spread([2.0, 4.0]),
                              "freed_inside": 9},
              "rss_mb": {"start": 200.0, "end": 210.0}, "idle_heap": {"refreezes": 1},
              "leak": {"frozen": 10, "hidden_garbage": 0, "types": {}, "survivors": {"n": 5, "types": {}}}}
    result["targets"] = gc_pauses.verdict(result)
    text = gc_pauses.report(result)
    assert "inside turns:  n=1 median=30.0 ms max=30.0 ms" in text and "uvloop loop" in text
    assert "leak check: 0 objects" in text and "NOT MET" in text


def test_the_leak_check_finds_a_cycle_a_freeze_hid():
    gc.collect()

    class Node:
        pass

    first, second = Node(), Node()
    first.other, second.other = second, first
    gc.freeze()                                       # the cycle is alive when frozen...
    try:
        del first, second                             # ...and garbage later: no collection sees it any more
        found = gc_pauses.leak_check()
    finally:
        gc.unfreeze()
    assert found["hidden_garbage"] >= 2 and found["types"].get("Node", 0) == 2
    assert gc.get_freeze_count() == 0 and gc.garbage == []
