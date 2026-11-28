"""Review r10b (engine/memory): an unreadable to-do list is kept aside; a dropped merged rule gets its embedding back."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from engine.memory.correction_learner import CorrectionLearner, CorrectionSignal, _Job
from engine.memory.user_actions import OPEN, UserActionStore


def test_unreadable_todo_list_is_kept_before_it_is_rewritten(tmp_path):
    path = tmp_path / "user_actions.json"
    path.write_text('{"items": {"a": {"id": "a", "title": "sudo apt install x"', encoding="utf-8")     # broken by hand
    store = UserActionStore(path)
    store.create(None, "Sign the form", status=OPEN)
    kept = tmp_path / "user_actions.json.unreadable"
    assert kept.read_text(encoding="utf-8").startswith('{"items": {"a"')
    assert [item["title"] for item in store.list(None)] == ["Sign the form"]
    # A later problem never overwrites the first copy
    path.write_text("[]", encoding="utf-8")
    store.list(None)
    assert kept.read_text(encoding="utf-8").startswith('{"items": {"a"')


def test_items_of_the_wrong_shape_are_skipped(tmp_path):
    path = tmp_path / "user_actions.json"
    path.write_text(json.dumps({"meta": [], "items": {"x": "text", "y": {"id": "y", "title": "Call the bank",
                                                                          "status": OPEN, "user_id": None}}}))
    store = UserActionStore(path)
    assert [item["title"] for item in store.list(None)] == ["Call the bank"]
    store.set_meta("seed_version", 1)
    assert store.meta("seed_version") == 1


def test_dropping_a_merged_provisional_rule_reembeds_the_restored_memory():
    calls = []

    class LongTerm:
        async def update_and_reembed(self, memory_id, **fields):
            calls.append((memory_id, fields))
            return {"id": memory_id, **fields}

        def update(self, *args, **kwargs):
            raise AssertionError("the old text must be embedded again, not only written back")

    learner = CorrectionLearner(SimpleNamespace(long_term_memory=LongTerm()))
    job = _Job("c1", None, CorrectionSignal("explicit", "x", "From now on use tabs.", strong=True), "", "", "",
               Path("."), "", provisional_id="m1",
               provisional_previous={"description": "Uses tabs", "content": "The user uses tabs.", "type": "user"})
    asyncio.run(learner._drop_provisional(job, {"id": "m1"}))
    assert calls == [("m1", {"content": "The user uses tabs.", "description": "Uses tabs", "type": "user",
                             "actor": "correction", "action": "reverted"})]          # its history says so (P32)
