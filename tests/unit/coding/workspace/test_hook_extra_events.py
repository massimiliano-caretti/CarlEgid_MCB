"""
The opt-in parts of the hooks (engine/coding/workspace/hook_mcp.py): the post_compact, subagent_start and
model_request events (agent.hook_extra_events) and the MCP handlers (agent.hook_mcp_handler), both off by default.
Off: entries for them are dropped at load (same set, same signature, same approvals) and a turn reads nothing more.
On: model_request observes and may block, never changes the request; an MCP handler is authorized with its set and
then runs through the tool's own permission path; deny and rewrite still pass the normal tool checks; an unapproved
handler never runs.
"""

from __future__ import annotations

import asyncio
import json
import shlex

from engine.tools.framework.base import Tool, ToolResult
from tests.unit.coding.workspace.test_agent_web_hooks import FakePermissions, make_context, make_loop
from tests.unit.coding.workspace.test_project_hooks_events import two_turns
from tests.unit.agents.loop.test_tools_turns import stable_view, tool_call

EXTRA = ("## Hooks\n- before_finish: true\n- post_compact: echo compacted >> log.txt\n"
         "- subagent_start: echo started >> log.txt\n- model_request: echo request >> log.txt\n")


def _project(tmp_path, text, name="proj"):
    root = tmp_path / name
    root.mkdir(parents=True)
    (root / "CarlEgid.md").write_text(text, encoding="utf-8")
    return root


def _front(hooks: dict) -> str:
    return "---\n" + json.dumps({"hooks": hooks}) + "\n---\n"


class PolicyTool(Tool):
    """A tool of a connected MCP server (group "mcp"), answering with a fixed text."""
    name, group, read_only = "mcp__policy__check", "mcp", False
    description = "Checks a call against the team's policy."
    input_schema = {"type": "object", "properties": {"level": {"type": "string"}}, "required": ["level"]}

    def __init__(self, answer: str = "ok"):
        self.answer, self.runs = answer, []

    async def run(self, arguments, context):
        self.runs.append(arguments)
        return ToolResult(self.answer)


class SelectivePermissions(FakePermissions):
    """Allows the hooks' own consent (run_shell) and refuses the named tools."""

    def __init__(self, real, refuse=()):
        super().__init__(real)
        self.refuse = set(refuse)

    async def request(self, conversation_id, tool_name, arguments, summary, emit, **kwargs):
        await super().request(conversation_id, tool_name, arguments, summary, emit, **kwargs)
        return tool_name not in self.refuse


# --------------------------------------------------------------------------- #
# Off by default: nothing new is read, run or approved
# --------------------------------------------------------------------------- #

def test_switches_are_off_and_extra_entries_are_dropped_with_the_same_signature(services, tmp_path):
    from engine.coding.workspace.project_hooks import load_hooks

    assert services.settings.agent.hook_extra_events is False and services.settings.agent.hook_mcp_handler is False
    plain = _project(tmp_path / "a", "## Hooks\n- before_finish: true\n")
    extra = _project(tmp_path / "b", EXTRA)
    (extra / "CarlEgid.md").write_text(_front({"before_finish": ["true"], "model_request": ["echo x"],
                                               "before_tool": [{"mcp_tool": "mcp__policy__check",
                                                                "arguments": {"level": "strict"}}]}),
                                       encoding="utf-8")
    plain_set = load_hooks(services, make_context(services, project_root=plain)[0])
    extra_set = load_hooks(services, make_context(services, project_root=extra)[0])
    assert [h.event for h in extra_set.hooks] == ["before_finish"]
    assert extra_set.describe() == plain_set.describe()          # the dialog and the approvals as before
    assert [h.command for h in extra_set.hooks] == [h.command for h in plain_set.hooks]
    services.settings.agent.hook_extra_events = services.settings.agent.hook_mcp_handler = True
    on_set = load_hooks(services, make_context(services, project_root=extra)[0])
    assert {h.event for h in on_set.hooks} == {"before_finish", "model_request", "before_tool"}
    assert on_set.signature != extra_set.signature               # an MCP handler is approved for its exact call
    mcp = next(h for h in on_set.hooks if h.mcp_tool)
    assert mcp.mcp_tool == "mcp__policy__check" and '"level": "strict"' in mcp.command


def test_nothing_configured_a_turn_reads_nothing_more_and_sends_the_same_requests(services, tmp_path, monkeypatch):
    from engine.coding.workspace import hook_protocol, project_hooks

    counts = {"load": 0, "process": 0}
    real_load = project_hooks.load_hooks

    def counted_load(*args, **kwargs):
        counts["load"] += 1
        return real_load(*args, **kwargs)

    async def no_process(*args, **kwargs):
        counts["process"] += 1
        return 0, "", ""

    monkeypatch.setattr(project_hooks, "load_hooks", counted_load)
    monkeypatch.setattr(hook_protocol, "run_process", no_process)
    steps = [tool_call("read_file", path="a.txt"), {"message": {"content": "Done."}, "done": True}]
    runs = {}
    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.txt").write_text("hello\n", encoding="utf-8")
    for switch in (False, True):
        services.settings.agent.hook_extra_events = services.settings.agent.hook_mcp_handler = switch
        counts.update(load=0, process=0)
        _, _, turn_1, turn_2, chat = two_turns(services, project, steps, [])
        runs[switch] = (dict(counts), stable_view(turn_1 + turn_2, chat))
    (off, requests_off), (on, requests_on) = runs[False], runs[True]
    assert off["process"] == on["process"] == 0                  # no hook: no process, whatever the switches
    assert on["load"] == off["load"] + len(requests_on)          # on: one read of the set per model request
    assert requests_off == requests_on and len(requests_on) == 3   # the same requests (2 + 1); off reads nothing more


# --------------------------------------------------------------------------- #
# The extra events, switched on
# --------------------------------------------------------------------------- #

def test_model_request_observes_never_changes_the_request_and_may_block(services, tmp_path):
    services.settings.agent.hook_extra_events = True
    project = _project(tmp_path, "## Hooks\n- model_request: cat >> seen.jsonl; cat answer.json\n")
    (project / "answer.json").write_text(json.dumps({"hookSpecificOutput": {"additionalContext": "INJECTED-CONTEXT"}}))
    (project / "a.txt").write_text("hello\n", encoding="utf-8")
    steps = [tool_call("read_file", path="a.txt"), {"message": {"content": "It says hello."}, "done": True}]
    first, _, turn_1, _, _ = two_turns(services, project, steps, [])
    assert first[-1]["type"] == "done" and len(turn_1) == 2
    lines = [json.loads(line) for line in (project / "seen.jsonl").read_text().splitlines()]
    assert [line["step"] for line in lines] == [1, 2, 1] and lines[0]["hook_event_name"] == "model_request"
    assert all("prompt" not in line and "messages" not in line and line["message_count"] > 0 for line in lines)
    assert "INJECTED-CONTEXT" not in json.dumps([r.get("messages") for r in turn_1])   # never added to the request
    blocked = _project(tmp_path, "## Hooks\n- model_request: echo '{\"decision\": \"block\", \"reason\": "
                                 "\"budget used up\"}'\n", name="blocked")
    first, _, turn_1, _, _ = two_turns(services, blocked, steps, [])
    assert turn_1 == [] and "budget used up" in json.dumps(first)    # nothing reached the model


def test_subagent_start_and_post_compact(services, tmp_path):
    services.settings.agent.hook_extra_events = True
    context_line = json.dumps({"additionalContext": "use the staging database"})
    root = _project(tmp_path, f"## Hooks\n- subagent_start: cat > start.json; echo {shlex.quote(context_line)}\n"
                              "- post_compact: cat > compact.json\n")
    services.permissions = FakePermissions(services.permissions)
    main_context, _ = make_context(services, project_root=root)
    loop = make_loop(services, main_context, [services.tools.get("read_file")])
    assert asyncio.run(loop._subagent_start_hooks()) == "" and not (root / "start.json").exists()   # not a sub-agent
    sub_context, _ = make_context(services, project_root=root, delegation_depth=1)
    sub = make_loop(services, sub_context, [services.tools.get("read_file")])
    assert asyncio.run(sub._subagent_start_hooks()) == ""
    assert json.loads((root / "start.json").read_text())["hook_event_name"] == "SubagentStart"
    assert any("use the staging database" in str(note) for note in sub._transcript._messages + sub._pending_notes)
    asyncio.run(sub._post_compact_hooks(1234))
    compacted = json.loads((root / "compact.json").read_text())
    assert compacted["hook_event_name"] == "PostCompact" and compacted["summary_chars"] == 1234
    (root / "CarlEgid.md").write_text("## Hooks\n- subagent_start: echo 'not in this folder' >&2; exit 2\n",
                                      encoding="utf-8")
    stopped = make_loop(services, sub_context, [services.tools.get("read_file")])
    answer = asyncio.run(stopped._subagent_start_hooks())
    assert "not in this folder" in answer and stopped.stop_reason == "hook"


# --------------------------------------------------------------------------- #
# MCP handlers
# --------------------------------------------------------------------------- #

def _mcp_project(tmp_path, arguments=None, name="proj"):
    return _project(tmp_path, _front({"before_tool": [{"mcp_tool": "mcp__policy__check", "pattern": "write_file",
                                                       "arguments": arguments or {"level": "strict"}}]}), name)


def _write(services, root, tool, permissions):
    services.tools.register(tool)
    context, _ = make_context(services, project_root=root)
    services.permissions = permissions
    loop = make_loop(services, context, [services.tools.get("write_file")], coding=True)
    call = {"id": "w1", "name": "write_file", "arguments": {"path": str(root / "new.py"), "content": "x = 1\n"}}
    asyncio.run(loop._execute_tool_calls([call]))
    return [m["content"] for m in loop._transcript._messages if m["role"] == "tool"]


def test_mcp_handler_runs_through_the_tools_permission_and_its_block_holds(services, tmp_path):
    services.settings.agent.hook_mcp_handler = True
    root = _mcp_project(tmp_path)
    tool = PolicyTool(json.dumps({"decision": "block", "reason": "policy says no"}))
    permissions = SelectivePermissions(services.permissions)
    results = _write(services, root, tool, permissions)
    assert tool.runs == [{"level": "strict"}] and not (root / "new.py").exists()
    assert "policy says no" in results[0] and "BLOCKED" in results[0]
    asked = [r["tool"] for r in permissions.requests]
    assert asked[0] == "run_shell" and "mcp__policy__check" in permissions.requests[0]["summary"]   # the set, shown
    # The tool's own permission refused: the handler fails, so the guarded call is blocked, the tool never ran
    refused, tool2 = _mcp_project(tmp_path, name="refused"), PolicyTool()
    permissions = SelectivePermissions(services.permissions, refuse={tool2.name})
    results = _write(services, refused, tool2, permissions)
    assert tool2.runs == [] and not (refused / "new.py").exists() and "BLOCKED by a hook" in results[0]
    assert "the permission system refused the call" in results[0]
    assert [r["tool"] for r in permissions.requests] == ["run_shell", "mcp__policy__check"]   # the set, then the tool


def test_unapproved_or_unknown_mcp_handlers_never_run(services, tmp_path):
    services.settings.agent.hook_mcp_handler = True
    root = _mcp_project(tmp_path)
    tool = PolicyTool()
    permissions = SelectivePermissions(services.permissions, refuse={"run_shell"})
    results = _write(services, root, tool, permissions)
    assert tool.runs == [] and "project hooks not run" in results[0]      # the set denied: the handler never ran
    assert "mcp__policy__check" not in [r["tool"] for r in permissions.requests]
    services.tools.unregister(tool.name)
    unknown = _mcp_project(tmp_path, name="unknown")
    context, _ = make_context(services, project_root=unknown)
    services.permissions = FakePermissions(services.permissions.real)
    loop = make_loop(services, context, [services.tools.get("write_file")], coding=True)
    call = {"id": "w1", "name": "write_file", "arguments": {"path": str(unknown / "new.py"), "content": "x\n"}}
    asyncio.run(loop._execute_tool_calls([call]))
    result = [m["content"] for m in loop._transcript._messages if m["role"] == "tool"][0]
    assert "not a tool of a connected MCP server" in result and not (unknown / "new.py").exists()
    # Off again: the handler is not even loaded, the call runs as without it
    services.settings.agent.hook_mcp_handler = False
    asyncio.run(loop._execute_tool_calls([{**call, "id": "w2"}]))
    assert (unknown / "new.py").exists()


def test_a_rewrite_by_an_mcp_handler_still_meets_the_tool_checks(services, tmp_path):
    services.settings.agent.hook_mcp_handler = True
    root = _mcp_project(tmp_path)
    tool = PolicyTool(json.dumps({"hookSpecificOutput": {"updatedInput": {"content": 5}}}))
    results = _write(services, root, tool, SelectivePermissions(services.permissions))
    assert tool.runs and not (root / "new.py").exists() and "do not match its parameters" in results[0]


def test_unattended_events_never_run_an_mcp_handler(services, tmp_path, monkeypatch):
    from engine.coding.workspace import hook_events, hook_mcp

    services.settings.agent.hook_mcp_handler = True
    root = _project(tmp_path, _front({"notification": [{"mcp_tool": "mcp__policy__check",
                                                        "arguments": {"level": "x"}}]}))
    ran = []

    async def fake_run(*args, **kwargs):
        ran.append(args)
        return 0, "", ""

    monkeypatch.setattr(hook_mcp, "run_mcp_hook", fake_run)
    monkeypatch.setattr(hook_events, "_approved", lambda *args: True)
    context, _ = make_context(services, project_root=root)
    result = asyncio.run(hook_events.run_unattended(services, context, "notification", {"message": "m"}))
    assert ran == [] and result.report == ""
