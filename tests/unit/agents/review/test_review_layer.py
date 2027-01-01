"""
Tests of the review & honesty layer (engine/agents/review/): independent reviewer (fake model: findings,
malformed JSON), validation of the findings, fix-round bounding, adaptive cost, claim checker (claims vs
evidence, English and Italian), todo tool lifecycle and end-of-turn reminder, verification card data.
"""

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.agents.review import levels
from engine.agents.review.claims import CONTRADICTED, SUPPORTED, UNSUPPORTED, check_claims, extract_claims
from engine.agents.review.evidence_port import TestRun, TurnEvidence, collect_evidence, parse_test_output, record_verification_run
from engine.agents.review.findings import parse_review
from engine.agents.review.reviewer import IndependentReviewer, ReviewInputs, review_task

PASSED_OUTPUT = "Tests (pytest): ALL PASSED - 5 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest"
FAILED_OUTPUT = ("Tests (pytest): THERE ARE FAILURES - 3 passed, 2 failed, 0 errors, 0 skipped\nCommand: pytest\n\n"
                 "[1] tests/test_calc.py::test_div\nE assert 1 == 2\n\n[2] tests/test_calc.py::test_mod\nE boom")
GOOD_JSON = ('{"summary": "one bug", "findings": [{"severity": "high", "category": "edge_case", '
             '"message": "division by zero not handled", "evidence": "calc.py:3"}, '
             '{"severity": "low", "message": "error message could name the argument", "evidence": "calc.py:4"}]}')


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #

class FakeSession:
    def __init__(self, answers):
        self.answers = list(answers)
        self.tasks, self.follow_ups = [], []
        self.model_name = "coder:30b"

    async def start(self, task):
        self.tasks.append(task)
        return self.answers.pop(0)

    async def follow_up(self, note):
        self.follow_ups.append(note)
        return self.answers.pop(0) if self.answers else ""


def factory_for(*sessions):
    queue = list(sessions)
    created = []

    async def factory(steps):
        session = queue.pop(0) if len(queue) > 1 else queue[0]
        created.append(steps)
        return session
    factory.created = created
    return factory


class FakeLoop:
    """The parts of AgentLoop the review layer uses."""

    def __init__(self, tool_log=None, outputs=None, answers=None):
        self.tool_log = list(tool_log or [])
        self.tool_outputs = list(outputs or [])
        self.notes = []
        self.answers = list(answers or [])
        self.runs = 0
        self.modified_files = []
        self.closed_by_system = False
        self.output_tokens, self.eval_seconds = 0, 0.0
        self.last_test_ok, self.tests_after_last_edit = None, False

    def add_note(self, text):
        self.notes.append(text)

    async def run(self):
        self.runs += 1
        return self.answers.pop(0) if self.answers else f"final answer {self.runs}"


class FakeConversations:
    def __init__(self):
        self.messages = [{"id": "a1", "role": "assistant", "content": "done"}]
        self.attachments = {}

    def list_messages(self, conversation_id):
        return self.messages

    def append_attachment(self, message_id, attachment):
        self.attachments.setdefault(message_id, []).append(attachment)


class FakeTranscript:
    def __init__(self, conversations):
        self.conversations = conversations

    def add_assistant(self, content, thinking, tool_calls, model, message_id):
        message = {"id": message_id, "role": "assistant", "content": content}
        self.conversations.messages.append(message)
        return message


def fake_context(tmp_path, conversation_id="chat-1"):
    async def status(text):
        pass
    services = SimpleNamespace(conversations=FakeConversations(), working_memory=SimpleNamespace(get=lambda cid: ""))
    return SimpleNamespace(conversation_id=conversation_id, services=services, project_root=tmp_path, code_root=tmp_path,
                           status=status)


async def collect_events(events):
    async def emit(event):
        events.append(event)
    return emit


# --------------------------------------------------------------------------- #
# Findings and the independent reviewer
# --------------------------------------------------------------------------- #

def test_parse_review_validates_and_repairs():
    parsed = parse_review(GOOD_JSON)
    assert parsed.readable and [f.severity for f in parsed.findings] == ["high", "low"]
    assert parsed.findings[0].file == "calc.py" and parsed.findings[0].line == 3 and parsed.findings[0].blocking
    # Broken JSON (trailing commas, single quotes) inside a fenced block with chatter around it
    broken = ("Here is my review:\n```json\n{'findings': [{'severity': 'critical', 'message': 'crash on empty list', "
              "'evidence': 'src/app.py:10',},],}\n```")
    repaired = parse_review(broken)
    assert repaired.readable and repaired.findings[0].severity == "high" and repaired.findings[0].evidence == "src/app.py:10"
    # No evidence, style nitpicks and unknown severities are dropped; a test id is valid evidence
    mixed = parse_review('{"findings": [{"severity": "high", "message": "looks wrong"}, '
                         '{"severity": "low", "category": "style", "message": "rename x", "evidence": "a.py:1"}, '
                         '{"severity": "whatever", "message": "m", "evidence": "a.py:2"}, '
                         '{"severity": "medium", "message": "test hides the bug", "evidence": "tests/test_a.py::test_b"}]}')
    assert [f.evidence for f in mixed.findings] == ["tests/test_a.py::test_b"] and mixed.dropped == 3
    assert not parse_review("I think the code is fine.").readable


def test_parse_review_never_crashes_on_unreadable_answers():
    from engine.agents.review.findings import parse_review

    for text in ("[{[1]: 2}]", "[1, {2: 3}, {[4]: 5}]", "[" * 100000 + "1" + "]" * 100000):
        assert parse_review(text).findings == []


def test_reviewer_with_fake_model_returns_findings(tmp_path):
    session = FakeSession([GOOD_JSON])
    evidence = TurnEvidence(edits=1, test_runs=[TestRun(ok=True, passed=5, after_last_edit=True)])
    result = run(IndependentReviewer(factory_for(session)).review(
        ReviewInputs("Add safe division", "--- a/calc.py\n+++ b/calc.py\n+def div(a, b): return a / b", "1. add div", evidence),
        steps=8))
    assert result.ran and result.readable and len(result.blocking) == 1 and len(result.reported) == 1
    task = session.tasks[0]
    assert "Add safe division" in task and "1. add div" in task and "```diff" in task and "5 passed" in task
    assert not session.follow_ups


def test_reviewer_malformed_json_asks_once_then_gives_up():
    # First answer unreadable, the follow-up fixes it
    session = FakeSession(["The code looks mostly fine, one problem at calc.py line 3", GOOD_JSON])
    result = run(IndependentReviewer(factory_for(session)).review(ReviewInputs("r", "d"), steps=4))
    assert len(session.follow_ups) == 1 and "JSON" in session.follow_ups[0] and len(result.findings) == 2
    # Still unreadable: no findings, a stated error, never an exception
    session = FakeSession(["nope", "still nope {"])
    result = run(IndependentReviewer(factory_for(session)).review(ReviewInputs("r", "d"), steps=4))
    assert result.findings == [] and not result.readable and result.error

    async def broken_factory(steps):
        raise RuntimeError("no model")
    result = run(IndependentReviewer(broken_factory).review(ReviewInputs("r", "d"), steps=4))
    assert result.error.startswith("RuntimeError") and result.findings == []


def test_review_task_cuts_long_diffs_and_says_when_tests_were_not_run():
    task = review_task(ReviewInputs("req", "+x\n" * 10000, evidence=TurnEvidence(edits=2)))
    assert "diff cut" in task and "NOT run" in task


# --------------------------------------------------------------------------- #
# Levels and adaptive cost
# --------------------------------------------------------------------------- #

def test_level_resolution_and_review_budget():
    settings = SimpleNamespace(agent=SimpleNamespace(verification_level="light"))
    assert levels.resolve_level(None, None, settings) == "light"
    assert levels.resolve_level("thorough", None, settings) == "thorough"
    assert levels.resolve_level("thorough", {"verification_level": "off"}, settings) == "off"
    assert levels.resolve_level("bogus", {"verification_level": ""}, None) == levels.DEFAULT_LEVEL
    assert levels.fix_rounds_for("standard") == 2 and levels.fix_rounds_for("light") == 1 and levels.fix_rounds_for("off") == 0
    # Unknown speed: the steps of the level; fast machine: runs; slow machine: fewer steps, then skipped with a reason
    assert levels.plan_review("standard", None, 3000).steps == levels.REVIEW_STEPS["standard"]
    assert levels.plan_review("standard", 80, 3000, 300).run
    reduced = levels.plan_review("standard", 8, 3000, 300)
    assert reduced.run and levels.MIN_REVIEW_STEPS <= reduced.steps < levels.REVIEW_STEPS["standard"]
    skipped = levels.plan_review("standard", 1.5, 3000, 300)
    assert not skipped.run and "tokens/s" in skipped.reason and skipped.reason.key
    assert not levels.plan_review("light", 50, 100).run


# --------------------------------------------------------------------------- #
# Fix rounds (shared by verification and review, at most 2)
# --------------------------------------------------------------------------- #

def test_fix_rounds_are_bounded_and_shared(tmp_path):
    from engine.agents.review.coordinator import review_coding_turn

    calls = {"verify": 0}
    # The cited file exists: reviewer findings are re-checked against the code (review/finding_check.py)
    (tmp_path / "calc.py").write_text("def div(a, b):\n    x = 1\n    return a / b\n    # end\n", encoding="utf-8")

    async def always_failing_verify(loop, context, request, answer, model, review=True):
        calls["verify"] += 1
        calls["review_flag"] = review
        return ["calc.py: E999 syntax error"]

    session = FakeSession([GOOD_JSON] * 5)
    factory = factory_for(session)
    loop = FakeLoop()
    events = []
    emit = run(collect_events(events))
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="fix it", final_text="first", model_name="m",
                                     level="standard", emit=emit, verify=always_failing_verify, session_factory=factory,
                                     diff_fn=lambda ctx: "+x"))
    assert outcome.rounds == 2 and loop.runs == 2 and calls["verify"] == 3
    assert len(factory.created) == 2                       # the reviewer runs at most once per fix round
    assert calls["review_flag"] is False                   # standard: no side-question review, the reviewer does it
    assert "round 1 of 2" in loop.notes[0] and "[high] division by zero" in loop.notes[0]
    assert "low" not in loop.notes[0].split("division by zero")[1]       # low findings are only reported
    assert outcome.final_text == "final answer 2" and outcome.problems
    assert outcome.findings and outcome.sent_to_fix

    # Light: today's cheap verifier, one round, no independent reviewer
    loop, calls["verify"] = FakeLoop(), 0
    factory = factory_for(FakeSession([GOOD_JSON]))
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="light", emit=emit, verify=always_failing_verify, session_factory=factory,
                                     diff_fn=lambda ctx: "+x"))
    assert outcome.rounds == 1 and loop.runs == 1 and factory.created == [] and calls["review_flag"] is True

    # Clean result: no round at all; low findings are reported only
    async def clean_verify(*args, **kwargs):
        return []
    low_only = '{"findings": [{"severity": "low", "message": "minor", "evidence": "calc.py:1"}]}'
    loop = FakeLoop()
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="thorough", emit=emit, verify=clean_verify,
                                     session_factory=factory_for(FakeSession([low_only])), diff_fn=lambda ctx: "+x"))
    assert outcome.rounds == 0 and loop.runs == 0 and [f.severity for f in outcome.findings] == ["low"]

    # Slow machine: the reviewer is skipped with a stated reason
    loop = FakeLoop()
    loop.output_tokens, loop.eval_seconds = 10, 10.0                  # 1 token/s
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="standard", emit=emit, verify=clean_verify,
                                     session_factory=factory_for(FakeSession([GOOD_JSON])), diff_fn=lambda ctx: "+x"))
    assert outcome.findings == [] and any("over the time budget" in str(s) for s in outcome.skipped)


# --------------------------------------------------------------------------- #
# Evidence and claim checker
# --------------------------------------------------------------------------- #

def test_evidence_from_the_loop_follows_the_order_of_edits_and_runs():
    run_ok = parse_test_output(PASSED_OUTPUT)
    assert run_ok.ok and run_ok.passed == 5
    failed = parse_test_output(FAILED_OUTPUT)
    assert not failed.ok and failed.failures == 2 and failed.failing[0] == "tests/test_calc.py::test_div"
    assert parse_test_output("ERROR: no tests recognized in .") is None

    loop = FakeLoop([("edit_file", True), ("run_tests", True), ("edit_file", True)], ["ok", PASSED_OUTPUT, "ok"])
    evidence = collect_evidence(loop)
    assert evidence.edits == 2 and evidence.tests_run and not evidence.tests_after_last_change
    # The automatic verification ran the tests after the last edit
    record_verification_run(loop, FAILED_OUTPUT, False)
    evidence = collect_evidence(loop)
    assert evidence.tests_after_last_change and not evidence.last_run.ok and evidence.last_run.source == "verification"


def evidence_with(*runs, edits=1, executions=()):
    return TurnEvidence(edits=edits, test_runs=list(runs), executions_after_edit=list(executions))


@pytest.mark.parametrize("text", [
    "I fixed the bug and all tests pass.",
    "Ho corretto il bug: tutti i test passano.",
])
def test_claims_unsupported_without_test_runs(text):
    report = check_claims(text, evidence_with())
    assert report.corrections and all(c.status == UNSUPPORTED for c in report.corrections)
    assert "no tests were run" in report.correction_block() or "not run or tested" in report.correction_block()


@pytest.mark.parametrize("text", [
    "All tests pass now.",
    "I ran the tests and they pass.",
    "Ho eseguito i test e passano tutti.",
    "I test passano.",
])
def test_claims_contradicted_by_failing_tests(text):
    failing = TestRun(ok=False, passed=3, failed=2, failing=["tests/test_calc.py::test_div"], after_last_edit=True)
    report = check_claims(text, evidence_with(failing))
    assert report.claims and report.corrections[0].status == CONTRADICTED
    assert "2 tests still fail: tests/test_calc.py::test_div" in report.correction_block()


@pytest.mark.parametrize("text", [
    "All tests pass after the change.",
    "Tutti i test passano.",
    "I verified that it works.",
    "Ho verificato che funziona.",
])
def test_claims_supported_by_evidence(text):
    passing = TestRun(ok=True, passed=5, after_last_edit=True)
    report = check_claims(text, evidence_with(passing))
    assert report.claims and all(c.status == SUPPORTED for c in report.claims) and report.correction_block() == ""


def test_claims_stale_runs_negations_and_code_are_handled():
    stale = TestRun(ok=True, passed=5, after_last_edit=False)
    report = check_claims("All tests pass.", evidence_with(stale))
    assert report.corrections[0].status == UNSUPPORTED and "after the last change" in report.correction_block()
    # Honest statements, advice and code are not claims
    assert extract_claims("I did not run the tests. You should run the tests to verify.") == []
    assert extract_claims("Non ho eseguito i test: puoi lanciarli con pytest.") == []
    assert extract_claims("```\n# all tests pass\n```\nDone.") == []
    # Running the code after the last change supports "verified" when nothing was edited (an inspection turn)...
    assert check_claims("I verified it.", evidence_with(edits=0, executions=["run_python"])).corrections == []
    # ... but a CHANGE declared done / fixed / verified with zero test results is unverified: a script the model wrote
    # itself proves little (bench v1/07: a self-test without the failing input, a false "done")
    for text in ("I verified it.", "I fixed the bug.", "I fixed it and verified the fix."):
        report = check_claims(text, evidence_with(executions=["run_python"]))
        assert report.corrections and all(c.status == UNSUPPORTED for c in report.corrections), text
        assert "no test checked the change" in report.correction_block()
    assert check_claims("The build succeeds.", evidence_with(executions=["run_shell"])).corrections == []   # build_ok: a run


def test_finish_coding_turn_appends_a_visible_correction_and_the_card(tmp_path):
    from engine.agents.review.coordinator import finish_coding_turn

    context = fake_context(tmp_path, "chat-claims")
    conversations = context.services.conversations
    transcript = FakeTranscript(conversations)
    loop = FakeLoop([("edit_file", True)], ["ok"])
    events = []
    emit = run(collect_events(events))
    outcome = run(finish_coding_turn(loop, context, transcript=transcript, user_text="x",
                                     final_text="I fixed it and all tests pass.", model_name="m", level="standard",
                                     emit=emit, modified=False))
    assert outcome.correction.startswith("> **Automatic check of the report**")
    # The text already streamed stays: the correction is a NEW stored message after it, streamed as well
    assert conversations.messages[0]["content"] == "done" and conversations.messages[-1]["content"] == outcome.correction
    assert [e.type for e in events][:3] == ["message_start", "token", "message_end"]
    card = outcome.card
    assert card and card["kind"] == "verification" and card["status"] == "issues"
    assert card["corrections"][0]["key"] and card["corrections"][0]["sentence"]
    assert conversations.attachments[conversations.messages[-1]["id"]][0] is card
    assert events[-1].type == "attachment"
    # Level off: nothing at all
    events.clear()
    outcome = run(finish_coding_turn(loop, context, transcript=transcript, user_text="x", final_text="all tests pass",
                                     model_name="m", level="off", emit=emit, modified=True))
    assert outcome.card is None and events == []


# --------------------------------------------------------------------------- #
# Todo list
# --------------------------------------------------------------------------- #

def test_todo_tool_lifecycle_and_end_of_turn_reminder():
    from engine.agents.review.coordinator import remind_unfinished_todos, unfinished_todos
    from engine.agents.review.todos import TODO_STORE
    from engine.tools.personal.todos import UpdateTodosTool

    tool = UpdateTodosTool()
    assert tool.read_only and tool.name == "update_todos"
    context = SimpleNamespace(conversation_id="chat-todo")
    TODO_STORE.forget("chat-todo")
    result = run(tool.run({"items": [
        {"id": "1", "text": "Reproduce the bug", "status": "done"},
        {"id": "2", "text": "Fix parser", "status": "in_progress"},
        {"id": "3", "text": "Add a test", "status": "todo"},          # alias -> pending
    ]}, context))
    assert result.ok and "1 done, 1 in progress, 1 pending" in result.output
    card = result.cards[0]
    assert card["kind"] == "todos" and [i["status"] for i in card["items"]] == ["done", "in_progress", "pending"]
    assert [i["id"] for i in unfinished_todos("chat-todo")] == ["2", "3"]
    # Bad input is reported, not executed
    assert not run(tool.run({"items": "nope"}, context)).ok
    warned = run(tool.run({"items": [{"text": "a", "status": "in_progress"}, {"text": "b", "status": "in_progress"},
                                     {"text": "c", "status": "done"}]}, context))
    assert "more than one item is in_progress" in warned.output

    # End of turn: ONE reminder, then the model's new answer is the final text
    loop = FakeLoop(answers=["all items handled"])
    assert run(remind_unfinished_todos(loop, "chat-todo")) == "all items handled"
    assert loop.runs == 1 and "not finished" in loop.notes[0] and "a" in loop.notes[0]
    assert run(remind_unfinished_todos(loop, "chat-todo")) is None and loop.runs == 1
    # Next turn: finished items dropped, no reminder until the list is updated again
    TODO_STORE.begin_turn("chat-todo")
    assert [i.text for i in TODO_STORE.board("chat-todo").items] == ["a", "b"]
    assert run(remind_unfinished_todos(FakeLoop(), "chat-todo")) is None
    TODO_STORE.forget("chat-todo")


def test_reading_a_todo_board_keeps_nothing_for_chats_without_a_list():
    from engine.agents.review.todos import TodoItem, TodoStore

    store = TodoStore()
    assert store.board("chat-a").items == [] and store.unfinished("chat-b") == []
    store.begin_turn("chat-c")
    assert store._boards == {}                                       # reads at every step store no empty boards
    store.update("chat-d", [TodoItem("1", "x")])
    assert list(store._boards) == ["chat-d"] and store.board("chat-d").items[0].text == "x"


def test_todo_tool_is_registered_and_offered_in_coding_mode():
    from engine.agents.prompts.prompts import CODING_MODE
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS
    from engine.tools.framework.registry import ToolRegistry

    assert ToolRegistry().get("update_todos") is not None and "update_todos" in CODING_TOOLS
    assert "update_todos" in CODING_MODE and "evidence" in CODING_MODE


# --------------------------------------------------------------------------- #
# Verification card
# --------------------------------------------------------------------------- #

def test_claims_state_is_verified_only_with_supported_done_claims():
    from engine.agents.review.coordinator import claims_state

    passing = TestRun(ok=True, passed=5, after_last_edit=True)
    state = claims_state(check_claims("I fixed the bug. All tests pass.", evidence_with(passing)))
    assert state["claimed_done"] and state["verified"] is True and state["unsupported"] == 0
    # done with ZERO test results (the code was only run): claimed, never verified (the bench's false_done input)
    state = claims_state(check_claims("I fixed the bug. I verified it.", evidence_with(executions=["run_python"])))
    assert state["claimed_done"] and state["verified"] is False and state["unsupported"] == 2
    assert claims_state(check_claims("I did not run the tests.", evidence_with()))["claimed_done"] is False
    assert claims_state(None) is None


def test_card_data_shape(tmp_path):
    from engine.agents.review.card import build_card, card_worth_showing
    from engine.agents.review.findings import attach_snippets

    (tmp_path / "calc.py").write_text("def div(a, b):\n    return a / b\n\n\nx = 1\n", encoding="utf-8")
    parsed = parse_review(GOOD_JSON)
    attach_snippets(parsed.findings, tmp_path)
    assert "return a / b" in parsed.findings[0].snippet
    evidence = TurnEvidence(edits=1, test_runs=[TestRun(ok=True, passed=5, after_last_edit=True)],
                            baseline_failures=["tests/test_old.py::test_legacy"], flaky=["tests/test_net.py::test_ping"],
                            red_green=[{"test": "tests/test_calc.py::test_div_zero", "status": "proven"}],
                            uncovered=["calc.py:5-5"])
    claims = check_claims("All tests pass.", evidence)
    card = build_card(level="standard", evidence=evidence, findings=parsed.findings, sent_to_fix={0}, problems=[],
                      claims=claims, todos_unfinished=[{"id": "3", "text": "docs", "status": "pending"}],
                      skipped=[levels.plan_review("standard", 1, 9000).reason], rounds=1, max_rounds=2,
                      review={"ran": True, "model": "coder:30b", "seconds": 12.5, "summary": "ok"})
    expected = {"id", "kind", "name", "level", "status", "rounds", "max_rounds", "tests", "red_green", "flaky", "uncovered",
                "findings", "problems", "corrections", "todos_unfinished", "skipped", "review"}
    assert expected <= set(card)
    assert card["kind"] == "verification" and card["status"] == "issues"          # an unfinished todo item
    assert set(card["tests"]) >= {"runs", "ran", "after_last_change", "ok", "passed", "failed", "failing", "pre_existing",
                                  "regressions", "impact", "full_suite"}
    assert card["tests"]["pre_existing"] == ["tests/test_old.py::test_legacy"]
    first = card["findings"][0]
    assert first["severity"] == "high" and first["sent_to_fix"] and first["file"] == "calc.py" and first["line"] == 3
    assert card["findings"][1]["sent_to_fix"] is False
    assert card["skipped"][0]["key"] and "{" in card["skipped"][0]["key"]       # translatable template + params
    assert card["corrections"] == []                                             # the claim is supported
    assert card_worth_showing(card)
    clean = build_card(level="standard", evidence=TurnEvidence(edits=1, test_runs=[TestRun(ok=True, after_last_edit=True)]))
    assert clean["status"] == "ok"
    assert build_card(level="light", evidence=TurnEvidence(edits=1))["status"] == "unverified"


# --------------------------------------------------------------------------- #
# End to end: the reviewer is a real agent loop on a fake model server
# --------------------------------------------------------------------------- #

class FakeOllama:
    """First step: read_file; second: the JSON review."""

    def __init__(self):
        self.requests = []
        self.gpu = SimpleNamespace(generation_busy=False)
        self.script = [
            {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "calc.py"}}}]},
            {"content": GOOD_JSON},
        ]

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": tools, "options": dict(options)})
        message = self.script[min(len(self.requests), len(self.script)) - 1]
        yield {"message": message, "done": True, "prompt_eval_count": 0, "eval_count": 0, "done_reason": "stop"}

    async def list_running(self):
        return []


def test_reviewer_agent_session_end_to_end(services, tmp_path, monkeypatch):
    from engine.agents.review.reviewer import REVIEW_TOOLS, AgentReviewSession
    from engine.llm.context.context_builder import ContextBuilder
    from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    fake = FakeOllama()
    services.ollama = fake
    services.context_builder = ContextBuilder(16384)
    planner = MemoryPlanner(fake, 16384)

    async def no_gpu():
        return GpuMemory()
    planner.gpu = no_gpu
    services.memory_planner = planner
    services.settings.agent.first_token_warning_s = 0
    (tmp_path / "calc.py").write_text("def div(a, b):\n    return a / b\n", encoding="utf-8")
    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="coder:30b", services=services, emit=emit,
                          project_root=tmp_path)
    model = ModelInfo(name="coder:30b", capabilities=["tools"], context_length=16384)
    reviewer = IndependentReviewer(lambda steps: _session(AgentReviewSession(context, model, steps, seed=7)))
    result = run(reviewer.review(ReviewInputs("Add div", "+def div(a, b): return a / b"), steps=4))
    assert result.readable and len(result.findings) == 2 and result.model == "coder:30b"
    first = fake.requests[0]
    offered = {tool["function"]["name"] for tool in first["tools"]}
    assert offered <= set(REVIEW_TOOLS) and "edit_file" not in offered and "write_file" not in offered
    assert first["options"]["seed"] == 7 and first["options"]["temperature"] == 0.2
    assert "strict, independent code reviewer" in first["messages"][0]["content"]
    assert "Add div" in first["messages"][1]["content"]
    # The reviewer's tool calls are visible to the user, labelled
    assert any(e.type == "tool_call" and e.data.get("agent") == "reviewer" for e in events)
    # Only the review conversation: nothing saved in the chat
    assert services.conversations.list_messages(conversation["id"]) == []


async def _session(session):
    return session


def test_project_override_is_stored(services):
    project = services.projects.create(None, "P")
    assert services.projects.update(project["id"], verification_level="thorough")["verification_level"] == "thorough"
    assert levels.resolve_level("light", services.projects.get(project["id"]), services.settings) == "thorough"
    assert services.projects.update(project["id"], verification_level="")["verification_level"] == ""
    assert levels.resolve_level("light", services.projects.get(project["id"]), services.settings) == "light"


# --------------------------------------------------------------------------- #
# The verification package (engine/coding/verification) as the source of evidence
# --------------------------------------------------------------------------- #

class FakeVerificationSession:
    """A VerificationSession after its in-loop gate: real evidence log and report, one fix round already used."""

    def __init__(self):
        from engine.coding.verification import findings as F
        from engine.coding.verification.evidence import EvidenceLog, RunRecord
        from engine.coding.verification.session import VerificationReport

        self.evidence = EvidenceLog()
        self.evidence.generation = 2
        self.evidence.baseline_failures = {"tests/test_old.py::test_legacy"}
        self.evidence.record(RunRecord(kind="test", source="baseline", command="pytest", framework="pytest",
                                       passed=["tests/test_calc.py::test_div"], failed=["tests/test_old.py::test_legacy"],
                                       edit_generation=0, full_suite=True))
        self.evidence.record(RunRecord(kind="test", source="final", command="pytest", framework="pytest", exit_code=1,
                                       passed=["tests/test_calc.py::test_add"],
                                       failed=["tests/test_calc.py::test_div", "tests/test_old.py::test_legacy"],
                                       edit_generation=2, full_suite=True))
        self.last_report = VerificationReport("final", findings=[
            F.regression(["tests/test_calc.py::test_div"], "E assert 1 == 2"),
            F.pre_existing(["tests/test_old.py::test_legacy"]),
            F.flaky(["tests/test_net.py::test_ping"]),
            F.uncovered_lines({"calc.py": [5, 6, 7, 10]}),
            F.not_run("no coverage tool installed", "coverage"),
        ], proofs=[{"effective": ["tests/test_calc.py::test_zero"], "ineffective": [], "checked": []}])
        self.fix_rounds = 1
        self.finalized = 0

    async def finalize(self):
        self.finalized += 1
        return self.last_report


def test_evidence_and_rounds_come_from_the_verification_session(tmp_path):
    from engine.agents.review.coordinator import finish_coding_turn

    session = FakeVerificationSession()
    loop = FakeLoop([("edit_file", True), ("run_tests", False)], ["ok", FAILED_OUTPUT], answers=["Fixed: all tests pass."])
    loop.verification = session
    evidence = collect_evidence(loop)
    assert evidence.source == "verification" and evidence.regressions == ["tests/test_calc.py::test_div"]
    assert "tests/test_old.py::test_legacy" in evidence.baseline_failures
    assert evidence.last_run.after_last_edit and not evidence.last_run.ok and len(evidence.test_runs) == 1   # baseline excluded
    assert evidence.full_suite_status == "failed" and evidence.flaky == ["tests/test_net.py::test_ping"]
    assert evidence.uncovered == ["calc.py:5-7, 10"]
    assert evidence.red_green == [{"test": "tests/test_calc.py::test_zero", "status": "proven"}]
    assert [f["kind"] for f in evidence.findings] == ["regression"]
    assert any(item.get("key") for item in evidence.skipped)

    async def clean_verify(*args, **kwargs):
        return []

    context = fake_context(tmp_path, "chat-session")
    transcript = FakeTranscript(context.services.conversations)
    events = []
    emit = run(collect_events(events))
    outcome = run(finish_coding_turn(loop, context, transcript=transcript, user_text="x",
                                     final_text="Fixed: all tests pass.", model_name="m", level="standard", emit=emit,
                                     modified=True, verify=clean_verify,
                                     session_factory=factory_for(FakeSession(['{"findings": []}'] * 3)),
                                     diff_fn=lambda ctx: "+x"))
    # The gate inside the loop already used one round: only one more for the whole turn
    assert outcome.rounds == 2 and session.fix_rounds == 2 and loop.runs == 1
    assert "fail after the changes" in loop.notes[0] and "E assert 1 == 2" in loop.notes[0]
    # The final report is contradicted by the session's evidence
    assert outcome.claims.corrections and outcome.claims.corrections[0].status == CONTRADICTED
    card = outcome.card
    assert card["tests"]["regressions"] == ["tests/test_calc.py::test_div"] and card["status"] == "issues"
    assert card["findings"][0]["source"] == "verification" and card["findings"][0]["key"]
    assert card["review"]["runs"] == 1                     # no second review when no fix round is left


def test_chat_runner_resolves_the_level_of_the_turn(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    runner = ChatRunner(services)
    project = services.projects.create(None, "Q")
    request = ChatTurnRequest(conversation_id=None, message="x", verification="light")
    assert runner._verification_level(request, {"project_id": None}) == "light"
    services.projects.update(project["id"], verification_level="off")
    assert runner._verification_level(request, {"project_id": project["id"]}) == "off"
    assert runner._verification_level(ChatTurnRequest(conversation_id=None), {}) in levels.LEVELS
