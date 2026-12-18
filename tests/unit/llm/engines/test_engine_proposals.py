"""
The engine calibration's file and conclusions (engine/llm/engines/calibration_store.py, proposals.py), pure: the file
migrated in place and idempotent, a newer version's file ignored and never rewritten; an engine is "clearly faster"
only by the margins (decode, first token, prompt, the switch won back); the table of "auto" answers only with an
ACCEPTED engine still measured faster, only for the models it covers, and only when this turn's switch pays.
"""

from __future__ import annotations

import json

import pytest

from engine.llm.engines import routing
from engine.llm.engines.calibration_store import (ACCEPTED, DISMISSED, OPEN, CalibrationStore, Result, VERSION,
                                                  migrate)
from engine.llm.engines.proposals import AutoTable, best_proposal, faster, proposal_id, switch_cost


def result(engine, decode=50.0, ttft=0.30, prompt=900.0, load=4.0, build="b1"):
    return Result(engine=engine, target=f"m@{engine}", ok=True, machine="pc", build=build, measured_at=1.0,
                  ttft_s=ttft, decode_tps=decode, prompt_tps=prompt, load_s=load)


# ------------------------------------------------------------------ the file
def test_migrate_is_idempotent_and_keeps_unknown_keys():
    raw = {"groups": {"k": {"members": {"ollama": "m", "bad": 3}, "results": {"ollama": {"engine": "ollama"},
                                                                              "x": "junk"}}, "junk": 1},
           "proposals": {"p": {"status": OPEN}, "q": {"status": "maybe"}}, "note": "kept"}
    data, changed, writable = migrate(raw)
    assert changed and writable and data["version"] == VERSION and data["note"] == "kept"
    assert data["groups"]["k"]["members"] == {"ollama": "m"} and data["groups"]["k"]["results"] == {}
    assert data["groups"]["k"]["attempts"]["ollama"]["reason"] == "runtime_error"     # not a measure: an attempt
    assert list(data["proposals"]) == ["p"] and "junk" not in data["groups"]
    again, changed_again, _ = migrate(data)
    assert again == data and not changed_again
    assert migrate(None) == ({"version": VERSION, "groups": {}, "proposals": {}}, False, True)
    assert migrate([1, 2])[1] is True


def test_a_newer_file_is_ignored_and_never_rewritten(tmp_path):
    path = tmp_path / "engine_calibration.json"
    text = json.dumps({"version": VERSION + 1, "groups": {"k": {"results": {}}}, "whatever": [1]})
    path.write_text(text)
    store = CalibrationStore(tmp_path)
    assert store.groups() == {} and not store.writable
    assert store.put_result("k", result("ollama")) is False
    assert path.read_text() == text


def test_an_unreadable_file_is_no_calibration_and_is_rewritten_when_measured(tmp_path):
    (tmp_path / "engine_calibration.json").write_text("{not json")
    store = CalibrationStore(tmp_path)
    assert store.groups() == {} and store.writable
    assert store.put_result("k", result("ollama"))
    assert store.result("k", "ollama").decode_tps == 50.0
    assert json.loads((tmp_path / "engine_calibration.json").read_text())["version"] == VERSION


def test_result_from_garbage():
    assert Result.from_dict("x") is None and Result.from_dict({"engine": ""}) is None
    assert Result.from_dict({"engine": "ollama", "decode_tps": "fast"}) is None
    failed = Result.from_dict({"engine": "ollama", "target": "m", "ok": True, "decode_tps": 0})
    assert failed is not None and not failed.ok                      # no speed: never "measured"


def test_a_decision_only_on_an_open_proposal(tmp_path):
    store = CalibrationStore(tmp_path)
    store.put_proposal({"id": "p1", "status": OPEN})
    assert store.decide("p1", ACCEPTED, "_local")["status"] == ACCEPTED
    assert store.decide("p1", DISMISSED, "_local") is None and store.decide("nope", DISMISSED, "_local") is None


# ------------------------------------------------------------------ clearly faster
def test_clearly_faster_needs_every_margin():
    today = result("ollama")
    assert faster(today, result("colibri", decode=60.0)) is not None             # +20%
    assert faster(today, result("colibri", decode=55.0)) is None                 # +10%: noise
    assert faster(today, result("colibri", decode=60.0, ttft=0.40)) is None      # a later first token
    assert faster(today, result("colibri", decode=60.0, ttft=0.33)) is not None  # within 5% + 50 ms
    assert faster(today, result("colibri", decode=60.0, prompt=700.0)) is None   # reads the prompt slower
    assert faster(today, result("colibri", decode=60.0, load=60.0)) is None      # its start never won back
    assert faster(today, None) is None and faster(None, today) is None
    broken = result("colibri", decode=80.0)
    broken.ok = False
    assert faster(today, broken) is None


def test_the_gain_counts_the_switch():
    found = faster(result("ollama", load=4.0), result("colibri", decode=75.0, load=8.0))
    assert found.decode_pct == pytest.approx(50.0) and found.extra_load_s == pytest.approx(4.0)
    assert 0 < found.break_even_turns <= 5 and found.turn_gain_s > 0


def test_best_proposal_picks_the_largest_gain():
    group = {"model": "m", "today": "ollama", "members": {"ollama": "m", "llamacpp": "m", "colibri": "m@colibri"}}
    results = {"ollama": result("ollama"), "llamacpp": result("llamacpp", decode=60.0),
               "colibri": result("colibri", decode=80.0)}
    proposal = best_proposal("k", group, results)
    assert proposal["engine"] == "colibri" and proposal["target"] == "m@colibri" and proposal["status"] == OPEN
    assert proposal["id"] == proposal_id("k", "m", "colibri", "ollama", ("b1", "b1"))
    assert set(proposal["measured"]) == {"colibri", "ollama"}
    assert best_proposal("k", group, {"ollama": result("ollama")}) is None
    other_build = {**results, "colibri": result("colibri", decode=80.0, build="b2")}
    assert best_proposal("k", group, other_build)["id"] != proposal["id"]


# ------------------------------------------------------------------ the table of "auto"
GROUPS = {"k": {"model": "m", "today": "ollama", "members": {"ollama": "m", "colibri": "m@colibri"}}}


def context(**extra):
    values = {"model": "m", "kind": "ollama", "today": "ollama", "options": ("ollama", "colibri")}
    return routing.ChoiceContext(**{**values, **extra})


def test_the_table_answers_only_for_an_accepted_engine():
    results = {"k": {"ollama": result("ollama"), "colibri": result("colibri", decode=80.0)}}
    proposal = {"id": "p", "group": "k", "engine": "colibri", "status": OPEN}
    table = AutoTable(GROUPS, results, {"p": proposal})
    assert not table and not table.covers("m")
    table = AutoTable(GROUPS, results, {"p": {**proposal, "status": ACCEPTED}})
    assert table and table.covers("m") and table.covers("m@colibri") and not table.covers("other")
    assert table(context(loaded_engine="colibri")) == "colibri"
    assert table(context(model="other")) is None
    assert table(context(loaded_engine="colibri", options=("ollama",))) is None    # cannot serve it now


def test_the_table_never_regresses_and_counts_the_switch():
    accepted = {"p": {"id": "p", "group": "k", "engine": "colibri", "status": ACCEPTED}}
    slower = {"k": {"ollama": result("ollama"), "colibri": result("colibri", decode=52.0)}}
    assert AutoTable(GROUPS, slower, accepted)(context(loaded_engine="colibri")) is None
    costly = {"k": {"ollama": result("ollama", load=3.0), "colibri": result("colibri", decode=60.0, load=6.0)}}
    table = AutoTable(GROUPS, costly, accepted)
    assert table(context(loaded_engine="colibri")) == "colibri"                    # already on the GPU: free
    assert table(context(loaded_engine="ollama")) is None                         # a 6 s start for ~1.3 s a turn
    assert table(context(loaded_engine="ollama", switch_cost_s={"colibri": 0.5})) == "colibri"


def test_switch_cost_without_a_loaded_engine_is_the_difference_of_the_starts():
    today, other = result("ollama", load=3.0), result("colibri", load=5.0)
    assert switch_cost(context(), "colibri", today, other) == pytest.approx(2.0)
    assert switch_cost(context(loaded_engine="llamacpp"), "colibri", today, other) == pytest.approx(5.0)
    assert switch_cost(context(), "colibri", other, today) == 0.0


def test_routing_reads_nothing_for_a_model_the_table_does_not_cover():
    results = {"k": {"ollama": result("ollama"), "colibri": result("colibri", decode=80.0)}}
    table = AutoTable(GROUPS, results, {"p": {"id": "p", "group": "k", "engine": "colibri", "status": ACCEPTED}})
    try:
        routing.set_calibration(table)
        assert routing.calibrated() and routing.covers("m") and not routing.covers("other")
        routing.set_calibration(lambda ctx: None)                    # a table without covers(): asked for every model
        assert routing.covers("other")

        class Broken:
            def __call__(self, ctx):
                return None

            def covers(self, model):
                raise RuntimeError("broken")

        routing.set_calibration(Broken())
        assert not routing.covers("m")
    finally:
        routing.set_calibration(None)
    assert not routing.covers("m")
