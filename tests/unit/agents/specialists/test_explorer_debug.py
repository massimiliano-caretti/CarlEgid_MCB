"""
Context-isolated explorer (explore tool, specialist_runner.run_explorer) and structured debugging mode
(agents/debug_mode.py, tools/debug_tools.py).

  - the explorer returns a capped conclusion, its tool results never reach the main transcript, and its reads
    do not satisfy "read before edit" for the main agent
  - multi-turn conversations through chat_runner with a fake model: explore in turn 1, edit in turn 2; a debugging
    turn (todo cards, notes, leftover DEBUG line) followed by a second turn
  - debug protocol stages, leftover-instrumentation detection on a synthetic diff, bug-task detection
  - git bisect helper on a tiny repository created in a temporary folder
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.modes import debug_mode as dm
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.specialists.specialist_runner import EXPLORER_MAX_TOKENS, compact_conclusion, run_explorer
from engine.llm.context.context_builder import estimate_text_tokens
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolContext, ToolResult

MODEL = "m-test"
EXPLORER_MARK = "code EXPLORER"


# --------------------------------------------------------------------------- #
# Fake model and offline services
# --------------------------------------------------------------------------- #

def text_chunk(text):
    return [{"message": {"content": text}, "done": True}]


def call_chunk(name, arguments, content=""):
    return [{"message": {"content": content, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
             "done": True}]


class RoutedModel:
    """Fake chat_stream: the explorer (recognised by its system prompt) and the main agent have separate scripts."""

    def __init__(self, main, explorer=()):
        self.main, self.explorer = list(main), list(explorer)
        self.main_calls: list[list[dict]] = []
        self.explorer_calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        is_explorer = EXPLORER_MARK in str(messages[0].get("content") or "")
        (self.explorer_calls if is_explorer else self.main_calls).append(messages)
        queue = self.explorer if is_explorer else self.main
        script = queue.pop(0) if queue else text_chunk("Done.")

        async def stream():
            for chunk in script:
                yield chunk
        return stream()


def offline(services, tools, main, explorer=()):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    routed = RoutedModel(main, explorer)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def chat(*args, **kwargs):
        return {"content": ""}

    async def allow(*args, **kwargs):
        return True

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
    services.ollama.chat_stream = routed
    services.ollama.chat = chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    return routed


async def drain(stream):
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


def request(conversation_id, text, effort="fast"):
    return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, effort=effort, language="en")


def tool_context(services, conversation_id, events=None):
    async def emit(event):
        if events is not None:
            events.append(event)
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit)


LONG_SNIPPET = "\n".join(f"    line {n} of a very long dump that must never reach the main context" for n in range(200))
EXPLORER_ANSWER = (
    "## Answer\nThe greeting is built by greet() in greet.py and nowhere else.\n"
    "## References\n- greet.py:2 - greet() returns the greeting\n"
    f"## Snippets\ngreet.py:1-200\n```python\n{LONG_SNIPPET}\n```\n"
    f"```python\n{LONG_SNIPPET}\n```\n"
    "## Open questions\n- none"
)


# --------------------------------------------------------------------------- #
# Explorer
# --------------------------------------------------------------------------- #

def test_compact_conclusion_is_capped_and_keeps_answer_and_references():
    assert estimate_text_tokens(EXPLORER_ANSWER) > EXPLORER_MAX_TOKENS
    compact = compact_conclusion(EXPLORER_ANSWER)
    assert estimate_text_tokens(compact) <= EXPLORER_MAX_TOKENS
    assert "greet.py:2" in compact and "## Answer" in compact and "## Open questions" in compact
    assert "line 150" not in compact                          # snippets shortened to a few lines
    # A short conclusion is left as it is; an unstructured huge one is cut
    assert compact_conclusion("## Answer\nshort") == "## Answer\nshort"
    huge = compact_conclusion("x " * 20000, max_tokens=300)
    assert estimate_text_tokens(huge) <= 300 and "cut" in huge


def test_explorer_reads_do_not_count_and_transcript_stays_clean(services):
    conversation = services.conversations.create_conversation()
    cid = conversation["id"]
    context = tool_context(services, cid)
    (context.workspace / "greet.py").write_text('def greet(name):\n    return f"Hello, {name}!"\n', encoding="utf-8")
    routed = offline(services, [], [], [call_chunk("read_file", {"path": "greet.py"}), text_chunk(EXPLORER_ANSWER)])

    result = asyncio.run(run_explorer("Where is the greeting built?", context, thoroughness="quick"))
    assert estimate_text_tokens(result.conclusion) <= EXPLORER_MAX_TOKENS
    assert "greet.py:2" in result.conclusion and result.steps == 2
    # the explorer did read it (its second request carries the file's text)...
    assert any("Hello, {name}!" in str(m.get("content")) for m in routed.explorer_calls[1] if m.get("role") == "tool")
    problem = services.file_reads.problem_before_edit(cid, context.workspace / "greet.py")
    assert problem and "read the file first" in problem                    # ...but the main agent did not
    assert services.conversations.list_messages(cid) == []                  # nothing in the main transcript
    assert len(routed.explorer_calls) == 2 and not routed.main_calls


def test_explorer_budget_exhausted_writes_a_conclusion(services):
    cid = services.conversations.create_conversation()["id"]
    context = tool_context(services, cid)
    (context.workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    offline(services, [], [], [call_chunk("read_file", {"path": "a.py", "start_line": n}) for n in range(1, 30)])
    asked = []

    async def chat(model, messages, tools=None, think=None, options=None):
        asked.append(messages[-1]["content"])
        return {"content": "## Answer\nx is defined in a.py:1\n## References\n- a.py:1 - x"}
    services.ollama.chat = chat
    result = asyncio.run(run_explorer("Where is x defined?", context, thoroughness="quick"))
    assert result.steps == 6                                             # quick budget
    assert asked and "budget is over" in asked[0]
    assert "a.py:1" in result.conclusion


def test_explorer_has_only_read_only_tools_and_cannot_write(services):
    from engine.agents.specialists.specialists import EXPLORER, EXPLORER_TOOLS

    tools = services.tools.select(list(EXPLORER_TOOLS))
    assert tools and all(tool.read_only for tool in tools)
    assert not {"write_file", "edit_file", "run_shell", "run_python"} & set(EXPLORER.tool_names)
    explore = services.tools.get("explore")
    assert explore is not None and explore.read_only
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS
    assert "explore" in CODING_TOOLS


def test_multi_turn_explore_then_edit_through_chat_runner(services):
    cid = services.conversations.create_conversation()["id"]
    workspace = tool_context(services, cid).workspace
    target = workspace / "greet.py"
    target.write_text('def greet(name):\n    return f"Hello, {name}!"\n', encoding="utf-8")
    tools = [services.tools.get(name) for name in ("read_file", "edit_file", "explore")]
    routed = offline(
        services, tools,
        main=[
            # turn 1: a broad question goes to the explorer
            call_chunk("explore", {"question": "Where is the greeting handled across the codebase?",
                                   "thoroughness": "quick"}),
            text_chunk("The greeting is built in greet.py:2."),
            # turn 2: a guess without reading first is refused (explorer reads do not count)
            call_chunk("edit_file", {"path": "greet.py", "old_text": "Hello there", "new_text": "Ciao"}),
            call_chunk("read_file", {"path": "greet.py"}),
            call_chunk("edit_file", {"path": "greet.py", "old_text": "Hello", "new_text": "Ciao"}),
            text_chunk("Done: greet.py now says Ciao."),
        ],
        explorer=[call_chunk("read_file", {"path": "greet.py"}), text_chunk(EXPLORER_ANSWER)],
    )
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(request(cid, "Where is the greeting handled in greet.py?")))
        await asyncio.sleep(0)
        second = await drain(runner.stream_turn(request(cid, "Change the greeting in greet.py to Ciao")))
        await asyncio.sleep(0)
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"

    # Turn 1: the explorer worked (its tool events are visible, labelled), the main agent got only the conclusion
    explore_results = [e for e in first if e["type"] == "tool_result" and e.get("name") == "explore"]
    assert len(explore_results) == 1 and explore_results[0]["ok"]
    assert estimate_text_tokens(explore_results[0]["output"]) <= EXPLORER_MAX_TOKENS + 50
    assert [e for e in first if e["type"] == "tool_result" and e.get("agent") == "explorer"]
    stored = services.conversations.list_messages(cid)
    tool_messages = [m for m in stored if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_messages][:1] == ["explore"]
    assert not any("line 150 of a very long dump" in (m["content"] or "") for m in stored)

    # Turn 2: the history (with the explore result) is converted, the first edit is refused, the second works
    turn2_first_call = routed.main_calls[2]
    flattened = json.dumps(turn2_first_call)
    assert "greet.py:2" in flattened and "line 150 of a very long dump" not in flattened
    edit_results = [e for e in second if e["type"] == "tool_result" and e.get("name") == "edit_file"]
    assert not edit_results[0]["ok"] and "read the file first" in edit_results[0]["output"]
    assert edit_results[1]["ok"]
    assert "Ciao" in target.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Debugging protocol
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    ("Fix the bug in parser.py", True),
    ("pytest fails on test_login", True),
    ("Traceback (most recent call last):\n  File \"a.py\", line 3, in <module>\nKeyError: 'x'", True),
    ("il programma non funziona quando apro un file", True),
    ("Add error handling to load()", False),
    ("Add a test that fails when x is None", False),
    ("Write a function that sums a list", False),
    ("Rename foo to bar in utils.py", False),
])
def test_bug_task_detection(text, expected):
    assert dm.is_bug_task(text) is expected


def test_protocol_stages_progression():
    protocol = dm.DebugProtocol()
    assert protocol.observe_run("run_python", "x", False, "boom") == []          # inactive: nothing happens
    assert protocol.activate("add() is wrong")
    assert protocol.stage == dm.REPRODUCE
    # Editing before reproducing: one warning note
    # (a) reproduce
    notes = protocol.observe_run("run_python", "run_python: repro.py", False,
                                 "Traceback (most recent call last):\nAssertionError: 3 != -1")
    assert protocol.stage == dm.HYPOTHESIZE and "AssertionError" in protocol.failure and "AssertionError" in notes[0]
    # (b) hypotheses written as a list in the text
    notes = protocol.observe_text("Possible causes:\n1. add() subtracts instead of adding\n2. the arguments are swapped")
    assert protocol.stage == dm.INSTRUMENT and len(protocol.hypotheses) == 2 and notes
    # (c) instrumentation: a print added in the instrument stage is recorded
    assert protocol.observe_edit("calc.py", ["print(a, b)"], scratch=False) == []
    assert protocol.stage == dm.INSTRUMENT and protocol.instrumentation == {"calc.py": {"print(a, b)"}}
    protocol.observe_edit("scripts/probe.py", ["print('probe')"], scratch=True)
    assert protocol.stage == dm.INSTRUMENT
    # (d) the fix
    notes = protocol.observe_edit("calc.py", ["return a + b"], scratch=False)
    assert protocol.stage == dm.VERIFY and "calc.py" in protocol.fixed_files and "VERIFY" in notes[0]
    # (e) verify: still failing first, then passing
    notes = protocol.observe_run("run_python", "x", False, "AssertionError")
    assert protocol.stage == dm.VERIFY and "still fails" in notes[0] and not protocol.verified
    notes = protocol.observe_run("run_python", "x", True, "Exit code: 0\nok")
    assert protocol.verified and protocol.stage == dm.CLEANUP and "CLEANUP" in notes[0]
    # (f) cleanup: the leftover print is flagged once, then the turn may end
    diff = "+++ b/calc.py\n@@ -1,2 +1,3 @@\n def add(a, b):\n+    print(a, b)\n+    return a + b\n"
    note = protocol.end_check(diff)
    assert note and "calc.py:2: print(a, b)" in note
    clean = "+++ b/calc.py\n@@ -2 +2 @@\n+    return a + b\n"
    assert protocol.end_check(clean) is None and protocol.stage == dm.DONE
    items = protocol.todo_items()
    assert [item.id for item in items] == [f"debug-{n}" for n in range(1, 7)]
    assert all(item.status == "done" for item in items)


def test_unverified_fix_and_edit_before_reproduce_notes():
    protocol = dm.DebugProtocol()
    protocol.activate()
    notes = protocol.observe_edit("calc.py", ["return a + b"], scratch=False)
    assert any("before reproducing" in note for note in notes)
    protocol.failure = "AssertionError"                       # failure known (reported), fix not verified
    assert "VERIFY before finishing" in protocol.end_check("")
    assert protocol.end_check("") is None                      # once
    skipped = [item.status for item in protocol.todo_items()]
    assert skipped[2] == "done" or skipped[2] == "cancelled"


def test_leftover_instrumentation_on_a_synthetic_diff():
    diff = "\n".join([
        "diff --git a/app/core.py b/app/core.py",
        "--- a/app/core.py",
        "+++ b/app/core.py",
        "@@ -10,3 +10,7 @@ def load(path):",
        "     rows = read(path)",
        "+    print(f\"{rows=}\")",
        "+    logger.debug('rows %s', rows)  # DEBUG",
        "+    breakpoint()",
        "+    print('Loaded', len(rows), 'rows')",
        "     return rows",
        "--- a/web/app.js",
        "+++ b/web/app.js",
        "@@ -1 +1,2 @@",
        "+console.log(state) // DEBUG",
        " render(state)",
        "--- a/tests/test_core.py",
        "+++ b/tests/test_core.py",
        "@@ -5,0 +5,2 @@",
        "+import pdb",
        "+def test_ok(): assert load('x')",
    ])
    found = dm.find_leftover_instrumentation(diff)
    described = [item.describe() for item in found]
    assert 'app/core.py:11: print(f"{rows=}")' in described
    assert "app/core.py:12: logger.debug('rows %s', rows)  # DEBUG" in described
    assert "app/core.py:13: breakpoint()" in described
    assert "web/app.js:1: console.log(state) // DEBUG" in described
    assert "tests/test_core.py:5: import pdb" in described
    # A plain user-facing print is not flagged unless it was recorded as instrumentation
    assert not any("Loaded" in text for text in described)
    recorded = dm.find_leftover_instrumentation(diff, {"print('Loaded', len(rows), 'rows')"})
    assert any("Loaded" in item.text and item.line == 14 for item in recorded)
    assert dm.find_leftover_instrumentation("+++ b/x.py\n@@ -1 +1 @@\n+return 1\n") == []


def test_debug_stage_in_activity_line_and_todo_card():
    from engine.agents.runs import activity
    from engine.agents.runs.activity import ActivityTracker
    from engine.agents.review.todos import TODO_STORE, TodoItem

    sent = []
    tracker = ActivityTracker(sent.append)
    tracker.activate()
    activity.install(tracker)
    try:
        TODO_STORE.update("chat-debug-card", [TodoItem("1", "model's own item", "pending")])
        TODO_STORE.board("chat-debug-card").updated_in_turn = False
        session = dm.DebugSession(dm.DebugProtocol(), "chat-debug-card")
        loop = SimpleNamespace(notes=[], add_note=lambda text: loop.notes.append(text))
        assert dm.activate(loop, session, "bug")
        assert loop.notes == [dm.PROTOCOL_NOTE]
        assert tracker.phase == dm.ACTIVITY_PHASE and "1/6" in tracker.detail
        assert tracker.progress == {"done": 1, "total": 6}
        card = dm.todos_card_for(session)
        assert card["kind"] == "todos"
        ids = [item["id"] for item in card["items"]]
        assert ids[0] == "1" and ids[1:] == [f"debug-{n}" for n in range(1, 7)]   # the model's item is kept
        assert card["items"][1]["status"] == "in_progress"
        assert TODO_STORE.board("chat-debug-card").updated_in_turn is False      # no end-of-turn reminder
    finally:
        activity.install(None)
        TODO_STORE.forget("chat-debug-card")


class FakeRun(Tool):
    """Stands in for run_python: fails while calc.py subtracts, passes once it adds."""
    name = "run_python"
    group = "code"
    input_schema = {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}

    def __init__(self, target: Path):
        self.target = target

    async def run(self, arguments, context):
        if "a - b" in self.target.read_text(encoding="utf-8"):
            return ToolResult("Exit code: 1\nTraceback (most recent call last):\nAssertionError: add(2, 1) == 1, expected 3",
                              ok=False)
        return ToolResult("Exit code: 0\nok", ok=True)


def test_multi_turn_debugging_turn_through_chat_runner(services, monkeypatch):
    from engine.agents.chat import turn_phases

    monkeypatch.setattr(turn_phases.loop_run, "FAST_MAX_STEPS", 20)       # the scripted debugging turn needs 10 steps
    cid = services.conversations.create_conversation()["id"]
    workspace = tool_context(services, cid).workspace
    target = workspace / "calc.py"
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    tools = [services.tools.get("start_debugging"), FakeRun(target), services.tools.get("read_file"),
             services.tools.get("edit_file")]
    routed = offline(services, tools, main=[
        call_chunk("start_debugging", {"symptom": "add() returns a wrong result"}),
        call_chunk("run_python", {"code": "from calc import add; assert add(2, 1) == 3"}),
        call_chunk("read_file", {"path": "calc.py"},
                   content="Hypotheses:\n1. add() subtracts instead of adding\n2. the arguments are swapped by the caller"),
        call_chunk("edit_file", {"path": "calc.py", "old_text": "    return a - b",
                                 "new_text": "    print(a, b)  # DEBUG\n    return a - b"}),
        call_chunk("edit_file", {"path": "calc.py", "old_text": "    return a - b", "new_text": "    return a + b"}),
        call_chunk("run_python", {"code": "from calc import add; assert add(2, 1) == 3"}),
        text_chunk("Fixed: add() now adds."),                                  # leftover DEBUG line -> note
        call_chunk("edit_file", {"path": "calc.py", "old_text": "    print(a, b)  # DEBUG\n    return a + b",
                                 "new_text": "    return a + b"}),
        text_chunk("Fixed: add() now adds, and the probe is removed."),
        # turn 2
        text_chunk("It subtracted instead of adding."),
    ])
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(request(cid, "add() in calc.py returns the wrong result: fix the bug")))
        await asyncio.sleep(0)
        first_session = getattr(services, dm.REGISTRY_ATTRIBUTE)[cid]
        second = await drain(runner.stream_turn(request(cid, "Thanks. In one sentence, what was the cause?")))
        await asyncio.sleep(0)
        return first, second, first_session

    first, second, first_session = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"
    assert target.read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"

    protocol = first_session.protocol
    assert protocol.stage == dm.DONE and protocol.verified
    assert "AssertionError" in protocol.failure and len(protocol.hypotheses) == 2
    assert protocol.instrumentation and protocol.gate_rounds == 1
    sent_notes = json.dumps(routed.main_calls)
    assert "Debugging: stage 2/6 HYPOTHESES" in sent_notes and "CLEANUP before finishing" in sent_notes

    # Todo cards are stored with the tool results and do not break the next turn's history
    stored = services.conversations.list_messages(cid)
    cards = [a for m in stored for a in (m.get("attachments") or []) if a.get("kind") == "todos"]
    assert cards and any(item["id"].startswith("debug-") for item in cards[-1]["items"])
    assert "It subtracted" in stored[-1]["content"]
    turn2_messages = routed.main_calls[-1]

    assert any("start_debugging" in json.dumps(m) for m in turn2_messages)
    # Turn 2 is not a bug task: the protocol of the new turn is inactive
    assert getattr(services, dm.REGISTRY_ATTRIBUTE)[cid].protocol.active is False


# --------------------------------------------------------------------------- #
# git bisect
# --------------------------------------------------------------------------- #

def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def test_bisect_finds_the_first_bad_commit_without_touching_the_repo(tmp_path):
    from engine.tools.code.debugging import run_bisect

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    shas = []
    for number in range(1, 9):
        (repo / "value.txt").write_text("bad\n" if number >= 5 else "good\n", encoding="utf-8")
        (repo / "n.txt").write_text(str(number), encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"commit {number}")
        shas.append(git(repo, "rev-parse", "HEAD"))
    (repo / "uncommitted.txt").write_text("user work in progress", encoding="utf-8")
    head_before = git(repo, "rev-parse", "HEAD")

    result = asyncio.run(run_bisect(repo, shas[0], "HEAD", "grep -q good value.txt", step_timeout_s=30))
    assert result.ok, result.error
    assert result.first_bad == shas[4]
    assert "commit 5" in result.summary
    assert 1 <= len(result.steps) <= 6
    assert "First bad commit" in result.describe()
    # The user's repository is untouched: same HEAD, uncommitted file intact, no worktree or bisect left behind
    assert git(repo, "rev-parse", "HEAD") == head_before
    assert (repo / "uncommitted.txt").read_text(encoding="utf-8") == "user work in progress"
    assert len(git(repo, "worktree", "list").splitlines()) == 1
    assert not (repo / ".git" / "BISECT_LOG").exists()

    # Bad inputs are refused without running anything
    assert not asyncio.run(run_bisect(repo, "HEAD", shas[0], "true")).ok           # good is not an ancestor
    assert not asyncio.run(run_bisect(repo, "nope;rm", "HEAD", "true")).ok
    assert not asyncio.run(run_bisect(tmp_path, "HEAD~1", "HEAD", "true")).ok      # not a repository


def test_parallel_explorers_through_delegate_parallel(services):
    from engine.tools.orchestration.delegation import DelegateParallelTool

    cid = services.conversations.create_conversation()["id"]
    context = tool_context(services, cid)
    (context.workspace / "greet.py").write_text('def greet(name):\n    return f"Hello, {name}!"\n', encoding="utf-8")
    offline(services, [], [], [call_chunk("read_file", {"path": "greet.py"}), text_chunk(EXPLORER_ANSWER),
                               call_chunk("read_file", {"path": "greet.py"}), text_chunk(EXPLORER_ANSWER)])
    tool = DelegateParallelTool()
    # Not offered any more (D49), still run by name: the explore tool's agent
    assert "explorer" not in tool.input_schema["properties"]["tasks"]["items"]["properties"]["agent"]["description"]
    result = asyncio.run(tool.run({"tasks": [{"agent": "explorer", "task": "Where is greet defined?"},
                                             {"agent": "explorer", "task": "Who calls greet?"}]}, context))
    assert result.ok and result.output.count("## Answer") == 2
    assert "line 150 of a very long dump" not in result.output                # each conclusion is capped
    assert services.file_reads.problem_before_edit(cid, context.workspace / "greet.py")


def test_writing_the_failing_test_is_not_a_fix():
    protocol = dm.DebugProtocol()
    protocol.activate()
    assert protocol.observe_edit("tests/test_calc.py", ["def test_add():", "assert add(2, 1) == 3"], scratch=False) == []
    assert protocol.stage == dm.REPRODUCE and not protocol.fixed_files


def test_the_explorer_is_told_the_project_root():
    """G18: v2 task 03 listed the chat folder until the 12-step limit: nothing told it where the code was."""
    from pathlib import Path

    from engine.agents.specialists.specialist_runner import explorer_task

    root = Path("/tmp/project")
    assert f"Project root: {root}" in explorer_task("where is X?", project_root=root)
    assert "Project root" not in explorer_task("where is X?")


def test_a_small_project_gets_its_outline_with_no_model(services, tmp_path):
    """G16: v2 spent 46-65 s per explore on 5-file projects; thorough still asks the explorer."""
    import asyncio

    from engine.tools.orchestration import explore
    from tests.unit.tools.files.test_coding_tools import make_context

    project = tmp_path / "proj"
    project.mkdir()
    (project / "calc.py").write_text("def somma(a, b):\n    return a + b\n")
    context = make_context(services, project_root=project)
    overview = asyncio.run(explore._small_project_overview(context))
    assert "Small project (1 source files)" in overview and "calc.py" in overview and "somma" in overview
    for index in range(explore.SMALL_PROJECT_FILES):
        (project / f"m{index}.py").write_text("x = 1\n")
    assert asyncio.run(explore._small_project_overview(context)) == ""
    assert asyncio.run(explore._small_project_overview(make_context(services))) == ""
