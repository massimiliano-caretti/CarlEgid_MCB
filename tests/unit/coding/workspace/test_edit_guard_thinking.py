"""
Edit-time syntax guard (engine/coding/workspace/edit_guard.py) on edit_file / multi_edit / write_file / refactor, and adaptive
thinking per step (engine/agents/loop/adaptive_thinking.py) in the agent loop, with a multi-turn chat through the real
ChatRunner: the first edit of the fake model breaks the syntax (refused, nothing written), the second fixes it, and a
second turn continues on the same prefix.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from pathlib import Path

import pytest

from engine.agents.loop import adaptive_thinking as at
from engine.coding.workspace import edit_guard
from engine.coding.workspace.edit_guard import available_grammars, check_edit, check_syntax, numbered_snippet


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def read(context, path: Path):
    from engine.tools.files.files import ReadFileTool
    result = run(ReadFileTool(), {"path": str(path)}, context)
    assert result.ok, result.output


GOOD_PY = "def total(items):\n    result = 0\n    for item in items:\n        result += item\n    return result\n"


# --------------------------------------------------------------------------- #
# The guard itself
# --------------------------------------------------------------------------- #

def test_python_syntax_error_rejected_with_numbered_snippet():
    broken = GOOD_PY.replace("for item in items:", "for item in items")
    message = check_edit("calc.py", GOOD_PY, broken)
    assert message is not None
    assert "Syntax error introduced in calc.py (python): line 3" in message
    assert ">> 3      for item in items" in message           # the marked line of the would-be file
    assert "   1  def total(items):" in message and "   5      return result" in message
    assert message.rstrip().endswith("The edit was not applied; fix it and try again.")
    assert check_edit("calc.py", GOOD_PY, GOOD_PY.replace("result += item", "result += item * 2")) is None


def test_snippet_shows_five_lines_around_the_error():
    text = "\n".join(f"line{n}" for n in range(1, 31))
    snippet = numbered_snippet(text, 15).splitlines()
    assert len(snippet) == 11 and snippet[0].strip().startswith("10") and snippet[-1].strip().startswith("20")
    assert snippet[5].startswith(">> 15")


def test_pre_broken_file_still_editable_when_not_worsened():
    pre_broken = "def f(:\n    return 1\n\nVALUE = 1\n"
    assert check_edit("old.py", pre_broken, pre_broken.replace("VALUE = 1", "VALUE = 2")) is None
    # fixing it is of course fine
    assert check_edit("old.py", pre_broken, pre_broken.replace("def f(:", "def f():")) is None
    # a JSON file with one error keeps being editable elsewhere, a second error is refused
    pre = '{\n  "a": 1,\n  "b": [1, 2\n}\n'
    assert check_edit("data.json", pre, pre.replace('"a": 1', '"a": 3')) is None


def test_python_feature_version_of_the_project():
    match = "match command:\n    case 'go':\n        pass\n"
    assert check_edit("app.py", "x = 1\n", match, python_version=(3, 12)) is None
    message = check_edit("app.py", "x = 1\n", match, python_version=(3, 8))
    assert message and "not valid in Python 3.8" in message


@pytest.mark.parametrize("name,before,after", [
    ("conf.json", '{"a": 1}\n', '{"a": 1,, "b": 2}\n'),
    ("conf.json", '{"a": 1}\n', '{"a": 1,}\n'),
    ("conf.yaml", "a: 1\nb: [1, 2]\n", "a: 1\nb: [1, 2\nc: 3\n"),
    ("conf.toml", 'name = "x"\n', 'name = "x\n'),
])
def test_data_formats_rejected(name, before, after):
    message = check_edit(name, before, after)
    assert message and "Syntax error introduced" in message and "not applied" in message


def test_data_formats_accepted():
    assert check_edit("conf.json", '{"a": 1}', '{"a": 2, "b": [1, 2]}') is None
    assert check_edit("tsconfig.json", None, '{\n  // comments are fine here\n  "strict": true,\n}\n') is None
    assert check_edit("conf.yaml", "a: 1\n", "a: 2\nb: !Ref Other\n") is None        # custom tags: not syntax
    assert check_edit("chart/templates/x.yaml", None, "a: {{ .Values.x }\n") is None   # templates are not judged
    assert check_edit("pyproject.toml", "[a]\nb = 1\n", "[a]\nb = 2\nc = [1, 2]\n") is None


def _needs_grammar(language):
    if language not in available_grammars():
        pytest.skip(f"tree-sitter grammar {language} not on this machine")


def test_javascript_via_tree_sitter():
    _needs_grammar("javascript")
    before = "export function add(a, b) {\n  return a + b;\n}\n"
    message = check_edit("math.js", before, before.replace("return a + b;", "return a + ;"))
    assert message and "(tree-sitter javascript)" in message and ">> 2" in message
    assert check_edit("math.js", before, before.replace("a + b", "a - b")) is None
    assert check_edit("view.jsx", None, "const v = <div className=\"x\">{items.map(i => <b>{i}</b>)}</div>;\n") is None


@pytest.mark.parametrize("language,name,before,broken", [
    ("go", "main.go", "package main\n\nfunc main() {\n\tprintln(1)\n}\n", "package main\n\nfunc main() {\n\tprintln(1\n}\n"),
    ("c", "main.c", "int main(void) {\n  return 0;\n}\n", "int main(void) {\n  return 0;\n"),
    ("rust", "main.rs", "fn main() {\n    let x = 1;\n}\n", "fn main() {\n    let x = ;\n}\n"),
])
def test_compiled_languages_via_tree_sitter(language, name, before, broken):
    _needs_grammar(language)
    message = check_edit(name, before, broken)
    assert message and f"tree-sitter {language}" in message
    assert check_edit(name, before, before) is None


def test_unknown_language_passes_silently():
    assert check_syntax("notes.xyz", "(((") is None
    assert check_edit("notes.xyz", "ok", "(((") is None
    assert check_edit("README.md", "# a\n", "# a\n```python\ndef (:\n") is None


def test_empty_content_is_never_a_syntax_error():
    assert check_edit("new.py", None, "") is None and check_edit("new.json", None, "  \n") is None


def test_large_python_file_is_fast():
    body = "".join(f"def f{i}(a, b):\n    '''doc'''\n    if a > b:\n        return a + b * {i}\n"
                   f"    return [x for x in range(a)]\n\n" for i in range(12000))
    big = body[:body.rfind("\n\ndef", 0, 1_000_000) + 1]
    assert 900_000 < len(big) <= 1_000_000
    check_edit("big.py", big, big + "x = 1\n")                  # warm-up (grammar load)
    # Relative to a plain ast.parse of the same content on this machine right now, so a loaded machine
    # does not fail the test: the guard must stay well below parsing with ast (it uses tree-sitter first)
    import ast
    started = time.perf_counter()
    ast.parse(big)
    plain_ast = time.perf_counter() - started
    started = time.perf_counter()
    assert check_edit("big.py", big, big + "x = 1\n") is None
    assert time.perf_counter() - started < max(0.2, 1.2 * plain_ast)
    assert "never closed" in check_edit("big.py", big, big + "x = (\n")


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_edit_file_refused_nothing_written(services, tmp_path):
    from engine.tools.files.edit import EditFileTool

    path = tmp_path / "calc.py"
    path.write_text(GOOD_PY, encoding="utf-8")
    context = make_context(services, tmp_path)
    read(context, path)
    result = run(EditFileTool(), {"path": str(path), "old_text": "for item in items:", "new_text": "for item in items"},
                 context)
    assert not result.ok and "not applied" in result.output and ">> 3" in result.output
    assert path.read_text(encoding="utf-8") == GOOD_PY
    # the version registry is untouched: the next (good) edit goes through without re-reading
    result = run(EditFileTool(), {"path": str(path), "old_text": "result += item", "new_text": "result += 2 * item"},
                 context)
    assert result.ok, result.output
    assert "2 * item" in path.read_text(encoding="utf-8")


def test_guard_can_be_disabled(services, tmp_path):
    from engine.tools.files.edit import EditFileTool

    services.settings.agent.edit_syntax_guard = False
    path = tmp_path / "calc.py"
    path.write_text(GOOD_PY, encoding="utf-8")
    context = make_context(services, tmp_path)
    read(context, path)
    result = run(EditFileTool(), {"path": str(path), "old_text": "for item in items:", "new_text": "for item in items"},
                 context)
    assert result.ok


def test_upto_edit_is_guarded_too(services, tmp_path):
    from engine.tools.files.edit import EditFileTool

    path = tmp_path / "calc.py"
    path.write_text(GOOD_PY, encoding="utf-8")
    context = make_context(services, tmp_path)
    read(context, path)
    result = run(EditFileTool(), {"path": str(path), "old_text": "    for item in items:[upto]        result += item\n",
                                  "new_text": "    for item in items:\n"}, context)
    assert not result.ok and "Syntax error introduced" in result.output
    assert path.read_text(encoding="utf-8") == GOOD_PY


def test_multi_edit_all_or_nothing_on_rejection(services, tmp_path):
    from engine.tools.files.edit import MultiEditTool

    path = tmp_path / "calc.py"
    path.write_text(GOOD_PY, encoding="utf-8")
    context = make_context(services, tmp_path)
    read(context, path)
    result = run(MultiEditTool(), {"path": str(path), "edits": [
        {"old_text": "def total(items):", "new_text": "def grand_total(items):"},       # fine alone
        {"old_text": "return result", "new_text": "return result +"},                   # breaks the file
    ]}, context)
    assert not result.ok and "not applied" in result.output
    assert path.read_text(encoding="utf-8") == GOOD_PY
    result = run(MultiEditTool(), {"path": str(path), "edits": [
        {"old_text": "def total(items):", "new_text": "def grand_total(items):"},
        {"old_text": "return result", "new_text": "return result + 0"},
    ]}, context)
    assert result.ok, result.output


def test_write_file_guard(services, tmp_path):
    from engine.tools.files.files import WriteFileTool

    context = make_context(services, tmp_path)
    new = tmp_path / "settings.json"
    result = run(WriteFileTool(), {"path": str(new), "content": '{"debug": true,\n "level": }\n'}, context)
    assert not result.ok and "The file was not written" in result.output and not new.exists()
    result = run(WriteFileTool(), {"path": str(new), "content": '{"debug": true, "level": 2}\n'}, context)
    assert result.ok and json.loads(new.read_text())["level"] == 2
    # overwriting an existing file
    read(context, new)
    result = run(WriteFileTool(), {"path": str(new), "content": '{"debug": false,'}, context)
    assert not result.ok and json.loads(new.read_text())["level"] == 2
    # a language without a parser is written as is
    other = tmp_path / "notes.txt"
    assert run(WriteFileTool(), {"path": str(other), "content": "((("}, context).ok


def test_refactor_path_is_guarded(services, tmp_path, monkeypatch):
    pytest.importorskip("jedi")
    from engine.coding.lsp import plan_from_texts
    from engine.tools.code import refactor as refactor_tools
    from engine.tools.code.refactor import RefactorTool

    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    core = root / "pkg" / "core.py"
    core.write_text("def load_config(path):\n    return path\n", encoding="utf-8")
    (root / "main.py").write_text("from pkg.core import load_config\n\nx = load_config('a')\n", encoding="utf-8")
    services.settings.agent.lsp_enabled = False
    services.settings.agent.lsp_servers = {}
    context = make_context(services, root)

    def broken_plan(target, new_name, project_root):
        return plan_from_texts({core: "def read_config(path:\n    return path\n",
                                root / "main.py": "from pkg.core import read_config\n\nx = read_config('a')\n"})

    monkeypatch.setattr(refactor_tools, "_jedi_rename_plan", broken_plan)
    result = run(RefactorTool(), {"action": "rename", "path": "pkg/core.py", "line": 1, "new_name": "read_config"},
                 context)
    assert not result.ok and "refactor was not applied" in result.output.lower()
    assert core.read_text() == "def load_config(path):\n    return path\n"          # no file written (all or nothing)
    assert "load_config" in (root / "main.py").read_text()


# --------------------------------------------------------------------------- #
# Adaptive thinking: decision table and effort overrides
# --------------------------------------------------------------------------- #

def test_think_mode_follows_effort_and_explicit_settings():
    mode = at.think_mode
    assert mode(has_thinking=False, coding=True, effort="deep", explicit_think=True) is None
    assert mode(has_thinking=True, coding=True, effort="fast", explicit_think=True) == at.NEVER
    assert mode(has_thinking=True, coding=True, effort="deep", explicit_think=False) == at.ALWAYS
    assert mode(has_thinking=True, coding=True, effort="heavy", explicit_think=False) == at.ALWAYS
    assert mode(has_thinking=True, coding=True, effort="normal", explicit_think=True) == at.ALWAYS
    assert mode(has_thinking=True, coding=True, effort="normal", explicit_think=False) == at.ADAPTIVE
    assert mode(has_thinking=True, coding=True, effort="normal", explicit_think=False, adaptive_enabled=False) == at.NEVER
    assert mode(has_thinking=True, coding=False, effort="normal", explicit_think=False) == at.NEVER
    assert at.decide(at.ALWAYS, at.StepOutcome(tools=[("read_file", True)])).think is True
    assert at.decide(at.NEVER, at.StepOutcome(first_step=True)).think is False
    assert at.decide(None, at.StepOutcome(first_step=True)).think is None


def test_think_decision_table():
    S = at.StepOutcome
    table = [
        (S(first_step=True), True, "first step"),
        (S(tools=[("read_file", True)]), False, "mechanical"),
        (S(tools=[("search_code", True), ("list_directory", True)]), False, "mechanical"),
        (S(tools=[("edit_file", False)]), True, "failed tool"),
        (S(tools=[("edit_file", True)]), False, "mechanical"),
        (S(tools=[("run_tests", False)]), True, "failing tests"),
        (S(tools=[("run_tests", True)]), True, "final verification"),
        (S(had_tool_calls=False, tools=[]), True, "verification / fix round"),
        (S(tools=[("read_file", True)], strategy_reset=True), True, "strategy reset"),
        (S(tools=[("read_file", True)], no_progress=True), True, "no progress"),
        (S(tools=[("read_file", True)], quick_streak=at.MAX_QUICK_STEPS), True, "re-plan"),
    ]
    for outcome, expected, reason in table:
        decision = at.decide(at.ADAPTIVE, outcome)
        assert decision.think is expected, (outcome, decision)
        assert reason in decision.reason, (reason, decision.reason)


# --------------------------------------------------------------------------- #
# Multi-turn chat through the real ChatRunner
# --------------------------------------------------------------------------- #

from tests.unit.llm.context.test_turn_prefix_extension import (FIX_NEW, FIX_OLD, MODEL, RecordingModel, boundaries, call_chunk,  # noqa: E402
                                              drain, extends, make_project, offline, text_chunk, turn_request)

BROKEN_NEW = FIX_NEW.replace('.decode("ascii")', '.decode("ascii"')       # unclosed parenthesis


class ThinkRecordingModel(RecordingModel):
    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        stream = super().chat_stream(model, messages, tools=tools, think=think, options=options)
        self.requests[-1]["think"] = think
        return stream

    async def chat(self, model, messages, tools=None, think=None, options=None):
        reply = await super().chat(model, messages, tools=tools, think=think, options=options)
        self.requests[-1]["think"] = think
        return reply


def test_multi_turn_chat_syntax_error_rejected_then_fixed_with_adaptive_thinking(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo

    model_info = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=65536)
    recorder = ThinkRecordingModel([
        call_chunk("read_file", {"path": "slugkit/__init__.py"}, content="Plan: transliterate before the regex."),
        call_chunk("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": BROKEN_NEW}),
        call_chunk("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": FIX_NEW}),
        call_chunk("run_tests", {"target": "tests/test_slug.py"}),
        text_chunk("Fixed: slugify transliterates accented letters before building the slug."),
    ])
    turn2_script = [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        text_chunk("It now normalizes with NFKD and drops the combining marks."),
    ]
    offline(services, model_info, recorder, num_ctx=32768)
    project = make_project(tmp_path)
    original = (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    conversation = services.conversations.create_conversation()
    cid = conversation["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    from engine.agents.chat.runner import ChatRunner
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(turn_request(cid, "Fix slugify so that accented titles become ASCII "
                                                                 "slugs; the tests in tests/test_slug.py must pass.")))
        await asyncio.sleep(0)
        count = len(recorder.requests)
        recorder.script = list(turn2_script)
        second = await drain(runner.stream_turn(turn_request(cid, "How does slugify handle the accents now? Read "
                                                                  "slugkit/__init__.py and explain it.")))
        await asyncio.sleep(0)
        return first, second, count

    first, second, count = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        assert events[-1]["type"] == "done"

    # The broken edit was refused with the parser message and the snippet, the good one applied
    outputs = json.dumps(first)
    assert "Syntax error introduced in __init__.py (python)" in outputs and "not applied" in outputs
    final = (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    assert final != original and "unicodedata" in final
    compile(final, "slugkit/__init__.py", "exec")

    # Think flags per step: first ON, after a successful read OFF, after the refused edit ON, after the good edit OFF,
    # after the tests ON (final verification)
    turn1 = recorder.requests[:count]
    steps = [r for r in turn1 if r["kind"] == "step"]
    flags = [r["think"] for r in steps]
    assert flags[:5] == [True, False, True, False, True], flags
    analysis = [r for r in turn1 if r["kind"] == "analysis"]
    assert all(r["think"] is True for r in analysis)

    # Prefix contract unchanged by the think flags: every step extends the previous one byte for byte
    assert boundaries(steps) == []
    turn2_steps = [r for r in recorder.requests[count:] if r["kind"] == "step"]
    assert turn2_steps and extends(steps[-1]["messages"], turn2_steps[0]["messages"])
    assert len(turn2_steps) >= 2, [r["think"] for r in turn2_steps]
    assert turn2_steps[0]["think"] is True and turn2_steps[1]["think"] is False
    # The history never carries thinking text (the flags cannot change earlier messages)
    assert all("thinking" not in m for r in steps + turn2_steps for m in r["messages"])

    # The turn trace has the decisions with their reasons
    trace_dir = Path(services.settings.paths.data_dir) / "traces"
    records = [json.loads(line) for path in sorted(trace_dir.rglob("*.jsonl")) for line in path.read_text().splitlines()]
    think_events = [r for r in records if r.get("type") == "event" and r.get("kind") == "think"]
    assert think_events and any("failed tool result" in r.get("reason", "") for r in think_events)


def test_fast_effort_never_thinks_and_deep_always(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo

    for effort, expected in (("fast", False), ("deep", True)):
        model_info = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=65536)
        recorder = ThinkRecordingModel([
            call_chunk("read_file", {"path": "slugkit/__init__.py"}),
            call_chunk("read_file", {"path": "tests/test_slug.py"}),
            text_chunk("The slug code is in slugkit/__init__.py."),
        ])
        offline(services, model_info, recorder, num_ctx=32768)
        project = make_project(tmp_path / effort)
        cid = services.conversations.create_conversation()["id"]
        services.conversations.update_conversation(cid, code_folder=str(project))
        from engine.agents.chat.runner import ChatRunner
        events = asyncio.run(drain(ChatRunner(services).stream_turn(
            turn_request(cid, "Where is the slug code? Look at slugkit and the tests and fix nothing.", effort=effort))))
        assert events[-1]["type"] == "done"
        steps = [r for r in recorder.requests if r["kind"] == "step"]
        assert steps and all(r["think"] is expected for r in steps), (effort, [r["think"] for r in steps])


def test_activity_snapshot_exposes_the_think_decision():
    from engine.agents.runs.activity import ActivityTracker

    sent = []
    tracker = ActivityTracker(sent.append, heartbeat_s=999, min_gap_s=0)
    tracker.activate()
    tracker.step_start("m", 8192, 100, True, True, False,
                       {"think": False, "reason": "mechanical step after successful read_file", "mode": "adaptive"})
    snapshot = tracker.snapshot()
    assert snapshot["think"]["think"] is False
    assert "no thinking: mechanical step" in snapshot["detail"]
    tracker.close()
