"""
Reliability fixes (audit against "Engineering Reliable Coding Agents"), memory and evidence:

  1. frozen memory in evaluation / temporary chats        engine/agents/chat/runner.py, agent_loop._track_lessons
  2. "tests pass" needs tests that ran (and the whole suite for "all tests pass")
                                                          coding/verification/evidence.py, review/claims.py

The other fixes: test_reliability_bench.py (3, 4, 10: benchmark rows and gate), test_reliability_side_effects.py
(5-7: side effects, injection taint, command snapshots), test_reliability_traces.py (8-10: traces, verifier
crashes, claims). Multi-turn tests go through the real ChatRunner with a scripted model
(tests/support/reliability_chat.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.runs import turn_journal as tj
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.review.claims import CONTRADICTED, SUPPORTED, UNSUPPORTED, check_claims
from engine.agents.review.evidence_port import TestRun, TurnEvidence, collect_evidence
from engine.coding.turn.lessons import error_signature
from engine.coding.verification.evidence import EvidenceLog, RunRecord

from tests.support.reliability_chat import (EMPTY_OUTPUT, FAIL_OUTPUT, MODEL, PASS_OUTPUT, SCRIPT, TARGETED_OUTPUT,
                                            assert_clean, call_chunk, drain, final_chunk, offline, run, SequenceTool,
                                            user_texts)

# --------------------------------------------------------------------------- #
# 1. Frozen memory: temporary chats learn nothing; freeze_memory uses nothing learned
# --------------------------------------------------------------------------- #

LEARNED_BLOCK = ("<!-- CarlEgid: rules learned from feedback (updated automatically) -->\n## Rules learned from your "
                 "feedback\n- LEARNED-RULE-ALWAYS-TABS\n<!-- /CarlEgid -->")


def learning_scenario(services):
    """A turn that solves an error (-> lesson) with a script (-> skill); learning hooks replaced by spies."""
    services.settings.agent.coding_no_personal_context = False   # every memory reaches the prompt in these turns
    run_tests = SequenceTool("run_tests", [(FAIL_OUTPUT, False), (PASS_OUTPUT, True)] * 2)      # one error per turn
    run_python = SequenceTool("run_python", [("ok", True)])
    tools = [run_tests, services.tools.get("write_file"), run_python]

    def turn_script():
        return [[call_chunk("run_tests", {})],
                [call_chunk("write_file", {"path": "calc.py", "content": "def div(a, b):\n    return a / b if b else 0\n"})],
                [call_chunk("run_tests", {})],
                [call_chunk("run_python", {"code": SCRIPT, "filename": "check_div.py"})],
                [final_chunk("Done: fixed.")]]
    scripted = offline(services, [], tools)
    services.settings.memory.auto_extract = True
    searched = []

    async def skills_search(text, user_id):
        searched.append(text)
        return []
    services.skills = SimpleNamespace(search=skills_search)
    services.user_instructions.read = lambda: "Be brief.\n\n" + LEARNED_BLOCK

    async def memories(*args, **kwargs):
        return [{"name": "tabs-rule", "type": "feedback", "updated_at": "2026-10-01T10:00:00", "content": "FEEDBACK-MEMORY-TABS"},
                {"name": "cats", "type": "user", "updated_at": "2026-10-01T10:00:00", "content": "USER-MEMORY-CATS"}]
    services.long_term_memory.search = memories
    runner = ChatRunner(services)
    spies = {"lessons": 0, "skill": 0, "corrections": 0, "extract": 0}

    def spy(name, result=None):
        async def recorded(*args, **kwargs):
            spies[name] += 1
            return result
        return recorded
    runner._learn_lessons = spy("lessons")
    runner._learn_skill = spy("skill")
    runner._learn_from_corrections = spy("corrections", False)
    services.memory_extractor.consolidate = spy("extract")
    return runner, scripted, turn_script, spies, searched


def two_turns(runner, scripted, turn_script, **options):
    async def scenario():
        scripted.scripts = turn_script()
        first = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=None, message="Fix calc.py so the tests pass", model=MODEL, effort="deep",
            verification="off", language="en", full_access=True, **options)))
        conversation_id = first[0]["conversation"]["id"]
        calls_before = len(scripted.calls)
        scripted.scripts = turn_script()
        second = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message="Fix calc.py again so the tests pass", model=MODEL, effort="deep",
            verification="off", language="en", full_access=True, **options)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, first, second, calls_before
    return run(scenario())


def test_multi_turn_temporary_chat_learns_nothing(services):
    runner, scripted, turn_script, spies, _ = learning_scenario(services)
    conversation_id, first, second, _ = two_turns(runner, scripted, turn_script, temporary=True)
    assert_clean(first, second)
    assert services.conversations.get_conversation(conversation_id)["temporary"]
    assert spies == {"lessons": 0, "skill": 0, "corrections": 0, "extract": 0}
    # Both turns really ran the script that teaches something (a normal chat would learn from it)
    assert sum(1 for m in services.conversations.list_messages(conversation_id) if m.get("tool_name") == "run_tests") == 4


def test_multi_turn_normal_chat_still_learns(services):
    runner, scripted, turn_script, spies, searched = learning_scenario(services)
    _, first, second, _ = two_turns(runner, scripted, turn_script)
    assert_clean(first, second)
    assert spies["lessons"] == 2 and spies["skill"] == 2 and spies["corrections"] == 2 and spies["extract"] == 2
    assert searched                                                   # skills are looked up for the prompt
    prompt = "\n".join(user_texts(scripted.calls))
    assert "LEARNED-RULE-ALWAYS-TABS" in prompt and "FEEDBACK-MEMORY-TABS" in prompt


def test_multi_turn_freeze_memory_uses_and_learns_nothing(services):
    runner, scripted, turn_script, spies, searched = learning_scenario(services)
    signature = error_signature(FAIL_OUTPUT)
    services.lessons.save(signature, "LESSON-CHECK-THE-DIVISOR", None)

    # Control: without the flag the known lesson is appended to the failing test result
    _, first, _, _ = two_turns(runner, scripted, turn_script)
    assert any("LESSON-CHECK-THE-DIVISOR" in text for text in user_texts(scripted.calls))

    runner2, scripted2, turn_script2, spies2, searched2 = learning_scenario(services)
    conversation_id, first, second, calls_before = two_turns(runner2, scripted2, turn_script2, freeze_memory=True)
    assert_clean(first, second)
    texts = user_texts(scripted2.calls)
    assert not any("LESSON-CHECK-THE-DIVISOR" in text for text in texts)          # lessons.find not injected
    assert not any("LEARNED-RULE-ALWAYS-TABS" in text for text in texts)           # learned feedback block stripped
    assert not any("FEEDBACK-MEMORY-TABS" in text for text in texts)               # learned feedback memories left out
    assert any("Be brief." in text for text in texts) and any("USER-MEMORY-CATS" in text for text in texts)
    assert searched2 == []                                                        # no skills section
    assert spies2 == {"lessons": 0, "skill": 0, "corrections": 0, "extract": 0}
    assert len(scripted2.calls) > calls_before                                    # the second turn ran normally


def test_freeze_memory_reaches_the_request_and_the_journal():
    from engine.api.routes.chat.chat import ChatBody

    request = ChatTurnRequest(**ChatBody(message="hi", freeze_memory=True).model_dump())
    assert request.freeze_memory is True
    assert tj.turn_options(request)["freeze_memory"] is True and "freeze_memory" in tj.RESUMED_OPTIONS
    assert ChatTurnRequest(conversation_id=None).freeze_memory is False


def test_strip_learned_block_and_frozen_index():
    from engine.agents.chat.runner import frozen_index
    from engine.memory.feedback_learner import strip_learned_block

    assert strip_learned_block("Be brief.\n\n" + LEARNED_BLOCK) == "Be brief."
    index = "- [user] cats - likes cats\n- [feedback] tabs - use tabs"
    assert frozen_index(index, True) == "- [user] cats - likes cats" and frozen_index(index, False) == index


# --------------------------------------------------------------------------- #
# 2. "Tests pass" must mean something
# --------------------------------------------------------------------------- #

def test_run_without_tests_is_not_evidence():
    empty = RunRecord(kind="test", source="final", command="pytest", framework="pytest", exit_code=5, edit_generation=1)
    assert empty.ok and empty.no_tests                       # not a failure, but proves nothing
    zero = RunRecord(kind="test", source="run_tests", command="pytest", framework="pytest", exit_code=0,
                     counts={"passed": 0, "failed": 0, "errors": 0, "skipped": 0}, edit_generation=1)
    skipped_only = RunRecord(kind="test", source="final", command="pytest", framework="pytest", skipped=["t::a"],
                             exit_code=0, edit_generation=1)
    shell = RunRecord(kind="test", source="shell", command="make test", exit_code=0, edit_generation=1)
    assert zero.no_tests and skipped_only.no_tests and not shell.no_tests
    log = EvidenceLog()
    log.generation = 1
    log.record(empty)
    summary = log.summary()
    assert summary["tests_status"] == "not_run" and not summary["tests_ran_after_last_edit"]
    assert "executed no tests" in summary["not_run_reason"] and summary["not_run_reason"].key
    assert "executed no tests" in log.summary_text()
    log.record(RunRecord(kind="test", source="final", command="pytest", framework="pytest", passed=["t::a"],
                         exit_code=0, edit_generation=1, full_suite=True))
    assert log.summary()["tests_status"] == "passed" and not log.summary()["not_run_reason"]


def test_claims_after_a_zero_test_run_are_not_verified():
    loop = SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)], tool_outputs=["ok", EMPTY_OUTPUT])
    evidence = collect_evidence(loop)
    assert evidence.test_runs == [] and evidence.empty_runs == 1
    assert any("executed no tests" in item["text"] for item in evidence.skipped)
    claim = check_claims("Fixed: all tests pass.", evidence).claims[0]
    assert claim.status == UNSUPPORTED and "executed no tests" in claim.note["text"]


def test_all_tests_pass_needs_the_full_suite():
    targeted = collect_evidence(SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)],
                                                tool_outputs=["ok", TARGETED_OUTPUT]))
    assert targeted.last_run.full_suite is False and targeted.last_run.after_last_edit
    report = check_claims("All tests pass. The tests pass for the new function.", targeted)
    universal, plain = report.claims
    assert universal.status == UNSUPPORTED and universal.note["params"] == {"count": 1}
    assert universal.note["text"].startswith("Supported only for 1 targeted tests")
    assert plain.status == SUPPORTED                                      # "the tests pass" = the ones that ran
    italian = check_claims("Tutti i test passano.", targeted).claims[0]
    assert italian.status == UNSUPPORTED
    full = collect_evidence(SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)],
                                            tool_outputs=["ok", PASS_OUTPUT]))
    assert full.last_run.full_suite and check_claims("All tests pass.", full).claims[0].status == SUPPORTED
    # Session evidence: the whole suite failed after the last change (only pre-existing failures, no regression)
    session = TurnEvidence(edits=1, test_runs=[TestRun(ok=True, passed=2, after_last_edit=True, full_suite=False)],
                           full_suite_status="failed")
    assert check_claims("The entire suite is green and all tests pass.", session).claims[0].status == CONTRADICTED
    session.full_suite_status = "not_run"
    assert check_claims("All tests pass.", session).claims[0].status == UNSUPPORTED


def test_card_and_delivery_say_targeted():
    from engine.agents.review.card import build_card
    from engine.agents.review.delivery import limit_rows, test_section

    evidence = collect_evidence(SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)],
                                                tool_outputs=["ok", TARGETED_OUTPUT]))
    card = build_card(level="light", evidence=evidence, claims=check_claims("All tests pass.", evidence))
    assert card["tests"]["full_suite"] == "not_run" and card["corrections"]
    tests = test_section(evidence)
    assert tests["status"] == "passed" and tests["scope"] == "targeted"
    assert {"kind": "tests_targeted", "text": ""} in limit_rows(evidence, tests, None, [], [])
    full = collect_evidence(SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)],
                                            tool_outputs=["ok", PASS_OUTPUT]))
    assert test_section(full)["scope"] == "full" and build_card(level="light", evidence=full)["tests"]["full_suite"] == "passed"


def test_run_tests_output_names_its_target():
    from engine.tools.code.tests import _target_line

    assert _target_line("tests/test_a.py") == "\nTarget: tests/test_a.py" and _target_line("") == ""
