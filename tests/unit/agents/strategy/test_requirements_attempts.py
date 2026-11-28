"""
Requirements checklist (engine/agents/modes/requirements.py) and strategy reset after repeated failures
(engine/agents/strategy/attempts.py), with their wiring in the review coordinator, the agent loop and the chat runner.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.modes import requirements as R
from engine.agents.strategy.attempts import FIX_ATTEMPTS_LIMIT, MAX_RESETS, AttemptsLog
from engine.agents.review.evidence_port import TestRun, TurnEvidence
from engine.tools.framework.base import Tool, ToolResult

REQUEST = "Fix the division by zero in calc.py. Don't touch anything else. Keep the public API unchanged. Add tests."


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

def test_deterministic_extraction_splits_sentences_and_classifies_constraints():
    found = R.deterministic_requirements("Hi! " + REQUEST + "\n\n```python\ndef div(a, b): return a / b\n```\nThanks!")
    assert [item.text for item in found.items] == [
        "Fix the division by zero in calc.py.", "Don't touch anything else.", "Keep the public API unchanged.", "Add tests."]
    assert [item.kind for item in found.items] == [R.GENERIC, R.SCOPE, R.KEEP_API, R.ADD_TESTS]
    assert found.source == "split" and found.request_files == ["calc.py"]
    assert found.items[0].files == ["calc.py"]
    note = found.note()
    assert note.startswith(R.NOTE_TITLE) and "2. Don't touch anything else." in note
    # Italian constraints and list items
    italian = R.deterministic_requirements("- correggi il bug in parser.py\n- non toccare nient'altro\n- non modificare config.py")
    assert [item.kind for item in italian.items] == [R.GENERIC, R.SCOPE, R.PROTECTED]
    assert italian.items[2].files == ["config.py"]
    # Only the files after the negation are protected; "keep everything else as it is" is a scope constraint
    mixed = R.deterministic_requirements("Fix the parser in a.py without changing b.py.")
    assert mixed.items[0].kind == R.PROTECTED and mixed.items[0].files == ["b.py"]
    scope = R.deterministic_requirements("Add a docstring to safe_div in calc.py, and keep everything else exactly as it is.")
    assert [(item.text, item.kind) for item in scope.items] == [
        ("Add a docstring to safe_div in calc.py", R.GENERIC), ("keep everything else exactly as it is.", R.SCOPE)]


def test_model_extraction_is_merged_with_dropped_constraints_and_falls_back():
    long_request = ("I need a new caching layer for the HTTP client in client.py: responses to GET requests should be kept "
                    "in memory for sixty seconds, keyed by the full URL, and POST requests must never be cached. "
                    "The cache must be thread safe because the client is shared by several workers in production. "
                    "Don't touch anything else in the project. Write the docstrings in English.")
    assert not R.is_short(long_request)
    prompts = []

    async def ask(prompt, max_tokens):
        prompts.append((prompt, max_tokens))
        return ("1. Cache GET responses in memory for 60 seconds, keyed by URL\n2. Never cache POST requests\n"
                "3. The cache must be thread safe\n4. Docstrings in English")

    found = run(R.extract_requirements(long_request, ask))
    assert found.source == "model" and len(prompts) == 1
    assert "[Requirements]" in prompts[0][0] and "client.py" in prompts[0][0]
    texts = [item.text for item in found.items]
    assert texts[:4] == ["Cache GET responses in memory for 60 seconds, keyed by URL", "Never cache POST requests",
                         "The cache must be thread safe", "Docstrings in English"]
    assert "Don't touch anything else in the project." in texts        # the model dropped it: added back
    assert [item.id for item in found.items] == list(range(1, len(texts) + 1))

    async def broken(prompt, max_tokens):
        raise RuntimeError("model unavailable")
    fallback = run(R.extract_requirements(long_request, broken))
    assert fallback.source == "split" and any(item.kind == R.SCOPE for item in fallback.items)

    async def never(prompt, max_tokens):
        raise AssertionError("short requests are split without the model")
    assert run(R.extract_requirements(REQUEST, never)).source == "split"


# --------------------------------------------------------------------------- #
# Checking against a synthetic diff
# --------------------------------------------------------------------------- #

DIFF = """--- a/calc.py
+++ b/calc.py
@@ -1,2 +1,4 @@
-def div(a, b):
-    return a / b
+def div(a, b, default=None):
+    if b == 0:
+        return default
+    return a / b
--- a/utils.py
+++ b/utils.py
@@ -1 +1 @@
-X = 1
+X = 2"""


def evidence(ok=True, after=True):
    return TurnEvidence(edits=2, test_runs=[TestRun(ok=ok, passed=3, failed=0 if ok else 1, after_last_edit=after,
                                                    failing=[] if ok else ["test_div"])])


def test_check_against_a_synthetic_diff():
    found = R.deterministic_requirements(REQUEST + " Make sure the tests pass.")
    asked = []

    async def ask(prompt, max_tokens):
        asked.append(prompt)
        return "1: MET - div returns the default when b is zero"

    facts = R.TurnFacts(changed_files=["calc.py", "utils.py"], diff=DIFF, evidence=evidence())
    unmet = run(R.check_requirements(found, facts, ask))
    by_kind = {item.kind: item for item in found.items}
    assert by_kind[R.SCOPE].status == R.UNMET and "utils.py" in by_kind[R.SCOPE].evidence      # "don't touch" violated
    assert by_kind[R.KEEP_API].status == R.UNMET and "div" in by_kind[R.KEEP_API].evidence
    assert by_kind[R.ADD_TESTS].status == R.UNMET                                              # no test file changed
    assert by_kind[R.TESTS_PASS].status == R.MET and by_kind[R.TESTS_PASS].method == "tests"
    assert by_kind[R.GENERIC].status == R.MET and by_kind[R.GENERIC].method == "model"
    assert len(asked) == 1 and "1. Fix the division" in asked[0] and "Don't touch" not in asked[0].split("Requirements:")[1]
    assert {item.kind for item in unmet} == {R.SCOPE, R.KEEP_API, R.ADD_TESTS}
    assert found.fix_lines()[0].startswith("Requirement 2 not met: Don't touch anything else.")
    assert found.correction_lines() and all(line.startswith("Requirement not met") for line in found.correction_lines())
    row = found.rows()[1]
    assert row["status"] == "unmet" and row["evidence"]["key"] == "Files changed outside the request: {files}"

    # The same request done right: only calc.py, signature kept, a test file added, tests green after the change
    good_diff = "--- a/calc.py\n+++ b/calc.py\n@@ -2 +2,3 @@\n-    return a / b\n+    if b == 0:\n+        return None\n+    return a / b"
    facts = R.TurnFacts(changed_files=["calc.py", "tests/test_calc.py"], diff=good_diff, evidence=evidence())
    found = R.deterministic_requirements("Fix the division by zero in calc.py and tests/test_calc.py. Don't touch anything "
                                         "else. Keep the public API unchanged. Add tests.")
    assert run(R.check_requirements(found, facts, ask)) == []
    # Tests failing after the change: the requirement is unmet with the failing test named
    found = R.deterministic_requirements("Make sure the tests pass.")
    run(R.check_requirements(found, R.TurnFacts(changed_files=["calc.py"], evidence=evidence(ok=False)), None))
    assert found.items[0].status == R.UNMET and "test_div" in found.items[0].evidence
    # No deterministic check and no model: honestly "unchecked", never "met"
    found = R.deterministic_requirements("Make the error message friendlier.")
    run(R.check_requirements(found, R.TurnFacts(changed_files=["calc.py"]), None))
    assert found.items[0].status == R.UNCHECKED


# --------------------------------------------------------------------------- #
# Fix rounds: shared budget with the verification and the review
# --------------------------------------------------------------------------- #

class FakeLoop:
    def __init__(self, requirements):
        self.tool_log, self.tool_outputs, self.notes = [], [], []
        self.runs, self.closed_by_system = 0, False
        self.output_tokens, self.eval_seconds = 0, 0.0
        self.modified_files = []
        self.requirements = requirements
        self.verification = None

    def add_note(self, text):
        self.notes.append(text)

    async def run(self):
        self.runs += 1
        return f"final answer {self.runs}"


class FakeConversations:
    def __init__(self):
        self.messages = [{"id": "a1", "role": "assistant", "content": "done"}]
        self.attachments = {}

    def list_messages(self, conversation_id):
        return self.messages

    def append_attachment(self, message_id, attachment):
        self.attachments.setdefault(message_id, []).append(attachment)


def fake_context(tmp_path):
    async def status(text):
        pass
    services = SimpleNamespace(conversations=FakeConversations(), working_memory=SimpleNamespace(get=lambda cid: ""))
    return SimpleNamespace(conversation_id="chat-1", services=services, project_root=tmp_path, code_root=tmp_path,
                           status=status)


def test_unmet_requirements_use_the_shared_fix_round_budget(tmp_path):
    from engine.agents.review.coordinator import finish_coding_turn, review_coding_turn

    async def clean_verify(*args, **kwargs):
        return []

    async def emit(event):
        events.append(event)

    events = []
    # One round already used by the verification gate inside the loop: only ONE more for the requirements (max 2)
    session = SimpleNamespace(fix_rounds=1)
    loop = FakeLoop(R.deterministic_requirements("Fix the bug in calc.py. Don't touch anything else."))
    loop.modified_files = [tmp_path / "calc.py", tmp_path / "utils.py"]          # utils.py: outside the request
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="light", emit=emit, verify=clean_verify, diff_fn=lambda ctx: DIFF,
                                     verification=session))
    # light allows 1 round in total and it was already used: nothing is sent back
    assert loop.runs == 0 and outcome.rounds == 1
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="standard", emit=emit, verify=clean_verify, diff_fn=lambda ctx: "",
                                     verification=session))
    assert loop.runs == 1 and outcome.rounds == 2 and session.fix_rounds == 2      # 1 (gate) + 1 (requirements)
    assert "Requirement 2 not met: Don't touch anything else." in loop.notes[0] and "round 2 of 2" in loop.notes[0]
    assert [row["status"] for row in outcome.requirements] == ["unchecked", "unmet"]

    # The whole end of the turn: still unmet -> correction block, card section, live panel update
    loop = FakeLoop(R.deterministic_requirements("Fix the bug in calc.py. Don't touch anything else."))
    loop.modified_files = [tmp_path / "calc.py", tmp_path / "utils.py"]
    loop.output_tokens, loop.eval_seconds = 10, 10.0               # 1 token/s: the reviewer does not fit the budget
    context = fake_context(tmp_path)
    added = []
    transcript = SimpleNamespace(add_assistant=lambda content, *a: added.append(content) or {"id": "c1", "content": content})
    outcome = run(finish_coding_turn(loop, context, transcript=transcript, user_text="x", final_text="f", model_name="m",
                                     level="standard", emit=emit, modified=True, verify=clean_verify,
                                     diff_fn=lambda ctx: DIFF.split("--- a/utils.py")[0],
                                     session_factory=lambda steps: None, review_max_seconds=0.0))
    assert outcome.rounds == 2 and loop.runs == 2                                   # never more than 2 per turn
    assert added and "Requirement not met: \"Don't touch anything else.\"" in added[0]
    card = context.services.conversations.attachments["a1"][0]
    assert card["status"] == "issues" and card["requirements"][1]["status"] == "unmet"
    panels = [e.data["file"] for e in events if e.type == "attachment" and e.data["file"]["kind"] == "requirements"]
    assert panels and panels[-1]["items"][1]["status"] == "unmet"


# --------------------------------------------------------------------------- #
# Attempts log and strategy reset
# --------------------------------------------------------------------------- #

def make_tests_output(failed, error="AssertionError: expected 3 got 2"):
    status = "ALL PASSED" if not failed else "THERE ARE FAILURES"
    lines = [f"Tests (pytest): {status} - {5 - failed} passed, {failed} failed, 0 errors, 0 skipped"]
    lines += [f"[{i}] test_calc.py::test_{i}\nE   {error}" for i in range(1, failed + 1)]
    return "\n".join(lines)


def edit(log, old="return a / b", new="return a // b", path="calc.py"):
    log.observe({"name": "edit_file", "arguments": {"path": path, "old_text": f"def div(a, b):\n    {old}",
                                                     "new_text": f"def div(a, b):\n    {new}"}}, ToolResult(output="ok"))


def fake_test_run(log, failed, error="AssertionError: expected 3 got 2"):
    output = make_tests_output(failed, error)
    log.observe({"name": "run_tests", "arguments": {}}, ToolResult(output=output, ok=not failed))





def test_attempts_log_records_signatures():
    log = AttemptsLog()
    edit(log)
    fake_test_run(log, 2)
    log.observe({"name": "run_shell", "arguments": {"command": "python calc.py"}},
                ToolResult(output="Traceback...\nZeroDivisionError: division by zero at /tmp/x/calc.py line 12", ok=False))
    assert [a.kind for a in log.attempts] == ["edit", "command", "command"]
    assert log.attempts[0].target == "calc.py (div)"
    assert log.attempts[1].signature == "AssertionError: expected N got N" and log.attempts[1].failures == 2
    assert log.attempts[2].signature.startswith("ZeroDivisionError") and "PATH" in log.attempts[2].signature
    text = log.attempts_text()
    assert "run_tests" in text and "FAILED (2 failing)" in text and "edit_file calc.py (div)" in text


def test_reset_on_persistent_error_not_on_progress():
    log = AttemptsLog()
    fake_test_run(log, 2)
    for attempt in range(FIX_ATTEMPTS_LIMIT):
        assert not log.triggered
        edit(log, new=f"return a / b + {attempt}")
        fake_test_run(log, 2)                                  # same error, same count, after a fix attempt
    assert log.triggered and log.decide() == "reset"
    note = log.step_back_note("1. Fix div\n2. Don't touch anything else")
    assert "Step back" in note and "TWO alternative hypotheses" in note and "2. Don't touch anything else" in note
    assert "AssertionError" in note and "ask_user" in note

    # Progress: 5 -> 3 -> 2 failing is never a trigger, even with the same error text
    log = AttemptsLog()
    for failed in (5, 3, 2, 1):
        edit(log, new=f"return {failed}")
        fake_test_run(log, failed)
    assert not log.triggered
    # Re-running without changing anything is not a fix attempt
    log = AttemptsLog()
    for _ in range(4):
        fake_test_run(log, 2)
    assert not log.triggered
    # A different error each time: something changes, no reset
    log = AttemptsLog()
    for index, error in enumerate(["NameError: name 'x' is not defined", "TypeError: bad operand", "KeyError: 'k'"]):
        edit(log, new=f"return {index}")
        fake_test_run(log, 2, error)
    assert not log.triggered


def test_back_and_forth_edits_and_stuck_detection_trigger():
    log = AttemptsLog()
    edit(log, old="return a / b", new="return a // b")
    assert not log.triggered
    edit(log, old="return a // b", new="return a / b")              # undoes the previous edit
    assert log.triggered and "back and forth" in log._trigger and "calc.py (div)" in log._trigger
    # write_file back and forth (review 2026-10-29): its old text was always "", the undo was never seen
    log = AttemptsLog()
    for before, after in (("A = 1\n", "A = 2\n"), ("A = 2\n", "A = 1\n")):
        result = ToolResult(output="ok")
        result.edit_texts = ("calc.py", before, after)
        log.observe({"name": "write_file", "arguments": {"path": "calc.py", "content": after}}, result)
    assert log.triggered and "back and forth" in log._trigger
    log = AttemptsLog()
    log.flag_stuck()
    assert log.decide() == "reset" and "no progress" in log.last_reason


def test_stop_after_the_second_reset_without_progress():
    log = AttemptsLog()
    decisions = []
    fake_test_run(log, 2)
    for round_number in range(MAX_RESETS + 1):
        for attempt in range(FIX_ATTEMPTS_LIMIT):
            edit(log, new=f"return {round_number}{attempt}")
            fake_test_run(log, 2)
        decisions.append(log.decide())
    assert decisions == ["reset"] * MAX_RESETS + ["stop"] and log.stopped
    report = log.stop_report()
    assert "I stopped" in report and "What I tried" in report and "run_tests" in report
    assert log.tried_lines() and "AssertionError" in log.tried_lines()[-1]

    # Progress between resets gives the agent its chances back: never a stop
    log = AttemptsLog()
    failing = 6
    fake_test_run(log, failing)
    decisions = []
    for round_number in range(MAX_RESETS + 2):
        for attempt in range(FIX_ATTEMPTS_LIMIT):
            edit(log, new=f"return {round_number}{attempt}")
            fake_test_run(log, failing)
        decisions.append(log.decide())
        failing -= 1
        edit(log, new=f"progress {round_number}")
        fake_test_run(log, failing)                         # one test fewer failing: progress
    assert decisions == ["reset"] * (MAX_RESETS + 2) and not log.stopped


# --------------------------------------------------------------------------- #
# The agent loop: reset note, then stop with a report
# --------------------------------------------------------------------------- #

class LoopModel:
    """Fake Ollama for the agent loop: edits calc.py and runs the tests, which always fail the same way."""

    def __init__(self):
        self.calls = []
        self.step = 0

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        self.step += 1
        if self.step % 2:
            call = {"function": {"name": "edit_file", "arguments": {"path": "calc.py", "old_text": "x",
                                                                    "new_text": f"y{self.step}"}}}
        else:
            call = {"function": {"name": "run_tests", "arguments": {}}}

        async def stream():
            yield {"message": {"content": "", "tool_calls": [call]}, "done": True}
        return stream()


class FakeTool(Tool):
    group = "code"

    def __init__(self, name, output, ok=True):
        self.name, self.output, self.ok = name, output, ok

    async def run(self, arguments, context):
        return ToolResult(output=self.output, ok=self.ok)


def test_agent_loop_injects_step_back_then_stops(services, monkeypatch):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)
    fake = LoopModel()
    services.ollama.chat_stream = fake.chat_stream

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}
    services.memory_planner.options_for = options_for
    services.permissions.set_full_access("chat-loop", True)
    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)
    tools = [FakeTool("edit_file", "edited"), FakeTool("run_tests", make_tests_output(2), ok=False)]
    statuses = []

    async def emit(event):
        if event.type == "status":
            statuses.append(event.data["text"])

    context = ToolContext(conversation_id="chat-loop", model_name="m", services=services, emit=emit)
    services.settings.agent.no_progress_limit = 50
    loop = AgentLoop(services, AgentConfig(model=model, tools=tools, max_steps=40, coding=True, initial_analysis=False),
                     EphemeralTranscript("Fix div in calc.py", 32768), context, lambda: _prompt())
    loop.requirements = R.deterministic_requirements("Fix div in calc.py. Don't touch anything else.")
    final = run(loop.run())
    assert loop.closed_by_system and loop.attempts.stopped and loop.attempts.resets == MAX_RESETS
    assert final.startswith("I stopped") and "What I tried" in final
    sent = [m["content"] for messages in fake.calls for m in messages if m["role"] == "user"]
    step_backs = [text for text in sent if text.startswith("[Step back")]
    assert step_backs and "2. Don't touch anything else." in step_backs[0]
    assert any("Changing strategy" in str(s) for s in statuses)
    # The requirements are sent right after the request of the turn, as a step note (the model works against them)
    first_users = [m["content"] for m in fake.calls[0] if m["role"] == "user"]
    assert first_users[0].startswith("Fix div in calc.py") and first_users[1].startswith(R.NOTE_TITLE)
    assert len(fake.calls) < 40                                       # it stopped instead of looping to the limit


async def _prompt():
    from engine.agents.prompts.prompts import PromptParts
    return PromptParts("You are a test agent.", "time: now")


# --------------------------------------------------------------------------- #
# MULTI-TURN: two turns in the same chat through the real chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-test"


class ChatModel:
    """Fake Ollama: analysis and side questions answered by content, steps follow a per-turn script."""

    def __init__(self):
        self.scripts: list[list[dict]] = []
        self.calls: list[list[dict]] = []
        self.side_questions: list[str] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = messages[-1]["content"] if messages else ""
        if str(last).startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: change calc.py only."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done: I changed the code."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        last = str(messages[-1]["content"]) if messages else ""
        self.side_questions.append(last)
        if last.startswith("[Requirements check]"):
            return {"content": "1: MET - safe_div added to calc.py"}
        return {"content": ""}


def write_call(path, content):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file",
                                                                     "arguments": {"path": path, "content": content}}}]},
            "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("write_file", "auto")
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def test_multi_turn_chat_with_requirements_card_and_notes(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)
    first = ("Add a safe_div function to calc.py that returns None when the divisor is zero. "
             "Don't touch anything else. Keep the public API unchanged.")
    second = ("Now also add a short docstring to safe_div in calc.py explaining the None result, "
              "and keep everything else exactly as it is please.")

    async def scenario():
        # Turn 1: writes calc.py AND utils.py (outside the request): one fix round, then still unmet -> reported
        fake.scripts = [write_call("calc.py", "def div(a, b):\n    return a / b\n\n\ndef safe_div(a, b):\n"
                                              "    return None if b == 0 else a / b\n"),
                        write_call("utils.py", "X = 1\n"),
                        {"message": {"content": "Done: safe_div added."}, "done": True}]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=first, model=MODEL,
                                                                 language="en", verification="light")))
        conversation_id = events1[0]["conversation"]["id"]
        # Turn 2 in the same chat: the stored card, the correction block and the turn note must not break it
        fake.scripts = [write_call("calc.py", "def div(a, b):\n    return a / b\n\n\ndef safe_div(a, b):\n"
                                              "    \"\"\"None when b is zero.\"\"\"\n    return None if b == 0 else a / b\n"),
                        {"message": {"content": "Docstring added."}, "done": True}]
        calls_before = len(fake.calls)
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, events1, events2, calls_before

    conversation_id, events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        panels = [e["file"] for e in events if e["type"] == "attachment" and e["file"].get("kind") == "requirements"]
        assert panels and panels[0]["items"][0]["status"] == "pending"
        assert panels[-1]["items"][0]["status"] in ("met", "unmet", "unchecked")
    # Turn 1: utils.py was outside the request -> sent back once, then reported
    final_panel = [e["file"] for e in events1 if e["type"] == "attachment" and e["file"].get("kind") == "requirements"][-1]
    scope = next(item for item in final_panel["items"] if item["kind"] == "scope")
    assert scope["status"] == "unmet" and "utils.py" in scope["evidence"]["text"]
    assert any("Requirement 2 not met" in str(m.get("content")) for messages in fake.calls for m in messages)
    # Turn 2 changed only calc.py, the file it names: its own scope constraint is met
    final_panel = [e["file"] for e in events2 if e["type"] == "attachment" and e["file"].get("kind") == "requirements"][-1]
    assert [item["status"] for item in final_panel["items"] if item["kind"] == "scope"] == ["met"]

    messages = services.conversations.list_messages(conversation_id)
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert cards and cards[0]["requirements"] and cards[0]["status"] == "issues"
    assert any("Requirement not met" in (m.get("content") or "") for m in messages if m["role"] == "assistant")
    # Turn 2 saw the whole first turn (with its note) and its own requirements
    second_turn_calls = fake.calls[calls_before:]
    assert second_turn_calls
    user_texts = [m["content"] for m in second_turn_calls[-1] if m["role"] == "user"]

    def checklist_follows(request_text: str) -> bool:
        start = next(i for i, text in enumerate(user_texts) if request_text in text)
        return any(text.startswith(R.NOTE_TITLE) for text in user_texts[start + 1:start + 4])
    assert checklist_follows(first) and checklist_follows(second)


def test_long_request_is_listed_by_the_resident_model_without_freezing_the_note(services, monkeypatch):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    request = ("Refactor the storage layer in store.py so that every query goes through one helper with retries, "
               "log every retry with the attempt number, keep the public API unchanged because other teams import it, "
               "and do not touch the migrations folder at all. The helper must be covered by unit tests that "
               "simulate a locked database, and the docstrings must be written in English like the rest of the code.")
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)
    asked = []

    async def chat(model_name, messages, tools=None, think=None, options=None, **kwargs):
        asked.append((model_name, messages, tools))
        return {"content": "1. One query helper with retries in store.py\n2. Log every retry with the attempt number\n"
                           "3. Keep the public API unchanged\n4. Do not touch the migrations folder\n"
                           "5. Unit tests that simulate a locked database\n6. Docstrings in English"}
    steps = []

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        steps.append(messages)

        async def stream():
            yield {"message": {"content": "Done."}, "done": True}
        return stream()

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}
    services.ollama.chat = chat
    services.ollama.chat_stream = chat_stream
    services.memory_planner.options_for = options_for
    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)

    async def emit(event):
        pass

    context = ToolContext(conversation_id="chat-long", model_name="m", services=services, emit=emit)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[FakeTool("read_file", "x")], coding=True,
                                           initial_analysis=False),
                     EphemeralTranscript(request, 32768), context, lambda: _prompt())
    run(loop.prepare_requirements(request))
    assert loop.requirements.source == "model" and len(asked) == 1
    model_name, messages, tools = asked[0]
    assert model_name == "m" and tools                                  # resident model, same tools: no swap, same prefix
    assert messages[0]["content"] == "You are a test agent." and messages[-1]["content"].startswith("[Requirements]")
    # The question was the first request of the turn: the note is fixed there, the checklist is appended after it
    assert loop._turn_note and loop._turn_note in messages[1]["content"]
    run(loop.run())
    assert steps[0][:len(messages) - 1] == messages[:-1]                 # step 1 extends the question's prefix
    checklist = steps[0][len(messages) - 1]["content"]
    assert checklist.startswith(R.NOTE_TITLE) and "6. Docstrings in English" in checklist


def test_a_command_stopped_at_the_time_limit_is_named_so():
    # live 2026-11-17 (chat 00000000): "pip install ... -> FAILED: error" in the handoff to the bigger model
    from engine.agents.strategy.attempts import _signature

    output = ("Exit code: -1\n--- output ---\nTimed out after 300 seconds: process terminated.\n"
              "[sandbox task, network on: stopped: time limit of the command reached]")
    assert _signature("run_shell", output) == "timed out after 300 s (time limit, not an error of the command)"
    assert _signature("run_shell", "Exit code: 1\nall fine") is None
