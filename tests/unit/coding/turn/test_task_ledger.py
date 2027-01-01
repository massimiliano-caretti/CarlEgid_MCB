"""
TODO I220 P1 g: the task ledger (engine/coding/turn/task_ledger.py): render / parse round trip, the model's edits
merged by id, must-keep entries never dropped (model rewrite, caps, size cap, working-memory cut), the
update_working_memory paths.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.turn import task_ledger as tl
from engine.coding.turn.work_state import SECTION_TITLE as CODE_STATE, update_code_state


def _ledger() -> tl.TaskLedger:
    ledger = tl.TaskLedger()
    ledger.add(tl.REQUIREMENT, "add a --json flag", key="req:1")
    ledger.add(tl.INVARIANT, "keep the public API of export()", key="req:2")
    ledger.add(tl.ASSUMPTION, "the export file is UTF-8")
    ledger.add(tl.DECISION, "cache by path; discarded: cache by hash (slower)")
    ledger.add(tl.EVIDENCE, "run_tests tests/test_export.py", "passed")
    ledger.set_boundaries({"api": ["engine/api/export.py"], "callers (repository index)": ["engine/cli.py"]})
    return ledger


def test_render_parse_round_trip_keeps_ids_statuses_and_boundaries():
    ledger = _ledger()
    parsed = tl.TaskLedger.parse(ledger.render())
    assert [(e.id, e.status, e.text) for e in parsed.entries] == [(e.id, e.status, e.text) for e in ledger.entries]
    assert parsed.boundaries == ledger.boundaries and parsed.version == ledger.version


def test_a_model_rewrite_that_leaves_entries_out_keeps_them():
    ledger = _ledger()
    left_out = ledger.merge_text("### Requirements\n- [R1] (met) add a --json flag\n- also print a summary line")
    assert set(left_out) == {"I1", "A1"}
    assert ledger.get("R1").status == "met" and ledger.get("R2").text == "also print a summary line"
    assert ledger.get("I1") is not None and ledger.get("A1") is not None


def test_headings_in_the_models_words_choose_the_kind():
    ledger = tl.TaskLedger()
    ledger.merge_text("### Assumptions\n- the server is local\n### Remaining work\n- docs\n### Decisions\n- use sqlite")
    assert [e.kind for e in ledger.entries] == [tl.ASSUMPTION, tl.WORK, tl.DECISION]


def test_caps_drop_capped_kinds_only_and_render_never_cuts_must_keep():
    ledger = tl.TaskLedger()
    for n in range(tl.MAX_MUST_KEEP + 5):
        ledger.add(tl.REQUIREMENT, f"requirement {n}")
    for n in range(40):
        ledger.add(tl.EVIDENCE, f"check {n} " + "x" * 100, "passed")
    assert len(ledger.must_keep()) == tl.MAX_MUST_KEEP and ledger.refused == 5
    assert len(ledger.of(tl.EVIDENCE)) == tl.CAPS[tl.EVIDENCE]
    small = ledger.render(max_chars=500)
    assert all(f"requirement {n}" in small for n in range(tl.MAX_MUST_KEEP)) and "check" not in small
    assert "not added" in small


def test_absorb_takes_what_the_saved_ledger_has():
    saved = _ledger()
    saved.add(tl.REQUIREMENT, "a requirement only the saved state knows", key="req:9")
    current = tl.TaskLedger()
    current.add(tl.REQUIREMENT, "add a --json flag", "met", key="req:1")
    current.absorb(tl.TaskLedger.from_state(saved.to_state()))
    texts = [e.text for e in current.must_keep()]
    assert "a requirement only the saved state knows" in texts and current.by_key("req:1").status == "met"
    assert current.version > saved.version


def test_split_and_with_ledger_keep_the_code_state_last():
    memory = update_code_state("## Goal\nexport json", [], True, None)
    memory = tl.with_ledger(memory, _ledger().render())
    rest, section = tl.split_ledger(memory)
    assert section.startswith(tl.SECTION_TITLE) and CODE_STATE in rest and "## Goal" in rest
    assert memory.index(tl.SECTION_TITLE) < memory.index(CODE_STATE)


def test_working_memory_cuts_the_model_text_never_the_ledger(services):
    conversation = services.conversations.create_conversation()["id"]
    ledger = _ledger().render()
    saved = services.working_memory.set(conversation, "## Notes\n" + "words " * 3000 + "\n\n" + ledger)
    assert ledger in saved
    plain = services.working_memory.set(conversation, "## Notes\n" + "words " * 3000)
    assert len(plain) == 6000                              # without a ledger: exactly as before


def test_update_working_memory_merges_the_ledger_and_keeps_it_on_a_rewrite(services):
    from engine.tools.personal.memory import UpdateWorkingMemoryTool

    conversation = services.conversations.create_conversation()["id"]
    services.working_memory.set(conversation, "## Goal\nexport\n\n" + _ledger().render())
    context = SimpleNamespace(services=services, conversation_id=conversation)
    tool = UpdateWorkingMemoryTool()
    asyncio.run(tool.run({"section": "Task ledger", "content": "- [A1] (verified) the export file is UTF-8"}, context))
    stored = tl.TaskLedger.parse(tl.split_ledger(services.working_memory.get(conversation))[1])
    assert stored.get("A1").status == "verified" and stored.get("R1") and stored.get("I1")
    asyncio.run(tool.run({"content": "## Goal\nexport, now also csv"}, context))   # whole rewrite without the ledger
    memory = services.working_memory.get(conversation)
    assert "now also csv" in memory and tl.TaskLedger.parse(tl.split_ledger(memory)[1]).get("I1") is not None
    asyncio.run(tool.run({"section": "Goal", "content": "csv only"}, context))     # another section: as before
    memory = services.working_memory.get(conversation)
    assert "csv only" in memory and "keep the public API" in memory


def test_without_a_ledger_the_tool_is_unchanged(services):
    from engine.tools.personal.memory import UpdateWorkingMemoryTool

    conversation = services.conversations.create_conversation()["id"]
    context = SimpleNamespace(services=services, conversation_id=conversation)
    asyncio.run(UpdateWorkingMemoryTool().run({"content": "## Goal\nx"}, context))
    assert services.working_memory.get(conversation) == "## Goal\nx"
    assert tl.keep_ledger("## Goal\ny", "", "## Goal\nx") is None
