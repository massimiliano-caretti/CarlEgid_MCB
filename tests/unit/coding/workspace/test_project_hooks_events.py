"""
Hooks on more events (engine/coding/workspace/project_hooks.py): before_tool / after_tool with a tool-name pattern (a failing
before_tool hook blocks the call with its reason), prompt_submit (a failure stops the message), turn_stop and
chat_start; global hooks from agent.hooks; the same permission and sandbox as the project hooks. Through the real
ChatRunner over two turns, plus the "nothing configured = byte-identical requests" check for the whole group
(no hooks, no added folder, no worktree).
"""

from __future__ import annotations

import asyncio
import json

from tests.unit.coding.workspace.test_agent_web_hooks import FakePermissions, make_context, make_loop
from tests.unit.agents.loop.test_tools_turns import MODEL, drain, offline_runner, stable_view, tool_call


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def test_new_events_parse_from_section_front_matter_and_dialog():
    from engine.coding.workspace.project_hooks import hooks_from_mapping, parse_hooks_file, settings_hooks_json

    hooks = parse_hooks_file("## Hooks\n- before_tool (run_shell, edit_*, timeout 5): ./guard.sh\n"
                             "- after_tool: echo done\n- prompt_submit: ./check_prompt.sh\n"
                             "- turn_stop: notify-send done\n- chat_start: echo hello\n")
    assert [(h.event, h.pattern, h.timeout_s) for h in hooks] == [
        ("before_tool", "run_shell, edit_*", 5), ("after_tool", "", 60), ("prompt_submit", "", 30),
        ("turn_stop", "", 120), ("chat_start", "", 60)]
    assert hooks[0].matches("run_shell") and hooks[0].matches("edit_file") and not hooks[0].matches("read_file")
    front = parse_hooks_file("---\nhooks:\n  before_tool:\n    - command: ./g.sh\n      tool: [write_file, run_shell]\n---\n")
    assert front[0].pattern == "write_file, run_shell"
    stored = json.loads(settings_hooks_json(["ruff format {file}"], [], more=["before_tool (run_shell): ./g.sh",
                                                                               "after_edit: ignored here", "nonsense"]))
    assert stored["before_tool"] == [{"command": "./g.sh", "timeout": 30, "pattern": "run_shell"}]
    assert [h.command for h in hooks_from_mapping(stored, "x") if h.event == "after_edit"] == ["ruff format {file}"]
    # Old two-event dialogs store exactly what they stored before
    assert json.loads(settings_hooks_json(["a"], ["b"])) == {"after_edit": [{"command": "a", "timeout": 60}],
                                                            "before_finish": [{"command": "b", "timeout": 600}]}


def test_global_hooks_apply_without_a_project_and_never_for_network_users(services, tmp_path):
    from engine.coding.workspace.project_hooks import load_hooks

    context, _ = make_context(services)
    assert load_hooks(services, context) is None                       # nothing configured: nothing
    services.settings.agent.hooks = {"turn_stop": ["echo bye"]}
    hook_set = load_hooks(services, context)
    assert hook_set is not None and not hook_set.project and hook_set.root == context.workspace
    assert [h.source for h in hook_set.hooks] == ["global settings"]
    for extra in ({"restricted": True}, {"computer_access": False}, {"plan_mode": True}):
        blocked, _ = make_context(services, **extra)
        assert load_hooks(services, blocked) is None
    # With a project the global hooks join the project's
    root = tmp_path / "p"
    root.mkdir()
    (root / "CarlEgid.md").write_text("## Hooks\n- before_finish: true\n", encoding="utf-8")
    with_project, _ = make_context(services, project_root=root)
    assert [h.event for h in load_hooks(services, with_project).hooks] == ["before_finish", "turn_stop"]


# --------------------------------------------------------------------------- #
# Tool hooks in the agent loop
# --------------------------------------------------------------------------- #

def _project(tmp_path, text):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "CarlEgid.md").write_text(text, encoding="utf-8")
    return root


def test_before_tool_hook_blocks_the_call_with_its_reason(services, tmp_path):
    root = _project(tmp_path, "## Hooks\n- before_tool (write_file): echo \"no writes to $CARLEGID_TOOL_NAME today\"; exit 3\n")
    context, _ = make_context(services, project_root=root)
    services.permissions = FakePermissions(services.permissions)
    services.permissions.set_policy("write_file", "auto")
    loop = make_loop(services, context, [services.tools.get("read_file"), services.tools.get("write_file")], coding=True)
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    calls = [{"id": "w1", "name": "write_file", "arguments": {"path": str(root / "new.py"), "content": "x = 1\n"}},
             {"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}]
    asyncio.run(loop._execute_tool_calls(calls))
    results = [m for m in loop._transcript._messages if m["role"] == "tool"]
    assert not (root / "new.py").exists()                                # blocked: nothing written
    assert "BLOCKED by a hook" in results[0]["content"] and "no writes to write_file today" in results[0]["content"]
    assert "hello" in results[1]["content"] and "BLOCKED" not in results[1]["content"]   # pattern: other tools run
    hook_requests = [r for r in services.permissions.requests if r["tool"] == "run_shell"]
    assert len(hook_requests) == 1 and "./" not in hook_requests[0]["summary"]   # the hooks asked once, like run_shell


def test_after_tool_hook_report_follows_the_result_and_sees_the_outcome(services, tmp_path):
    root = _project(tmp_path, "## Hooks\n- after_tool (read_*): echo \"saw $CARLEGID_TOOL_NAME ok=$CARLEGID_TOOL_OK\"; "
                              "echo \"$CARLEGID_TOOL_INPUT\" | grep -q a.txt\n")
    context, _ = make_context(services, project_root=root)
    services.permissions = FakePermissions(services.permissions)
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    loop = make_loop(services, context, [services.tools.get("read_file")], coding=True)
    asyncio.run(loop._execute_tool_calls([{"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}]))
    content = [m for m in loop._transcript._messages if m["role"] == "tool"][-1]["content"]
    assert "hello" in content and "[project hook after_tool]" in content and "-> OK" in content


def test_denied_hooks_never_block_and_say_so(services, tmp_path):
    root = _project(tmp_path, "## Hooks\n- before_tool: exit 1\n")
    context, _ = make_context(services, project_root=root)
    class DenyHooks(FakePermissions):
        async def request(self, conversation_id, tool_name, arguments, summary, emit, **kwargs):
            await super().request(conversation_id, tool_name, arguments, summary, emit, **kwargs)
            return tool_name != "run_shell"                    # the hooks' commands are denied, the tool is allowed

    services.permissions = DenyHooks(services.permissions)
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    loop = make_loop(services, context, [services.tools.get("read_file")], coding=True)
    asyncio.run(loop._execute_tool_calls([{"id": "r1", "name": "read_file", "arguments": {"path": str(root / "a.txt")}}]))
    content = [m for m in loop._transcript._messages if m["role"] == "tool"][-1]["content"]
    assert "hello" in content and "project hooks not run" in content and "BLOCKED" not in content


def test_tool_hooks_disable_parallel_reads(services, tmp_path):
    root = _project(tmp_path, "## Hooks\n- after_tool: true\n")
    context, _ = make_context(services, project_root=root)
    loop = make_loop(services, context, [services.tools.get("read_file")], coding=True)
    assert loop._tool_hooks_present() is True
    plain, _ = make_context(services, project_root=tmp_path)
    assert make_loop(services, plain, [services.tools.get("read_file")], coding=True)._tool_hooks_present() is False


# --------------------------------------------------------------------------- #
# Message and turn events through the real ChatRunner
# --------------------------------------------------------------------------- #

def two_turns(services, project, scripts_1, scripts_2, setup=None):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("read_file", "write_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        if project is not None:
            services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        if setup is not None:
            await setup(conversation["id"])
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = list(scripts_1)
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Read a.txt please.",
                                                               model=MODEL, language="en", verification="off")))
        turn_1 = list(fake.requests)
        fake.scripts = list(scripts_2)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="And again.",
                                                                model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, turn_1, fake.requests[len(turn_1):], conversation["id"]

    return asyncio.run(scenario())


def statuses(events) -> list[str]:
    return [e.get("text", "") for e in events if e["type"] == "status"]


def test_chat_start_prompt_submit_turn_stop_over_two_turns(services, tmp_path, monkeypatch):
    from engine.security.permissions import permission_manager

    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 2)        # an unexpected dialog fails fast
    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.txt").write_text("hello\n", encoding="utf-8")
    (project / "CarlEgid.md").write_text(
        "## Hooks\n- chat_start: echo started >> hook_log.txt\n"
        "- prompt_submit: echo \"$CARLEGID_PROMPT\" | grep -qv forbidden || { echo 'forbidden word'; exit 1; }\n"
        "- turn_stop: echo stopped >> hook_log.txt\n", encoding="utf-8")
    steps = [tool_call("read_file", path="a.txt"), {"message": {"content": "It says hello."}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns(services, project, steps, [])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert (project / "hook_log.txt").read_text().split() == ["started", "stopped", "stopped"]   # chat_start once
    assert turn_1 and turn_2                                  # both turns reached the model

    # A prompt the hook refuses: the turn stops before any model request, with the reason shown
    from engine.agents.chat.runner import ChatTurnRequest
    runner, fake = offline_runner(services)

    async def refused():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                              message="a forbidden request", model=MODEL, language="en",
                                                              verification="off")))
    events = asyncio.run(refused())
    errors = [e.get("text", "") for e in events if e["type"] == "error"]
    assert errors and "prompt_submit" in errors[0] and "forbidden word" in errors[0]
    assert fake.requests == []


def test_turn_hooks_without_configuration_emit_nothing(services):
    from engine.agents.chat import turn_hooks

    context, events = make_context(services)
    assert asyncio.run(turn_hooks.at_turn_start(services, context, "hello", True)) == ""
    asyncio.run(turn_hooks.at_turn_stop(services, context))
    assert events == []


def test_nothing_configured_means_identical_requests(services, tmp_path, monkeypatch):
    """No hook, no added folder, no worktree: the requests equal those of a runner with the new code paths removed."""
    from engine.agents.chat import turn_hooks, turn_phases
    from engine.agents.loop import tools as loop_tools
    from engine.coding.workspace import chat_worktree

    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.txt").write_text("hello\n", encoding="utf-8")
    (project / "CarlEgid.md").write_text("# Notes\nNo hooks here.\n", encoding="utf-8")
    steps = [tool_call("read_file", path="a.txt"), tool_call("write_file", path="b.txt", content="x\n"),
             {"message": {"content": "Done."}, "done": True}]
    _, _, on_1, on_2, chat_on = two_turns(services, project, steps, [tool_call("read_file", path="b.txt")])

    async def no_start(*args, **kwargs):
        return ""

    async def no_stop(*args, **kwargs):
        return None

    async def no_before(self, call):
        return ""

    async def no_after(self, call, result):
        return None

    monkeypatch.setattr(turn_hooks, "at_turn_start", no_start)
    monkeypatch.setattr(turn_hooks, "at_turn_stop", no_stop)
    monkeypatch.setattr(loop_tools.ToolExecutionMixin, "_before_tool_hooks", no_before)
    monkeypatch.setattr(loop_tools.ToolExecutionMixin, "_after_tool_hooks", no_after)
    monkeypatch.setattr(turn_phases.prepare, "extra_roots_for", lambda *args, **kwargs: ())
    monkeypatch.setattr(chat_worktree, "note_for", lambda *args, **kwargs: "")
    monkeypatch.setattr(chat_worktree, "active_root", lambda *args, **kwargs: None)
    (project / "b.txt").unlink()
    _, _, off_1, off_2, chat_off = two_turns(services, project, steps, [tool_call("read_file", path="b.txt")])
    on, off = stable_view(on_1 + on_2, chat_on), stable_view(off_1 + off_2, chat_off)
    assert len(on) == len(off) and on == off


def test_hook_env_does_not_leak_into_old_events(services, tmp_path):
    from engine.coding.workspace.project_hooks import Hook, run_hook

    context, _ = make_context(services, project_root=tmp_path)
    services.settings.agent.sandbox = "off"
    outcome = asyncio.run(run_hook(services, context, Hook("before_finish", "echo \"[$CARLEGID_HOOK_EVENT]\"", 10), tmp_path))
    assert outcome.output.strip() == "[]"
    outcome = asyncio.run(run_hook(services, context, Hook("turn_stop", "echo \"[$CARLEGID_HOOK_EVENT]\"", 10), tmp_path,
                                   env={"CARLEGID_PROMPT": "x"}))
    assert outcome.output.strip() == "[turn_stop]"
