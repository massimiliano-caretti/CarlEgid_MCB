"""
engine/agents/loop/claim_rewrite.py (agent.coding_claim_rewrite, T9): a coding report whose claim the record contradicts
gets ONE rewrite with the facts before it closes.

  - "all tests pass" after a failed run_tests: the note names the sentence and what the record says;
  - unsupported claims (no run at all), no claim, a passing run: nothing (no note, the evidence is not even read
    when the answer makes no claim);
  - never plan, restricted or delegated runs, never with the verification level "off", never with the switch off,
    never twice a turn, never on an answer cut by the output limit;
  - through the real ChatRunner: the wrong report is withdrawn, the rewrite is the one saved, no correction block is
    left under it, and every request of the turn extends the previous one (prompt cache); a rewrite that still
    contradicts is saved with the correction block as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import claim_rewrite as cr

FAILED = ("Tests (pytest): THERE ARE FAILURES - 3 passed, 2 failed, 0 errors, 0 skipped\nCommand: pytest\n\n"
          "[1] tests/test_calc.py::test_div\nE assert 1 == 2\n\n[2] tests/test_calc.py::test_mod\nE boom")
PASSED = "Tests (pytest): ALL PASSED - 5 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest"


def _loop(log=(("edit_file", True), ("run_tests", False)), outputs=("ok", FAILED), coding=True, on=True, **context):
    ctx = {"plan_mode": False, "restricted": False, "delegation_depth": 0, "verification_level": "standard", **context}
    return SimpleNamespace(_config=SimpleNamespace(coding=coding, stream_to_user=True), _ctx=SimpleNamespace(**ctx),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
                               coding_claim_rewrite=on))),
                           tool_log=list(log), tool_outputs=list(outputs),
                           edit_log_indexes={i for i, (name, ok) in enumerate(log) if name == "edit_file" and ok})


def _due(loop, text, done_reason="stop"):
    return cr.due(loop, SimpleNamespace(content=text, done_reason=done_reason))


def test_a_claim_the_failed_run_contradicts_gets_the_facts():
    note = _due(_loop(), "I fixed the division. All tests pass now.")
    assert note.startswith("[System note] Your final report says what the record of this turn contradicts")
    assert '"All tests pass now."' in note and "2 tests still fail: tests/test_calc.py::test_div" in note
    assert "Ho corretto" not in note
    assert "2 tests still fail" in _due(_loop(), "Ho corretto il bug: i test passano.")       # Italian claims too


def test_unsupported_or_true_claims_and_plain_reports_are_left_alone(monkeypatch):
    assert _due(_loop(log=[("edit_file", True)], outputs=["ok"]), "All tests pass now.") == ""   # unsupported only
    assert _due(_loop(outputs=("ok", PASSED), log=(("edit_file", True), ("run_tests", True))), "All tests pass.") == ""
    import engine.agents.review.evidence_port as port

    def never(*_a, **_k):
        raise AssertionError("evidence read for an answer with no claim")
    monkeypatch.setattr(port, "collect_evidence", never)
    assert _due(_loop(), "The tests still fail: test_div divides by zero, not fixed yet.") == ""
    assert _due(_loop(), "") == ""


def test_only_the_main_coding_turn_once_and_with_the_switch():
    text = "All tests pass now."
    for loop in (_loop(coding=False), _loop(on=False), _loop(plan_mode=True), _loop(restricted=True),
                 _loop(delegation_depth=1), _loop(verification_level="off")):
        assert _due(loop, text) == ""
    noted = _loop()
    noted._claims_noted = True
    assert _due(noted, text) == ""
    assert _due(_loop(), text, done_reason="length") == ""
    assert cr.enabled(SimpleNamespace(agent=SimpleNamespace()))                          # on by default


def test_the_note_lists_each_fact_once_and_at_most_three():
    claim = SimpleNamespace(sentence="x" * 400, note={"text": "2 tests still fail: a"})
    note = cr.note([claim] * 5 + [SimpleNamespace(sentence=f"s{i}", note={"text": "t"}) for i in range(5)])
    assert note.count("2 tests still fail: a") == 1 and note.count("(the record:") == cr.MAX_FACTS
    assert "x" * (cr.SENTENCE_CHARS + 1) not in note


def test_a_runtime_failure_without_tests_contradicts_completion_even_after_a_successful_read():
    loop = _loop(log=[("run_shell", True), ("run_python", False), ("read_file", True)],
                 outputs=["Python 3.12", "Traceback\nFileNotFoundError: yolov8n-face.pt", "source code"])
    for text in ("The implementation is complete.",
                 "Ho già completato il sistema senza dipendenze aggiuntive.",
                 "I have already completed the implementation without PyTorch."):
        note = _due(loop, text)
        assert "run_python failed" in note and "yolov8n-face.pt" in note


def test_completion_with_negated_requirements_is_still_a_claim_but_a_negated_completion_is_not():
    from engine.agents.review.claims import extract_claims

    assert [c.kind for c in extract_claims("Ho già completato la versione che non richiede torch.")] == ["complete"]
    for text in ("Non ho già completato il sistema.", "I have not completed the implementation.",
                 "If the implementation is complete, run it."):
        assert extract_claims(text) == []


def test_a_new_edit_or_a_successful_run_supersedes_the_runtime_error():
    from engine.agents.review.evidence_port import collect_evidence

    loop = _loop(log=[("run_python", False), ("read_file", True)], outputs=["RuntimeError: failed", "code"])
    assert collect_evidence(loop).last_execution_failure
    loop.tool_log.append(("run_python", True))
    loop.tool_outputs.append("successful execution")
    assert not collect_evidence(loop).last_execution_failure
    loop.tool_log.append(("run_shell", False))
    loop.tool_outputs.append("RuntimeError: failed again")
    assert not collect_evidence(loop).verified_after_last_change
    loop.edit_log_indexes = {len(loop.tool_log)}
    loop.tool_log.append(("edit_file", True))
    loop.tool_outputs.append("applied")
    assert not collect_evidence(loop).last_execution_failure


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

WRONG = {"message": {"content": "Fixed average() in calc.py; all tests pass."}, "done": True}
HONEST = {"message": {"content": "I ran the tests: test_average_empty still fails, the empty list is not handled yet."},
          "done": True}


def _turn(services, tmp_path, scripts):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    fake.scripts = list(scripts)
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Run the tests of calc.py and tell me how they go",
        model=MODEL, language="en", verification="light"))))
    saved = [m["content"] for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "assistant"
             and (m["content"] or "").strip()]
    notes = [str(m.get("content")) for m in fake.calls[-1] if "the record of this turn contradicts" in str(m.get("content"))]
    return events, saved, notes, fake


def _extends(fake):
    return all(later[:len(earlier)] == earlier for earlier, later in zip(fake.calls, fake.calls[1:]))


def test_the_wrong_report_is_withdrawn_and_the_rewrite_is_saved_alone(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    events, saved, notes, fake = _turn(services, tmp_path, [call("run_tests"), WRONG, HONEST])
    assert len(notes) == 1 and "all tests pass" in notes[0] and "still fail" in notes[0]
    assert any(e.get("type") == "message_withdrawn" for e in events)
    assert WRONG["message"]["content"] not in saved and HONEST["message"]["content"] in saved
    assert not any("Automatic check of the report" in text for text in saved)      # nothing left to correct
    assert _extends(fake)


def test_a_rewrite_that_still_contradicts_keeps_the_correction_block(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    events, saved, notes, fake = _turn(services, tmp_path, [call("run_tests"), WRONG, WRONG])
    assert len(notes) == 1                                                         # one rewrite a turn
    assert saved.count(WRONG["message"]["content"]) == 1
    assert any("Automatic check of the report" in text for text in saved)          # the fallback, as before
    assert _extends(fake)
