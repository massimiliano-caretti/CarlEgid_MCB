"""
The lean coding mode's parts (engine/agents/loop/lean_mode.py, lean_watch.py, engine/tools/dialects/lean.py,
engine/agents/prompts/lean_coding.py): the decision (off by default, auto = small models, the request wins), the
translation of terminal / editor to CarlEgid's tools and back, insert as an anchored str_replace, finish as the final
answer, the stuck watch, the tool set, and the prompt's size and content. Pure code, fakes only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import lean_mode
from engine.agents.loop.lean_watch import LeanWatch
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.dialects.lean import LEAN, _editor_in, _editor_out, _editor_render, _terminal_in, command_of, \
    view_window
from engine.tools.dialects.view import DialectView
from engine.tools.framework.base import ToolResult

SMALL = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=8192)
LARGE = ModelInfo(name="qwen3-coder:30b", capabilities=["tools"], context_length=8192)
OFFERED = frozenset({"shell_session", "read_file", "write_file", "edit_file", "undo_changes", "list_directory"})


# --------------------------------------------------------------------------- the decision

@pytest.mark.parametrize("setting, requested, model, expected", [
    (None, None, SMALL, False), ("off", None, SMALL, False), ("auto", None, SMALL, True), ("auto", None, LARGE, False),
    ("on", None, LARGE, True), ("off", "on", SMALL, True), ("auto", "off", SMALL, False), (True, None, LARGE, True)])
def test_the_setting_and_the_request(setting, requested, model, expected):
    agent = SimpleNamespace() if setting is None else SimpleNamespace(coding_lean_mode=setting)
    assert lean_mode.wanted(agent, model, requested) is expected


def turn_of(**changes):
    base = dict(coding_task=True, project_root=Path("/p"), model=SMALL, plan_turn=False, agent_def=None, cpu_lane=False)
    return SimpleNamespace(**{**base, **changes})


def request_of(**changes):
    return SimpleNamespace(**{**dict(fixed_tools=None, restricted=False, fast_mode=False, coding_lean_mode="on"),
                              **changes})


@pytest.mark.parametrize("turn, chat_request", [
    (turn_of(coding_task=False), request_of()), (turn_of(project_root=None), request_of()),
    (turn_of(plan_turn=True), request_of()), (turn_of(agent_def=object()), request_of()),
    (turn_of(cpu_lane=True), request_of()), (turn_of(), request_of(fixed_tools=[])),
    (turn_of(), request_of(restricted=True)), (turn_of(), request_of(fast_mode=True))])
def test_only_the_main_agents_coding_turn_on_a_project(turn, chat_request):
    assert lean_mode.applies(turn, chat_request, SimpleNamespace()) is False
    assert lean_mode.applies(turn_of(), request_of(), SimpleNamespace()) is True


def test_the_turn_tools_restrict_and_bring_the_shell_only_where_commands_ran():
    tool = lambda name: SimpleNamespace(name=name)          # noqa: E731
    registry = SimpleNamespace(select=lambda names, computer_access: [tool(n) for n in names])
    services = SimpleNamespace(tools=registry)
    context = SimpleNamespace(computer_access=True)
    turn = SimpleNamespace(tools=[tool(n) for n in ("read_file", "edit_file", "run_shell", "search_code", "git_diff")],
                           narrowed=False, tool_context=context)
    names = [t.name for t in lean_mode.turn_tools(services, turn)]
    assert names == ["shell_session", "run_shell", "read_file", "edit_file", "undo_changes", "list_directory"]
    read_only = SimpleNamespace(tools=[tool("read_file"), tool("search_code")], narrowed=False, tool_context=context)
    assert [t.name for t in lean_mode.turn_tools(services, read_only)] == ["read_file", "list_directory"]
    narrowed = SimpleNamespace(tools=[tool("read_file"), tool("run_shell")], narrowed=True, tool_context=context)
    assert [t.name for t in lean_mode.turn_tools(services, narrowed)] == ["run_shell", "read_file"]


# --------------------------------------------------------------------------- the interface

def test_the_calls_become_carlegid_calls():
    assert _terminal_in({"command": "ls", "timeout": "20"}, OFFERED) == \
        ("shell_session", {"action": "run", "command": "ls", "timeout": 20})
    assert _terminal_in({"command": "ls"}, frozenset({"run_shell"})) == ("run_shell", {"command": "ls"})
    assert _editor_in({"command": "view", "path": "a.py", "view_range": [10, 20]}, OFFERED) == \
        ("read_file", {"path": "a.py", "start_line": 10, "max_lines": 11})
    assert _editor_in({"command": "view", "path": "a.py", "view_range": [5, -1]}, OFFERED) == \
        ("read_file", {"path": "a.py", "start_line": 5, "max_lines": 2000})
    assert _editor_in({"command": "create", "path": "n.py", "file_text": "x = 1\n"}, OFFERED) == \
        ("write_file", {"path": "n.py", "content": "x = 1\n"})
    assert _editor_in({"command": "str_replace", "path": "a.py", "old_str": "a", "new_str": "b"}, OFFERED) == \
        ("edit_file", {"path": "a.py", "old_text": "a", "new_text": "b"})
    assert _editor_in({"command": "undo", "path": "."}, OFFERED) == ("undo_changes", {"action": "undo"})


@pytest.mark.parametrize("arguments, command", [
    ({"old_str": "a", "new_str": "b"}, "str_replace"), ({"file_text": "x"}, "create"), ({"insert_line": 3}, "insert"),
    ({"command": "Replace"}, "str_replace"), ({"command": "undo_edit"}, "undo"), ({"path": "a.py"}, "view")])
def test_a_missing_or_odd_command_is_inferred(arguments, command):
    assert command_of(arguments) == command


def test_view_ranges_in_the_shapes_small_models_write():
    assert view_window("3, 9") == (3, 7) and view_window(4) == (4, None) and view_window(None) == (None, None)


def test_the_history_goes_back_in_the_editors_words():
    assert _editor_out("edit_file", {"path": "a.py", "old_text": "a", "new_text": "b"}) == \
        {"command": "str_replace", "path": "a.py", "old_str": "a", "new_str": "b"}
    assert _editor_out("read_file", {"path": "a.py", "start_line": 5, "max_lines": 10}) == \
        {"command": "view", "path": "a.py", "view_range": [5, 14]}
    assert _editor_render("read_file", {}, "  1  x\n[lines 1-1 of 9]\n[Continue with start_line=2]") == \
        "  1  x\n[lines 1-1 of 9]\n[Continue with view_range=[2, -1]]"


def test_the_view_offers_three_tools_and_finish_is_answered_by_the_loop():
    view = DialectView(LEAN, OFFERED, standard_only=True)
    tools = [SimpleNamespace(name=name, schema=lambda: {}, definition=lambda: None) for name in lean_mode.TOOLS
             if name in OFFERED]
    assert [s["function"]["name"] for s in view.schemas(tools)] == ["terminal", "editor", "finish"]
    finish = {"name": "finish", "arguments": {"message": "done"}}
    assert view.inbound(finish) is False and finish["name"] == "finish"
    assert view.rewrite("read it with read_file, then edit_file old_text") == "read it with editor, then editor old_str"


# --------------------------------------------------------------------------- insert, finish

def test_insert_is_a_str_replace_on_the_nearest_unique_lines(tmp_path):
    path = tmp_path / "a.py"
    path.write_text("x = 1\n\n\ny = 2\n\n\nz = 3\n", encoding="utf-8")
    anchored = lean_mode.insert_as_replace(path, {"insert_line": 3, "new_str": "w = 0"})
    text = path.read_text()
    assert text.count(anchored["old_str"]) == 1
    assert text.replace(anchored["old_str"], anchored["new_str"]) == "x = 1\n\n\nw = 0\ny = 2\n\n\nz = 3\n"
    top = lean_mode.insert_as_replace(path, {"insert_line": 0, "new_str": "import os\n"})
    assert text.replace(top["old_str"], top["new_str"]).startswith("import os\nx = 1\n")
    assert lean_mode.insert_as_replace(path, {"insert_line": 99, "new_str": "q"}) is None


class FakeLoop:
    def __init__(self):
        self._config = SimpleNamespace(lean_mode=True)
        self._ctx = SimpleNamespace()
        self.notes: list[str] = []
        self.lean_watch = LeanWatch()
        self._trace = SimpleNamespace(event=lambda *a, **k: None)

    def add_note(self, note):
        self.notes.append(note)


def test_finish_is_the_final_answer_and_talking_gets_one_nudge():
    loop = FakeLoop()
    turn = SimpleNamespace(content="", call_failed=False,
                           tool_calls=[{"name": "finish", "arguments": {"message": "All done: tests pass."}}])
    lean_mode.prepare_calls(loop, turn)
    assert turn.tool_calls == [] and turn.content == "All done: tests pass." and loop.lean_watch.talking == 0
    for _ in range(3):
        lean_mode.prepare_calls(loop, SimpleNamespace(content="I will now fix it.", call_failed=False, tool_calls=[]))
    assert loop.notes == [lean_mode.MONOLOGUE_NOTE]
    turn = SimpleNamespace(content="", call_failed=False, tool_calls=[{"name": "terminal", "arguments": {}},
                                                                      {"name": "finish", "arguments": {"message": "ok"}}])
    lean_mode.prepare_calls(loop, turn)
    assert [c["name"] for c in turn.tool_calls] == ["terminal"] and turn.content == "ok"


# --------------------------------------------------------------------------- the stuck watch

def test_the_same_command_with_the_same_result_notes_then_stops():
    watch = LeanWatch()
    call = {"name": "shell_session", "arguments": {"action": "run", "command": "ls"}}
    for _ in range(3):
        watch.observe(call, ToolResult("Exit code: 0\na.py"))
    note = watch.take_note()
    assert note.startswith("[Stuck:") and "shell_session ls" in note and not watch.stop_text
    watch.observe(call, ToolResult("Exit code: 0\na.py"))
    assert watch.stop_text.startswith("I stopped") and "Nothing was claimed as done" in watch.stop_text


def test_a_change_in_between_makes_the_same_command_a_new_attempt():
    watch = LeanWatch()
    call = {"name": "shell_session", "arguments": {"action": "run", "command": "pytest"}}
    edit = ToolResult("File edited")
    edit.edit_texts = ("a.py", "x", "y")
    for index in range(4):
        watch.observe(call, ToolResult("Exit code: 0\n1 passed"))
        watch.observe({"name": "edit_file", "arguments": {"path": "a.py", "old_text": str(index),
                                                          "new_text": str(index + 1)}}, edit)
    assert not watch.pending_note and not watch.stop_text


def test_identical_failures_keep_the_impasse_rule_without_ask_user():
    watch = LeanWatch()
    call = {"name": "shell_session", "arguments": {"action": "run", "command": "python x.py"}}
    for _ in range(3):
        watch.observe(call, ToolResult.failure("Exit code: 1\nNameError: name 'q' is not defined"))
    note = watch.take_note()
    assert note.startswith("[Impasse:") and "ask_user" not in note and "finish" in note


# --------------------------------------------------------------------------- the prompt

def test_the_prompt_is_short_static_and_keeps_the_users_rules():
    from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt

    base = dict(model_name="qwen3.5:9b", model_has_vision=False, model_has_tools=True, workspace=Path("/w"),
                computer_access=True, coding_task=True, project_root=Path("/p"))
    full = build_orchestrator_prompt(PromptContext(**base))
    lean = build_orchestrator_prompt(PromptContext(**base, lean_mode=True))
    assert lean.stable.startswith("You are CarlEgid, a coding agent") and len(lean.stable) < len(full.stable) / 3
    assert len(lean.stable) < 2600                                  # about 410 tokens (Qwen3 tokenizer)
    assert lean.stable == build_orchestrator_prompt(PromptContext(**base, lean_mode=True)).stable   # static
    ruled = build_orchestrator_prompt(PromptContext(**base, lean_mode=True, project_notes="Use tabs.",
                                                    user_instructions="Never push."))
    assert "Use tabs." in ruled.stable and "Never push." in ruled.stable
    assert ruled.stable.startswith(lean.stable.split("\n\n## Environment")[0])        # the method first: one prefix
    chat = build_orchestrator_prompt(PromptContext(**{**base, "coding_task": False}, lean_mode=True))
    assert not chat.stable.startswith("You are CarlEgid, a coding agent")              # conversation turns: as before
