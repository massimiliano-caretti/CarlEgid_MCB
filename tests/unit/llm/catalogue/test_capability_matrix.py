"""
The measured capability matrix (EV-8, EV26-19: engine/llm/catalogue/model_tasks.py, store version 3):

  - rows keyed by model identity (the weights' digest), runtime and context bucket, with sample size and last update;
    two digests of one model name stay two rows, and an empty cell reads "untested";
  - untested / unsupported / failed / verified / unverified kept apart; a count never recorded is null, never zero;
  - the rows of versions 1 and 2 become the "unknown" identity automatically and idempotently, under their old key,
    so a previous version still reads them;
  - the router's cost check still reads the sum of a model's rows (the same numbers as before);
  - a turn is counted in its own row (digest and runtime from the speed identity, its context window) and amended
    there; a turn counted before EV-8 is amended in the unknown row.
No model, no GPU.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.llm.catalogue import model_tasks as mt
from engine.llm.catalogue.route_cost import success_rate
from engine.llm.speeds import identity as speed_identity
from tests.unit.llm.catalogue.test_outcome_unverified import FakeTaskStore

Q8 = {"digest": "96f38c742e0a", "runtime": "ollama", "context": "8k"}
Q8_NEW = {**Q8, "digest": "1a2b3c4d5e6f"}


def test_two_digests_of_one_model_name_stay_two_rows_and_an_empty_cell_reads_untested(tmp_path):
    store = mt.TaskStatsStore(tmp_path / "model_tasks.json")
    store.record("qwen3.5:9b", "gpu8", mt.CODING, True, identity=Q8, tool_calls=True)
    store.record("qwen3.5:9b", "gpu8", mt.CODING, False, identity=Q8_NEW, tool_calls=True)
    store.record("qwen3.5:9b", "gpu8", mt.CODING, True, identity={**Q8, "context": "32k"}, tool_calls=True)
    rows = mt.TaskStatsStore(tmp_path / "model_tasks.json").matrix("qwen3.5:9b", "gpu8", min_samples=1)
    assert sorted((r["digest"], r["context"]) for r in rows) == [("1a2b3c4d5e6f", "8k"), ("96f38c742e0a", "32k"),
                                                                 ("96f38c742e0a", "8k")]
    by_digest = {(r["digest"], r["context"]): r["cells"] for r in rows}
    assert by_digest[("96f38c742e0a", "8k")][mt.CODING]["state"] == mt.VERIFIED
    assert by_digest[("1a2b3c4d5e6f", "8k")][mt.CODING]["state"] == mt.FAILED          # never mixed with the other
    empty = by_digest[("96f38c742e0a", "8k")][mt.CHAT]
    assert empty["state"] == mt.UNTESTED and empty["n"] == 0 and empty["updated_at"] is None
    cell = by_digest[("96f38c742e0a", "8k")][mt.CODING]
    assert cell["n"] == 1 and cell["unverified"] == 0 and cell["updated_at"] > 0 and cell["success_rate"] == 1.0
    assert rows[0]["updated_at"] >= rows[-1]["updated_at"]                              # newest first


def test_the_states_are_kept_apart_and_missing_telemetry_is_never_zero(tmp_path):
    store = mt.TaskStatsStore(tmp_path / "model_tasks.json")
    plain = {**Q8, "digest": "aaaaaaaaaaaa"}
    store.record("small", "gpu8", mt.CHAT, None, identity=plain, tool_calls=False)
    (row,) = store.matrix("small", "gpu8")
    cells = row["cells"]
    assert row["tool_calls"] is False
    assert cells[mt.CHAT]["state"] == mt.NOT_VERIFIED and cells[mt.CHAT]["n"] == 1 and cells[mt.CHAT]["turns"] == 0
    assert cells[mt.CHAT]["success_rate"] is None                                       # no known outcome: no rate
    assert {cells[k]["state"] for k in mt.TOOL_KINDS} == {mt.UNSUPPORTED}               # no tool calls declared
    assert cells[mt.DOCUMENTS]["state"] == mt.UNTESTED                                  # excerpts need no tools
    store.record("small", "gpu8", mt.TOOLS, False, identity=plain)                      # it did call one after all
    assert store.matrix("small", "gpu8")[0]["cells"][mt.TOOLS]["state"] == mt.FAILED
    store.amend("small", "gpu8", mt.CHAT, unverified=True, identity=plain)
    assert store.matrix("small", "gpu8")[0]["cells"][mt.CHAT]["state"] == mt.FAILED     # rejected only
    # a version 2 row never recorded "unverified" for a kind: null, not 0
    legacy = mt.cell({"ok": 3, "failed": 1}, mt.CODING, None, min_samples=2)
    assert legacy["unverified"] is None and legacy["rejected"] is None and legacy["updated_at"] is None
    assert legacy["state"] == mt.VERIFIED and legacy["n"] == 4 and legacy["success_rate"] == 0.75


def test_old_rows_migrate_to_the_unknown_identity_idempotently_and_stay_readable_by_the_previous_version(tmp_path):
    path = tmp_path / "model_tasks.json"
    old = {"version": 2, "entries": {"m|gpu8": {"model": "m", "machine": "gpu8", "updated_at": 5.0, "kinds": {
        "coding": {"ok": 3, "failed": 1, "unverified": 2}}}}}
    path.write_text(json.dumps(old))
    store = mt.TaskStatsStore(path)
    (row,) = store.matrix("m", "gpu8", min_samples=2)
    assert (row["digest"], row["runtime"], row["context"]) == (mt.UNKNOWN,) * 3
    assert row["cells"][mt.CODING]["n"] == 6 and row["cells"][mt.CODING]["rejected"] is None
    store.record("m", "gpu8", mt.CODING, True, identity=Q8)                 # a new row beside it, the old one kept
    store.record("m", "gpu8", mt.CHAT, True)                                # an unknown identity: the old row
    saved = json.loads(path.read_text())
    assert saved["version"] == mt.STORE_VERSION and set(saved["entries"]) == {"m|gpu8", "m|gpu8|96f38c742e0a|ollama|8k"}
    # what the previous version reads: the old key, its counts, the shape it knows ({kinds: {ok, failed...}})
    previous = saved["entries"]["m|gpu8"]
    assert previous["kinds"]["coding"] == {"ok": 3, "failed": 1, "unverified": 2}
    assert previous["kinds"]["chat"]["ok"] == 1 and isinstance(previous["kinds"], dict)
    reread = mt.TaskStatsStore(path)                                         # the migration runs again: nothing moves
    assert reread.matrix("m", "gpu8", 2) == mt.TaskStatsStore(path).matrix("m", "gpu8", 2)
    assert len(reread.matrix("m", "gpu8", 2)) == 2
    # the router's view: every row summed, as one row was before EV-8
    table = reread.table("m", "gpu8", min_samples=2)
    assert table["kinds"][mt.CODING] == {"turns": 5, "ok": 4, "failed": 1, "measured": True, "success_rate": 0.8,
                                         "unverified": 2}
    assert success_rate(table) == pytest.approx(0.8)                       # chat: 1 turn, below min_samples


@pytest.mark.parametrize("num_ctx, bucket", [(None, mt.UNKNOWN), (0, mt.UNKNOWN), ("x", mt.UNKNOWN), (2048, "4k"),
                                             (4096, "4k"), (4097, "8k"), (8192, "8k"), (32768, "32k"),
                                             (131072, "128k"), (262144, "256k+")])
def test_context_buckets(num_ctx, bucket):
    assert mt.context_bucket(num_ctx) == bucket


class FakeOllama:
    served_by = {}
    backends = ()
    dispatch = None

    async def loaded_models(self):
        return [{"name": "m", "digest": "96f38c742e0a99999"}]

    async def list_models(self):
        return []


def turn_loop(num_ctx=8192, capabilities=("tools",)):
    model = SimpleNamespace(name="m", capabilities=list(capabilities))
    return SimpleNamespace(_config=SimpleNamespace(model=model, coding=False, options={}), tool_log=[],
                           stop_reason="finished", last_test_ok=None, invalid_tool_calls=0, unrecovered_tool_calls=0,
                           _last_request=([], {"num_ctx": num_ctx}))


def test_a_turn_is_counted_in_its_own_row_and_amended_there(isolated_settings, tmp_path, monkeypatch):
    mt.forget_stores()
    speed_identity.forget()
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)), ollama=FakeOllama())

    async def machine(_services):
        return "gpu8"

    monkeypatch.setattr("engine.llm.speeds.machine.current_machine", machine)
    tasks = FakeTaskStore()
    counted = asyncio.run(mt.record_turn(services, tasks, "r1", turn_loop(), "finished"))
    assert (counted["digest"], counted["runtime"], counted["context"]) == ("96f38c742e0a", "ollama", "8k")
    store = mt.store_for(services)
    (row,) = store.matrix("m", "gpu8", 1)
    assert row["digest"] == "96f38c742e0a" and row["tool_calls"] is True and row["cells"][mt.CHAT]["ok"] == 1
    assert mt.amend_run(services, tasks, "r1", "regenerated") is True
    assert store.matrix("m", "gpu8", 1)[0]["cells"][mt.CHAT]["failed"] == 1             # the same row, not another
    # a turn counted before EV-8 (no identity in its record) is amended in the unknown row
    tasks.write("old", parts={mt.PART: {"model": "m", "machine": "gpu8", "kind": mt.CHAT, "success": True,
                                        "outcome": mt.SUCCESS, "amended": ""}})
    store.record("m", "gpu8", mt.CHAT, True)
    assert mt.amend_run(services, tasks, "old", "reverted") is True
    unknown = [r for r in store.matrix("m", "gpu8", 1) if r["digest"] == mt.UNKNOWN][0]
    assert unknown["cells"][mt.CHAT]["failed"] == 1 and unknown["cells"][mt.CHAT]["ok"] == 0
    # nothing to ask (no model client): the identity unknown, never a guess
    bare = SimpleNamespace(settings=services.settings)
    assert asyncio.run(mt.turn_identity(bare, turn_loop(num_ctx=None))) == {
        "digest": mt.UNKNOWN, "runtime": mt.UNKNOWN, "context": mt.UNKNOWN}
    mt.forget_stores()


def test_the_speed_identity_is_unchanged():
    speed_identity.forget()
    services = SimpleNamespace(ollama=FakeOllama())
    assert asyncio.run(speed_identity.identity(services, "m")) == "m@96f38c742e0a"
    assert asyncio.run(speed_identity.parts(services, "m")) == ("96f38c742e0a", "")
    assert asyncio.run(speed_identity.parts(SimpleNamespace(), "m")) is None
    speed_identity.forget()
