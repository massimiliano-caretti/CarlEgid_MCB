"""
The L2.2 latency targets as a regression gate (TODO_LIST L2.2), on the offline harness of
bench/latency/engine_overhead.py: whole turns through the real ChatRunner with a scripted model that answers at once,
the bench's standard mix once (20 light questions, 20 tool turns, 10 turns in a 900-message chat, 24 turns of a chat
that changes subject every turn), the switches as shipped.

  preparation  the p90 of every scenario's preparation (start of the turn to the first model request) <= 10 % of a
               light idle turn (the bench's 2 s reference of the model's own time): about 1 % on 2026-12-19, the
               margin absorbs a busy machine;
  tool list    started again in <= 5 % of consecutive turns (a count: deterministic, the stand-in embeddings are word
               hashes), and byte-stable where nothing relevant changed: a chat that keeps its subject sends the same
               bytes at every turn, and no turn sends the same set in another order or with another text;
  stalls       no event-loop stall >= 250 ms in a measured turn, the heap frozen as the shipped engine freezes it at the
               end of its start-up (performance.gc_freeze); about 30 ms at most on 2026-12-19.

The fourth target, a light question's p90 under load <= 3x its idle time, needs a real model on the GPU
(bench/latency/whole_request_bench.py through scripts/trials/trial_latency.py): never run by the tests.
"""

from __future__ import annotations

import asyncio
import gc

import yaml

from bench.latency import engine_overhead as harness


def test_the_offline_latency_targets_hold(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
    versioned = yaml.safe_load((harness.ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    for section, key in harness.SHIPPED:                # the switches as shipped, not as the suite sets them
        setattr(getattr(services.settings, section), key, versioned[section][key])
    gc.collect()
    gc.freeze()                       # what engine/app/warm_up.py does at the end of the start-up (gc_freeze, on)
    try:
        results = asyncio.run(harness.measure(services, harness.arguments(["--repeats", "1", "--no-startup"]),
                                              workspace))
    finally:
        gc.unfreeze()
    targets, scenarios = results["targets"], results["scenarios"]
    counted = {name: s["restarts"] for name, s in scenarios.items()}

    preparation = {name: s["prep_ms"]["p90"] for name, s in scenarios.items()}
    assert targets["prep_share"]["met"], f"preparation p90 ms per scenario: {preparation}"
    assert targets["tool_list_restarts"]["met"], f"tool list started again: {counted} {results['tool_changes']}"
    stalls = [(stall["lag_ms"], harness.where(stall)) for stall in results["stalls"]]
    assert targets["stall_ms"]["met"], f"event-loop stalls in measured turns: {stalls}"

    # the prefix byte-stable where nothing relevant changed: a chat that keeps its subject sends the same tool bytes
    # at every turn (and, before any summary, the same system prompt); nowhere the same set in another order or text
    for name in ("light", "tools", "long"):
        assert counted[name]["tools"] == 0 and counted[name]["restarted"] == 0, (name, counted[name])
    assert counted["light"]["system"] == 0 and counted["tools"]["system"] == 0, counted
    kinds = {change["kind"] for change in results["tool_changes"]}
    assert not kinds & {"order", "definitions"}, results["tool_changes"]
