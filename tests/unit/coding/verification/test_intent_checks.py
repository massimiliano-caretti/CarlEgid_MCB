"""
Intent Contract, wave 2 (engine/coding/verification/intent_checks.py, loop_hooks.acceptance_first, review coordinator):
quoted commands as executable success checks (P6), input -> output examples as the first acceptance tests (P11),
measure first for performance goals (P10). Fake runners and models only (the multi-turn test uses the real sandbox
when bubblewrap works on this machine).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.coding.verification import intent_checks
from engine.coding.verification.intent_checks import (FAILED, NOT_RUN, PASSED, MEASURE_NOTE, CommandCheck,
                                                      output_matches, run_checks)


def run(coro):
    return asyncio.run(coro)


def make_context(services, tmp_path: Path, project: Path | None, **extra):
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    return SimpleNamespace(project_root=project, code_root=project or workspace, workspace=workspace, services=services,
                           conversation_id="chat-checks", computer_access=True, restricted=False, effort="normal",
                           **extra)


class Loop:
    """The parts of AgentLoop the checks read."""

    def __init__(self, intent=None, verification=None):
        self.intent = intent
        self.verification = verification
        self.tool_log, self.tool_outputs = [], []
        self.edit_log_indexes: set[int] = set()
        self.modified_files = []
        self.notes: list[str] = []
        self.requirements = None
        self.closed_by_system = False
        self.output_tokens, self.eval_seconds = 0, 0.0
        self.answers: list[str] = []
        self.runs = 0
        self.on_run = None

    def add_note(self, text):
        self.notes.append(text)

    async def run(self):
        self.runs += 1
        if self.on_run:
            self.on_run(self)
        return self.answers.pop(0) if self.answers else f"final {self.runs}"


def contract(commands, expected=None, **fields):
    return IntentContract(action="modify", commands=list(commands), expected_outputs=dict(expected or {}), **fields)


def fake_runner(results):
    """Runner returning (code, output, reason) per command, recording the calls."""
    calls = []

    async def runner(command, root, timeout_s):
        calls.append((command, Path(root), timeout_s))
        value = results[command] if isinstance(results, dict) else results(command)
        return value
    runner.calls = calls
    return runner


# --------------------------------------------------------------------------- #
# Expected output matching
# --------------------------------------------------------------------------- #

def test_expected_output_matching():
    assert output_matches("total: 6", "reading...\ntotal:   6\n")          # whitespace normalised
    assert not output_matches("total: 6", "total: 60")                      # not inside a longer number
    assert not output_matches("42", "result 142")
    assert not output_matches("42", "result 42.5")
    assert output_matches("42", "the answer is 42.")
    assert output_matches("OK", "all ok\n")                                 # a plain word: case-insensitive
    assert not output_matches("Total: 6", "total: 6")                       # not a plain word: case-sensitive
    assert output_matches("a+b (x)", "value a+b   (x) done")                # literal, regex characters escaped
    assert not output_matches("a.c", "abc")
    assert output_matches("", "anything")


# --------------------------------------------------------------------------- #
# P6: the checks
# --------------------------------------------------------------------------- #

def test_command_check_passes_fails_and_matches_expected_output(services, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    loop = Loop(contract(["python3 -m tool a.txt", "python3 -m tool b.txt", "make check"],
                         {"python3 -m tool a.txt": "total: 6", "python3 -m tool b.txt": "total: 6"}))
    runner = fake_runner({"python3 -m tool a.txt": (0, "total: 6\n", ""),
                          "python3 -m tool b.txt": (0, "total: 5\n", ""),
                          "make check": (2, "make: *** [check] Error 2", "")})
    checks = run(run_checks(loop, make_context(services, tmp_path, project), runner=runner))
    assert [c.status for c in checks] == [PASSED, FAILED, FAILED]
    assert all(call[1] == project.resolve() and call[2] == intent_checks.CHECK_TIMEOUT_S for call in runner.calls)
    assert "did not print `total: 6`" in str(checks[1].reason) and checks[1].blocking
    assert "exit code 2" in str(checks[2].reason)
    # Cached while the turn did nothing new; run again after a tool call
    assert run(run_checks(loop, make_context(services, tmp_path, project), runner=runner))[0].status == PASSED
    assert len(runner.calls) == 3
    loop.tool_log.append(("write_file", True))
    run(run_checks(loop, make_context(services, tmp_path, project), runner=runner))
    assert len(runner.calls) == 6
    # Card rows (requirement-like, numbered after the requirements), findings, fix lines, report lines
    rows = intent_checks.card_rows(checks, [{"id": 1}, {"id": 2}])
    assert [r["id"] for r in rows] == [3, 4, 5] and [r["status"] for r in rows] == ["met", "unmet", "unmet"]
    assert rows[0]["text"] == "Command `python3 -m tool a.txt` prints `total: 6`" and rows[2]["text"].endswith("runs successfully")
    assert rows[1]["evidence"]["key"].startswith("Command `{command}`")
    findings = intent_checks.findings_of(checks)
    assert len(findings) == 2 and all(f.blocking and f.source == "verification" for f in findings)
    lines = intent_checks.fix_lines(checks)
    assert len(lines) == 2 and "total: 5" in lines[0]
    assert len(intent_checks.report_lines(checks)) == 2


def test_timeout_is_not_a_pass_and_reported_not_run(services, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    loop = Loop(contract(["python3 -m server"]))
    runner = fake_runner({"python3 -m server": (-1, "Timed out after 60 seconds: process terminated.", "timeout")})
    [check] = run(run_checks(loop, make_context(services, tmp_path, project), runner=runner))
    # D10: killed by the time budget = "not run" (never "failed", never "passed"), not blocking, still reported
    assert check.status == NOT_RUN and check.timed_out and not check.blocking
    assert intent_checks.findings_of([check]) == [] and intent_checks.fix_lines([check]) == []
    assert check.row(1)["status"] == "unchecked"
    assert intent_checks.report_lines([check]) == [check.reason] and "did not finish" in str(check.reason)


def test_commands_not_run_destructive_network_no_project(services, tmp_path):
    project = tmp_path / "proj"
    (project / "build").mkdir(parents=True)
    (project / "build" / "out.o").write_text("x")
    runner = fake_runner(lambda command: (0, "ok", ""))
    loop = Loop(contract(["rm -rf build", "curl https://example.com/data.csv", "git push --force origin main"]))
    checks = run(run_checks(loop, make_context(services, tmp_path, project), runner=runner))
    assert [c.status for c in checks] == [NOT_RUN] * 3 and runner.calls == []
    assert "looks destructive" in str(checks[0].reason)
    assert "network" in str(checks[1].reason)
    assert all(not c.blocking for c in checks) and intent_checks.findings_of(checks) == []
    rows = intent_checks.card_rows(checks)
    assert [r["status"] for r in rows] == ["unchecked"] * 3          # "not checked", never "met"
    evidence = SimpleNamespace(skipped=[])
    intent_checks.annotate_evidence(evidence, checks)
    assert len(evidence.skipped) == 3 and evidence.skipped[0]["key"].startswith("Command `{command}` not run")
    # No project open
    loop = Loop(contract(["python3 -m tool"]))
    [check] = run(run_checks(loop, make_context(services, tmp_path, None), runner=runner))
    assert check.status == NOT_RUN and "no project is open" in str(check.reason) and runner.calls == []
    # Fast effort, no computer access
    for extra in ({"effort": "fast"}, {"computer_access": False}):
        context = make_context(services, tmp_path, project)
        for key, value in extra.items():
            setattr(context, key, value)
        [check] = run(run_checks(Loop(contract(["python3 -m tool"])), context, runner=runner))
        assert check.status == NOT_RUN and runner.calls == []


def test_no_contract_or_explanation_turn_runs_nothing(services, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    runner = fake_runner(lambda command: (0, "", ""))
    context = make_context(services, tmp_path, project)
    assert run(run_checks(Loop(None), context, runner=runner)) == []                  # intent_contract off
    assert run(run_checks(Loop(IntentContract(action="explain", read_only=True, commands=["python3 x.py"])), context,
                          runner=runner)) == []
    assert runner.calls == []


def test_no_sandbox_isolation_means_not_run(services, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    services.settings.agent.sandbox = "off"                     # the plan would not isolate: never run outside it
    loop = Loop(contract(["python3 -c 'print(1)'"]))
    [check] = run(run_checks(loop, make_context(services, tmp_path, project)))
    assert check.status == NOT_RUN and "no sandbox isolation" in str(check.reason)


@pytest.mark.skipif(not __import__("engine.sandbox.core", fromlist=["bwrap_works"]).bwrap_works(),
                    reason="bubblewrap not available")
def test_real_sandbox_run_with_network_off(services, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "tool.py").write_text("print('total:', 6)\n")
    command = "python3 tool.py"
    network = "python3 -c \"import socket; socket.create_connection(('1.1.1.1', 53), 3); print('online')\""
    loop = Loop(contract([command, network], {command: "total: 6", network: "online"}))
    checks = run(run_checks(loop, make_context(services, tmp_path, project)))
    assert checks[0].status == PASSED, checks[0].to_dict()
    assert checks[1].status != PASSED                          # network off in the sandbox


# --------------------------------------------------------------------------- #
# P6 in the review coordinator: the shared fix-round budget
# --------------------------------------------------------------------------- #

def review_context(services, tmp_path, project):
    context = make_context(services, tmp_path, project)
    context.services = SimpleNamespace(conversations=SimpleNamespace(list_messages=lambda cid: [],
                                                                     append_attachment=lambda *a: None),
                                       working_memory=SimpleNamespace(get=lambda cid: ""), settings=services.settings)
    return context


async def clean_verify(*args, **kwargs):
    return []


def test_failed_command_is_a_blocking_finding_in_the_shared_budget(services, tmp_path, monkeypatch):
    from engine.agents.review.coordinator import review_coding_turn

    project = tmp_path / "proj"
    project.mkdir()
    state = {"fixed": False}
    runner = fake_runner(lambda command: (0, "total: 6" if state["fixed"] else "total: 5", ""))
    monkeypatch.setattr(intent_checks, "sandbox_runner", lambda context: runner)
    events = []

    async def emit(event):
        events.append(event)

    loop = Loop(contract(["python3 -m tool data.txt"], {"python3 -m tool data.txt": "total: 6"}))
    loop.on_run = lambda lp: (state.__setitem__("fixed", True), lp.tool_log.append(("write_file", True)))
    outcome = run(review_coding_turn(loop, review_context(services, tmp_path, project), user_text="x", final_text="f",
                                     model_name="m", level="light", emit=emit, verify=clean_verify,
                                     diff_fn=lambda ctx: "+x"))
    assert outcome.rounds == 1 and loop.runs == 1
    assert "python3 -m tool data.txt" in loop.notes[0] and "total: 5" in loop.notes[0] and "round 1 of 1" in loop.notes[0]
    assert loop.notes[0].count("did not print") == 1               # the finding line is not repeated
    assert [c.status for c in intent_checks.checks_of(loop)] == [PASSED]
    assert outcome.findings and outcome.sent_to_fix

    # Budget already used by the verification gate inside the loop: no new round, the failure is reported
    state["fixed"] = False
    loop = Loop(contract(["python3 -m tool data.txt"], {"python3 -m tool data.txt": "total: 6"}))
    loop.verification = SimpleNamespace(fix_rounds=1, generation=1, evidence=None)
    outcome = run(review_coding_turn(loop, review_context(services, tmp_path, project), user_text="x", final_text="f",
                                     model_name="m", level="light", emit=emit, verify=clean_verify,
                                     diff_fn=lambda ctx: "+x"))
    assert loop.runs == 0 and outcome.rounds == 1
    assert [f.blocking for f in outcome.findings] == [True] and not outcome.sent_to_fix


def test_no_contract_leaves_the_review_unchanged(services, tmp_path, monkeypatch):
    from engine.agents.review.coordinator import review_coding_turn

    project = tmp_path / "proj"
    project.mkdir()

    def boom(context):
        raise AssertionError("no check without a contract")
    monkeypatch.setattr(intent_checks, "sandbox_runner", boom)

    async def emit(event):
        pass
    loop = Loop(None)
    outcome = run(review_coding_turn(loop, review_context(services, tmp_path, project), user_text="x", final_text="f",
                                     model_name="m", level="light", emit=emit, verify=clean_verify,
                                     diff_fn=lambda ctx: "+x"))
    assert outcome.rounds == 0 and outcome.findings == [] and loop.notes == []


# --------------------------------------------------------------------------- #
# P11 and P10: notes and the measurement line
# --------------------------------------------------------------------------- #

def session_for(level="standard"):
    return SimpleNamespace(level=level, generation=0)


def test_examples_are_listed_in_the_acceptance_note():
    from engine.coding.verification.acceptance import acceptance_note
    from engine.coding.verification.loop_hooks import acceptance_first

    intent = IntentContract(action="modify", examples=[{"input": 'slug("Hello World")', "output": '"hello-world"'},
                                                       {"input": 'slug(" A ")', "output": '"a"'},
                                                       {"input": 'slug("")', "output": "raises ValueError"}])
    session = session_for()
    loop = Loop(intent, session)
    loop.requirements = ["r"]
    assert acceptance_first(loop, "Add a slug function to text.py")
    [note] = loop.notes
    assert note.startswith(acceptance_note(None))                     # a fake session without a root: the generic folder
    assert '- slug("Hello World") -> "hello-world"' in note and '- slug(" A ") -> "a"' in note
    assert session.negative_examples == ['slug("")']                   # the negative example: red/green is lenient
    # Without examples (or without a contract): exactly the note of today
    for intent in (IntentContract(action="modify"), None):
        session = session_for()
        loop = Loop(intent, session)
        loop.requirements = ["r"]
        assert acceptance_first(loop, "Add a slug function to text.py") and loop.notes == [acceptance_note(None)]
        assert session.negative_examples == []


def test_measure_first_note_and_the_no_measurement_line():
    from engine.coding.verification.loop_hooks import acceptance_first, observe

    def fresh(level="light"):
        loop = Loop(IntentContract(action="modify", vague_terms=["faster"]), session_for(level))
        loop.verification.generation = 0
        loop.requirements = ["r"]
        return loop
    loop = fresh()
    acceptance_first(loop, "Make the sum in calc.py faster")
    assert loop.notes == [MEASURE_NOTE]                              # light: no acceptance note, the measure note
    acceptance_first(loop, "Make the sum in calc.py faster")
    assert loop.notes == [MEASURE_NOTE]                              # once per turn
    # Quality term only, or no contract: nothing
    for intent in (IntentContract(action="modify", vague_terms=["cleaner"]), None):
        other = Loop(intent, session_for("light"))
        other.requirements = ["r"]
        acceptance_first(other, "Make calc.py cleaner")
        assert other.notes == []
        assert intent_checks.measurement_lines(other) == []

    # Edits without measurements: the report line
    session = loop.verification
    session.generation = 2
    assert [str(line) for line in intent_checks.measurement_lines(loop)] == ["No before/after measurement was made"]

    # Measured before the first edit and after the last one (observe hook): no line
    loop = fresh()
    acceptance_first(loop, "Make the sum in calc.py faster")
    session = loop.verification
    session.evidence = None
    measured = {"name": "run_shell", "arguments": {"command": "python -m timeit -s 'import calc' 'calc.total(range(1000))'"}}
    result = SimpleNamespace(ok=True, output="Exit code: 0\n1000 loops")
    intent_checks.observe_measurement(session, measured, result)          # generation 0: before the first edit
    session.generation = 1
    assert intent_checks.measurement_lines(loop)                            # nothing after the edit yet
    intent_checks.observe_measurement(session, {"name": "run_tests", "arguments": {}}, result)
    assert intent_checks.measurement_lines(loop) == []
    # probe_function after the edit compares with the original: before and after at once
    loop = fresh()
    acceptance_first(loop, "Make the sum in calc.py faster")
    loop.verification.generation = 3
    intent_checks.observe_measurement(loop.verification, {"name": "probe_function", "arguments": {}}, result)
    assert intent_checks.measurement_lines(loop) == []
    # A plain shell command is not a measurement
    assert not intent_checks.is_measurement({"name": "run_shell", "arguments": {"command": "ls -la"}}, result)
    assert observe is not None


def test_check_dict_shapes():
    check = CommandCheck("python3 x.py", "1", PASSED, "ok", 0, "1\n")
    data = check.to_dict()
    assert data["status"] == PASSED and json.dumps(data)


# --------------------------------------------------------------------------- #
# MULTI-TURN: the model makes the quoted command print the expected text, a second turn works
# --------------------------------------------------------------------------- #

MODEL = "m-intent-checks"
WRONG = "import sys\n\n\ndef main(path):\n    lines = open(path).read().split()\n    print('total:', len(lines) - 1)\n\n\n" \
        "if __name__ == '__main__':\n    main(sys.argv[1])\n"
RIGHT = "import sys\n\n\ndef main(path):\n    numbers = [int(x) for x in open(path).read().split()]\n" \
        "    print('total:', sum(numbers))\n\n\nif __name__ == '__main__':\n    main(sys.argv[1])\n"


class ScriptedModel:
    """Fake Ollama: turn 1 writes a wrong tool.py, the fix round writes the right one; then plain answers."""

    def __init__(self):
        self.calls: list[list[dict]] = []
        self.state = "start"

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1].get("content") or "") if messages else ""
        users = [str(m.get("content") or "") for m in messages if m["role"] == "user"]
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: change tool.py."}, "done": True}
        elif self.state == "start" and any("total: 6" in u for u in users):
            self.state = "read"
            chunk = call("read_file", path="tool.py")
        elif self.state == "read" and messages[-1]["role"] == "tool":
            self.state = "wrote_wrong"
            chunk = call("write_file", path="tool.py", content=WRONG)
        elif self.state == "wrote_wrong" and messages[-1]["role"] == "tool":
            self.state = "claimed"
            chunk = {"message": {"content": "Done: tool.py prints the total."}, "done": True}
        elif self.state == "claimed" and any("[Automatic verification and independent review]" in u for u in users):
            self.state = "fixing"
            chunk = call("write_file", path="tool.py", content=RIGHT)
        elif self.state == "fixing" and messages[-1]["role"] == "tool":
            self.state = "fixed"
            chunk = {"message": {"content": "Fixed: tool.py now sums the numbers."}, "done": True}
        else:
            chunk = {"message": {"content": "I changed tool.py to sum the numbers."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def call(name, **arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, parameter_size="32B")
    fake = ScriptedModel()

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


@pytest.mark.skipif(not __import__("engine.sandbox.core", fromlist=["bwrap_works"]).bwrap_works(),
                    reason="bubblewrap not available")
def test_two_turns_the_quoted_command_is_checked_fixed_and_shown_in_the_card(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    project = tmp_path / "proj"
    project.mkdir()
    (project / "data.txt").write_text("1 2 3\n")
    (project / "tool.py").write_text("import sys\nprint('todo')\n")
    runner, fake = offline_runner(services)
    request = ("Please change the summary script tool.py of this small project so that running "
               "`python3 tool.py data.txt` prints `total: 6`, adding up every number written in the data file.")

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=request,
                                                                 model=MODEL, language="en", verification="light")))
        calls1 = list(fake.calls)
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                 message="What did you change?", model=MODEL,
                                                                 language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, events1, events2, calls1

    conversation, events1, events2, calls1 = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    assert fake.state == "fixed"
    assert (project / "tool.py").read_text() == RIGHT
    # The failed check went back to the model once, with the command, the expected text and the real output
    fix_notes = [str(m.get("content")) for messages in calls1 for m in messages
                 if m["role"] == "user" and "[Automatic verification and independent review]" in str(m.get("content"))]
    assert fix_notes and "python3 tool.py data.txt" in fix_notes[0] and "total: 6" in fix_notes[0]
    assert "total: 2" in fix_notes[0]                                    # the output of the wrong version
    # The card of turn 1: a requirement-like row met after the fix, the failed finding sent to fix
    cards = [e["file"] for e in events1 if e["type"] == "attachment" and (e.get("file") or {}).get("kind") == "verification"]
    assert cards, [e["type"] for e in events1]
    card = cards[-1]
    rows = [r for r in card["requirements"] if r.get("kind") == "command"]
    assert rows and rows[0]["status"] == "met" and "python3 tool.py data.txt" in rows[0]["text"]
    assert any(f["category"] == "command_check" and f["sent_to_fix"] for f in card["findings"])
    # Stored with the answer: the reloaded chat shows it
    messages = services.conversations.list_messages(conversation["id"])
    stored = [a for m in messages if m["role"] == "assistant" for a in (m.get("attachments") or [])
              if isinstance(a, dict) and a.get("kind") == "verification"]
    assert stored
