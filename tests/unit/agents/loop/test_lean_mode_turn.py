"""
The lean coding mode wired into a whole chat turn (ChatRunner: prepare -> tools -> context -> loop run), with a scripted
small model on a scratch project: off (the default) leaves the turn as it was; the request's coding_lean_mode "on" (the
bench's lean arm) and agent.coding_lean_mode "auto" with a small model give the three tools, the short prompt, the
verification level kept, the decision on the Run page and a fix that lands through CarlEgid's tools. Fakes only.
"""

from __future__ import annotations

import asyncio

from tests.unit.agents.chat.test_workflow_examples import BUGGY, FIXED, MODEL, call, make_project, \
    runner_with_small_model
from tests.unit.agents.strategy.test_requirements_attempts import drain

BASE = ("read_file", "edit_file", "multi_edit", "write_file", "search_code", "find_files", "run_tests", "run_shell",
        "git_diff", "list_directory")
REQUEST = "Fix the bug in calc.py: average() crashes on an empty list, it should return 0.0 instead"


def run_turn(services, tmp_path, *, requested=None, setting=None, script=()):
    from engine.agents.chat.runner import ChatTurnRequest

    project = make_project(tmp_path / "work")
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in BASE]

    services.tool_selector.select = select
    for name in ("edit_file", "shell_session", "run_shell", "list_directory", "undo_changes"):
        services.permissions.set_policy(name, "auto")                  # no dialog to answer in a unit test
    if setting is not None:
        services.settings.agent.coding_lean_mode = setting
    fake.scripts = list(script)
    seen: list[dict] = []
    stream = fake.chat_stream

    def recording(model_name, messages, tools=None, think=None, options=None, **kwargs):
        seen.append({"tools": [t["function"]["name"] for t in tools or []], "system": str(messages[0]["content"])})
        return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=REQUEST,
                                                       model=MODEL, language="en", coding_lean_mode=requested,
                                                       verification="standard")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        latest = runner.task_store.latest_run(conversation["id"])
        return [e for e in runner.task_store.events(latest["id"]) if e["kind"] == "decision"]

    decisions = asyncio.run(scenario())
    return project, seen, decisions


def decision(decisions, kind):
    return next((e for e in decisions if (e.get("data") or {}).get("kind") == kind or kind in str(e)), None)


def test_off_by_default_the_turn_keeps_carlegid_tools(services, tmp_path):
    _, seen, decisions = run_turn(services, tmp_path)
    steps = [request for request in seen if request["tools"]]
    assert steps and "read_file" in steps[0]["tools"] and "editor" not in steps[0]["tools"]
    assert not steps[0]["system"].startswith("You are CarlEgid, a coding agent")
    assert decision(decisions, "lean_mode") is None


def lean_script():
    return [call("editor", command="view", path="calc.py"),
            call("editor", command="str_replace", path="calc.py", old_str=BUGGY, new_str=FIXED),
            call("terminal", command="python -m pytest -q tests"),
            call("finish", message="Fixed average() in calc.py: an empty list gives 0.0; the tests pass.")]


def test_the_request_turns_it_on_for_one_turn(services, tmp_path):
    project, seen, decisions = run_turn(services, tmp_path, requested="on", script=lean_script())
    steps = [request for request in seen if request["tools"]]
    assert steps[0]["tools"] == ["terminal", "editor", "finish"]
    assert steps[0]["system"].startswith("You are CarlEgid, a coding agent") and "edit_file" not in steps[0]["system"]
    assert (project / "calc.py").read_text() == FIXED
    assert decision(decisions, "lean_mode") is not None
    levels = [e for e in decisions if "verification standard" in str(e)]
    assert levels                                                     # not capped to light as the lean profile is


def test_auto_takes_a_small_model_and_off_in_the_request_wins(services, tmp_path):
    _, seen, _ = run_turn(services, tmp_path / "a", setting="auto", script=lean_script())
    assert [r for r in seen if r["tools"]][0]["tools"] == ["terminal", "editor", "finish"]
    _, seen, _ = run_turn(services, tmp_path / "b", setting="auto", requested="off")
    assert "editor" not in [r for r in seen if r["tools"]][0]["tools"]
