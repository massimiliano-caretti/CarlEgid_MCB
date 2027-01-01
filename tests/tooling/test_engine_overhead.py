"""
The offline engine-overhead harness (bench/latency/engine_overhead.py, TODO_LIST L2.2), its turn-module lister
(bench/latency/turn_modules.py) and its summary-request counter (bench/latency/summary_calls.py, PERF-1): the pure
parts on fabricated values, then a short real run through ChatRunner.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import yaml

from bench.latency import engine_overhead as harness
from bench.latency import summary_calls
from bench.latency import turn_modules


def test_percentile_and_spread():
    assert harness.percentile([], 0.9) == 0.0
    assert harness.percentile([5, 1, 3, 2, 4, 6, 7, 8, 9, 10], 0.9) == 9
    assert harness.spread([10.0, 20.0, 30.0]) == {"median": 20.0, "p90": 30.0, "max": 30.0}
    assert harness.spread([]) == {"median": 0.0, "p90": 0.0, "max": 0.0}


def test_tool_change_names_how_a_list_moved():
    assert harness.tool_change(["a", "b"], ["a", "b"], same_digest=True) == ""
    assert harness.tool_change(["a", "b"], ["a", "b"], same_digest=False) == "definitions"
    assert harness.tool_change(["a", "b"], ["b", "a"], same_digest=False) == "order"
    assert harness.tool_change(["a"], ["a", "b"], same_digest=False) == "added"
    assert harness.tool_change(["a", "b"], ["a"], same_digest=False) == "removed"
    assert harness.tool_change(["a", "b"], ["a", "c"], same_digest=False) == "swapped"


def turn(tools="t1", previous_tools="t1", system="s", previous_system="s", removed=(), **extra) -> dict:
    return {"first_tools": tools, "previous_tools": previous_tools, "first_system": system,
            "previous_system": previous_system, "tools_removed": list(removed), "total_ms": 50.0, "prep_ms": 20.0,
            "gaps_ms": [], "loop_lag_ms": 1.0, "side_calls": 0, "requests": 1, **extra}


def test_restarts_count_a_list_started_again_apart_from_a_list_that_grew():
    turns = [turn(), turn(tools="t2", tool_change="added"),
             turn(tools="t3", tool_change="swapped", removed=["weather", "calendar_add_event"]),
             turn(tools="t4", tool_change="swapped", removed=["recall_context"]),      # the loop's own budget choice
             turn(system="s2"), {"total_ms": 1.0}]                                      # a chat's first: not counted
    counted = harness.restarts(turns)
    assert counted["turns"] == 5 and counted["tools"] == 3 and counted["system"] == 1
    assert counted["restarted"] == 1 and counted["restart_share"] == 0.2
    assert counted["kinds"] == {"added": 1, "swapped": 2}


def test_summary_and_verdict():
    turns = [turn(prep_ms=100.0, total_ms=150.0, gaps_ms=[5.0]), turn(prep_ms=150.0, total_ms=400.0)]
    summary = harness.summary(turns, reference_s=2.0)
    assert summary["prep_ms"]["max"] == 150.0 and summary["gap_ms"]["median"] == 5.0
    assert summary["prep_share_p90"] == round(150 / 2150, 4)
    results = {"scenarios": {"light": summary}, "stalls": [{"lag_ms": 120.0}], "cold_stalls": [{"lag_ms": 260.0}]}
    targets = harness.verdict(results)
    assert targets["prep_share"]["met"] and targets["tool_list_restarts"]["met"] and targets["stall_ms"]["met"]
    assert not targets["first_turn_stall_ms"]["met"] and targets["first_turn_stall_ms"]["value"] == 260.0
    slow = harness.verdict({**results, "scenarios": {"light": harness.summary(turns, reference_s=0.5)}})
    assert not slow["prep_share"]["met"]


def test_stalls_are_split_by_the_turn_they_fell_in_and_named_by_their_line():
    windows = [(0.0, 1.0, True), (1.0, 2.0, False)]
    stalls = [{"at": 0.5, "lag_ms": 300.0}, {"at": 1.5, "lag_ms": 60.0}, {"at": 9.0, "lag_ms": 500.0}]
    warm, cold = harness.split_stalls(stalls, windows)
    assert warm == [stalls[1]] and cold == [stalls[0]]          # a stall outside every turn (filling a chat): dropped
    assert harness.where({"stack": "  File x\n  origin: engine/a.py:3 in f\n"}) == "engine/a.py:3 in f"
    assert harness.where({"stack": '  File "/r/engine/b.py", line 7, in g\n'}) == "b.py:7, in g"
    assert harness.where({"stack": ""}) == "(no engine frame)"


def test_the_fake_embedding_is_deterministic_and_close_for_shared_words():
    first, again = harness.bag_of_words("read the notes file"), harness.bag_of_words("read the notes file")
    assert first == again and len(first) == harness.EMBED_SIZE and sum(first) == 4.0


def test_the_shipped_switches_are_put_back_and_settings_are_set(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump({"agent": {"domain_agents": True}, "performance": {"warm_turn_path": False},
                                      "ollama": {"latest_note_only": False}}), encoding="utf-8")
    harness.as_shipped(config)
    shipped = yaml.safe_load((harness.ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    written = yaml.safe_load(config.read_text(encoding="utf-8"))
    for section, key in harness.SHIPPED:
        assert written[section][key] == shipped[section][key]
    settings = SimpleNamespace(performance=SimpleNamespace(warm_turn_path=True, loop_lag_ms=200))
    harness.apply_settings(settings, ["performance.warm_turn_path=false", "performance.loop_lag_ms=50"])
    assert settings.performance.warm_turn_path is False and settings.performance.loop_lag_ms == 50


def test_the_turn_module_lister_keeps_the_engine_modules_and_packs_them():
    names = ["json", "engine.agents.loop.x", "engine.api.routes.chat", "engine.coding.y"]
    assert turn_modules.engine_modules(names) == ["engine.agents.loop.x", "engine.coding.y"]
    text = turn_modules.as_tuple("NAMES", [f"engine.module_{n}" for n in range(30)], "30 modules")
    assert text.startswith("# 30 modules\nNAMES = (\n") and text.endswith("\n)")
    assert all(len(line) <= turn_modules.WIDTH for line in text.splitlines())
    namespace: dict = {}
    exec(text, namespace)
    assert namespace["NAMES"] == tuple(f"engine.module_{n}" for n in range(30))


def test_a_short_run_through_the_real_chat_runner(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
    args = harness.arguments(["--light", "2", "--tools", "2", "--long", "40", "--long-turns", "1", "--mixed", "3",
                              "--repeats", "1", "--no-startup"])
    results = asyncio.run(harness.measure(services, args, workspace))
    scenarios = results["scenarios"]
    assert set(scenarios) == set(harness.SCENARIOS)
    assert scenarios["light"]["turns"] == 2 and scenarios["light"]["requests"] == 1
    assert scenarios["tools"]["requests"] == 2 and scenarios["tools"]["gap_ms"]["max"] > 0   # read_file, then answer
    for name in harness.SCENARIOS:
        assert 0 < scenarios[name]["prep_ms"]["median"] <= scenarios[name]["total_ms"]["median"]
        assert scenarios[name]["restarts"]["turns"] == scenarios[name]["turns"]
        assert len(results["first_turns"][name]["total_ms"]) == 1
    assert set(results["targets"]) == {"prep_share", "tool_list_restarts", "stall_ms", "first_turn_stall_ms"}
    assert "light" in harness.report(results) and results["phases"].get("turn.total", {}).get("count", 0) >= 10


@pytest.mark.parametrize("scenario", harness.SCENARIOS)
def test_every_scenario_has_a_message_and_a_script(scenario):
    message, scripts = harness.turn_script(scenario, 2)
    assert message and scripts and all(isinstance(chunk, dict) for script in scripts for chunk in script)


def test_the_summary_counter_tells_a_same_chat_repeat_from_another_chat_s_same_texts():
    key = summary_calls.request_key("m", None, "", ["a", "b"])
    assert key == summary_calls.request_key("m", {}, "", ["a", "b"])
    assert key != summary_calls.request_key("m", None, "- before", ["a", "b"])
    assert key != summary_calls.request_key("other", None, "", ["a", "b"])
    records = [{"key": key, "seqs": [1, 2], "caller": "summary_for", "accepted": True},
               {"key": key, "seqs": [1, 2], "caller": "summary_for", "accepted": True},      # the same chat again
               {"key": key, "seqs": [9, 10], "caller": "prepare_next", "accepted": True},    # another chat, same texts
               {"key": "other", "seqs": [3], "caller": "prepare_next", "accepted": False}]
    assert summary_calls.tally(records, 2) == {
        "attempts": 4, "model_calls": 2, "accepted": 3, "repeats": {"same_chat": 1, "other_chat": 1}, "distinct": 2,
        "by_caller": {"summary_for": 2, "prepare_next": 2}}


def test_the_summary_ledger_counts_the_prepared_summaries_and_the_turns():
    ledger = summary_calls.Ledger()
    ledger.prepared = [{"fate": "adopted", "calls": ["k1"]}, {"fate": "past_cut", "calls": ["k2", "k3"]},
                       {"fate": None, "calls": ["k4"]}, {"fate": "replaced", "calls": []}]
    ledger.reused_keys = {"k3"}                  # reused by a later update: not wasted (k4: pending, not yet)
    ledger.updates, ledger.overlapping = 5, 1
    ledger.turns = [{"chat": 0, "digest": "a", "cut": 0, "covered": 0}, {"chat": 0, "digest": "b", "cut": 9, "covered": 4},
                    {"chat": 0, "digest": "c", "cut": 9, "covered": 9}, {"chat": 1, "digest": "a", "cut": 5, "covered": 5}]
    counts = ledger.counts()
    assert counts["prepared"] == {"count": 4, "adopted": 1, "past_cut": 1, "base_changed": 0, "replaced": 1,
                                  "discarded": 0, "pending": 1, "model_calls": 4, "wasted_model_calls": 1}
    assert counts["updates"] == {"count": 5, "overlapping": 1}
    assert counts["turns"] == {"with_cut": 3, "uncovered": 1, "changes_without_cut_move": 1,
                               "digests": {"0": ["a", "b", "c"], "1": ["a"]}}
