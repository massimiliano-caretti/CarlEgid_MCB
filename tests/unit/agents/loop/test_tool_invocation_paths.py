"""
AR-5: one invocation path for the tool calls from outside a model's turn (engine/agents/loop/invoke.py).

The guard: every awaited `<tool>.run(arguments, context)` in engine/ is listed in DIRECT_CALLS with its reason. A
call whose arguments are reachable from model / user / remote input and that does not run inside a call the loop
already checked goes through invoke_tool (scheduler, API, the arena's model-chosen test target) and is not listed.
What is listed is "internal": the loop itself, invoke_tool itself, fixed arguments of the turn's own verification, or
a tool inside a tool (the outer call already passed the loop's argument check, path rules and permission dialog).
A new direct call site fails the test until it is classified (listed here with its reason, or routed through
invoke_tool); a listed one that disappeared fails it too (the list only shrinks).
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from engine.agents.loop import invoke
from engine.maintenance.audit_log import OUTCOME_DENIED, OUTCOME_ERROR, OUTCOME_OK
from engine.tools.framework.base import ERROR_INVALID_INPUT, Tool, ToolContext, ToolResult

ROOT = Path(__file__).resolve().parents[4]
INTERNAL_LOOP = "internal: the loop's own path (_run_tool_safely)"
NESTED = "internal: a tool inside a tool (the outer call passed the loop path)"
DIRECT_CALLS = {
    "engine/agents/loop/call_ceiling.py::tool": INTERNAL_LOOP,          # the loop's call, under its time ceiling
    "engine/agents/loop/invoke.py::tool": "internal: invoke_tool itself, after its checks",
    "engine/coding/strategies/code_verifier.py::RunTestsTool": "internal: fixed arguments, the turn's own verification",
    "engine/tools/code/candidates.py::RunTestsTool": NESTED,
    # edit_file on a new file the syntax guard refused: its text is kept only after a write_file of that same path passed
    # the loop's checks, and both tools have the same path scope and confirmation rule
    "engine/tools/files/edit_recovery.py::WriteFileTool": NESTED,
    "engine/domains/computing/julia/tools/search.py::tools.get('web_search')": NESTED,
    "engine/domains/engineering/electronics/tools/bench.py::tools.get('web_search')": NESTED,
    "engine/tools/code/python_dev/solutions.py::tools.get('web_search')": NESTED,
    "engine/tools/web/deep_research.py::tools.get('create_document')": NESTED,
    "engine/domains/engineering/fabrication/tools/slice.py::FabGcodeTool": NESTED,
    "engine/domains/science/bioinformatics/tools/quick.py::BioSequenceTool": NESTED,
    "engine/domains/engineering/mechanics/tools.py::CreateDxfTool": NESTED,
    "engine/domains/engineering/naval/tools/files.py::CreateDxfTool": NESTED,
    "engine/tools/desktop/chat_screen.py::tool": "internal: take_screenshot's own run() going on to its own capture "
                                                 "(the chip off), already inside invoke_tool",
}


def _tool_receiver(node: ast.expr, bound: dict[str, str]) -> str:
    """A label when the expression is a tool (X...Tool(), *.tools.get("name"), a name bound to one, `tool`)."""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id.endswith("Tool"):
            return func.id
        if isinstance(func, ast.Attribute) and func.attr.endswith("Tool"):
            return func.attr
        if (isinstance(func, ast.Attribute) and func.attr == "get" and node.args
                and ast.unparse(func.value).endswith("tools")):
            return f"tools.get({ast.unparse(node.args[0])})"
    if isinstance(node, ast.Name):
        if node.id in bound:
            return bound[node.id]
        if node.id == "tool" or node.id.endswith("_tool"):
            return node.id
    return ""


def direct_call_sites() -> dict[str, int]:
    """'<file>::<tool>' -> number of awaited two-argument run() calls on a tool, in engine/."""
    found: dict[str, int] = {}
    for path in sorted((ROOT / "engine").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if ".run(" not in text:
            continue
        tree = ast.parse(text)
        for function in ast.walk(tree):
            if not isinstance(function, ast.AsyncFunctionDef):        # an await lives in an async function
                continue
            bound: dict[str, str] = {}
            for node in ast.walk(function):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    label = _tool_receiver(node.value, {})
                    if label:
                        bound[node.targets[0].id] = label
            for node in ast.walk(function):
                if not (isinstance(node, ast.Await) and isinstance(node.value, ast.Call)):
                    continue
                call = node.value
                if not (isinstance(call.func, ast.Attribute) and call.func.attr == "run" and len(call.args) == 2):
                    continue
                label = _tool_receiver(call.func.value, bound)
                if label:
                    key = f"{path.relative_to(ROOT).as_posix()}::{label}"
                    found[key] = found.get(key, 0) + 1
    return found


def test_every_direct_tool_run_is_classified():
    found = direct_call_sites()
    unclassified = sorted(set(found) - set(DIRECT_CALLS))
    assert not unclassified, ("direct Tool.run call sites not classified: route them through "
                              f"engine/agents/loop/invoke.invoke_tool or list them with their reason: {unclassified}")
    stale = sorted(set(DIRECT_CALLS) - set(found))
    assert not stale, f"listed direct call sites that no longer exist (remove them): {stale}"
    for routed in ("engine/assistant/scheduler/goals.py", "engine/api/routes/files/images.py",
                   "engine/agents/specialists/arena_runner.py"):
        assert not any(key.startswith(routed) for key in found), routed


# --------------------------------------------------------------------------- #
# invoke_tool
# --------------------------------------------------------------------------- #

class Probe(Tool):
    name = "probe_files"
    description = "Records the arguments it runs with."
    read_only = True
    path_scope = "read"
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}, "count": {"type": "integer"}},
                    "required": ["path"], "additionalProperties": False}

    def __init__(self):
        self.seen = []

    async def run(self, arguments, context):
        self.seen.append(arguments)
        return ToolResult("ran")


def _context(services, conversation_id):
    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="", services=services, emit=emit)


def _rows(services, name):
    return sorted((row["agent"], row["outcome"]) for row in services.audit.list(None, tool=name))


@pytest.mark.parametrize("origin", [invoke.ORIGIN_SCHEDULER, invoke.ORIGIN_API, invoke.ORIGIN_INTERNAL])
def test_invoke_tool_validates_normalises_and_audits_with_the_origin(services, tmp_path, origin):
    conversation = services.conversations.create_conversation()
    context = _context(services, conversation["id"])
    tool = Probe()
    given = {"path": str(tmp_path), "count": "3"}
    result = asyncio.run(invoke.invoke_tool(services, context, tool.name, given, origin, tool=tool))
    assert result.ok and tool.seen == [{"path": str(tmp_path), "count": 3}]
    assert given == {"path": str(tmp_path), "count": "3"}                     # the caller's dict untouched
    refused = asyncio.run(invoke.invoke_tool(services, context, tool.name, {"count": 1, "x": None}, origin, tool=tool))
    assert refused.error_kind == ERROR_INVALID_INPUT and len(tool.seen) == 1
    assert _rows(services, tool.name) == sorted([(origin, OUTCOME_ERROR), (origin, OUTCOME_OK)])


def test_invoke_tool_follows_the_path_rules(services, tmp_path):
    conversation = services.conversations.create_conversation()
    context = _context(services, conversation["id"])
    tool = Probe()
    asked, denied = tmp_path / "asked", tmp_path / "denied"
    asked.mkdir()
    denied.mkdir()
    services.path_rules.add(None, "ask", str(asked), "all")
    services.path_rules.add(None, "deny", str(denied), "all")
    run = lambda path, origin: asyncio.run(invoke.invoke_tool(services, context, tool.name, {"path": str(path)},  # noqa: E731
                                                              origin, tool=tool))
    assert not run(denied, invoke.ORIGIN_API).ok                                 # a deny refuses every origin
    assert "nobody can answer" in run(asked, invoke.ORIGIN_SCHEDULER).output     # unattended: an ask refuses
    assert run(asked, invoke.ORIGIN_API).ok                                      # the owner's own click answers
    assert tool.seen == [{"path": str(asked)}]
    assert [outcome for _, outcome in _rows(services, tool.name)].count(OUTCOME_DENIED) == 2


def test_invoke_tool_off_runs_directly_and_mcp_is_not_an_origin_here(services, monkeypatch):
    conversation = services.conversations.create_conversation()
    context = _context(services, conversation["id"])
    tool = Probe()
    monkeypatch.setattr(services.settings.agent, "checked_outside_calls", False)
    result = asyncio.run(invoke.invoke_tool(services, context, tool.name, {"path": "x", "count": "2"},
                                            invoke.ORIGIN_SCHEDULER, tool=tool))
    assert result.ok and tool.seen == [{"path": "x", "count": "2"}] and _rows(services, tool.name) == []
    with pytest.raises(ValueError):
        asyncio.run(invoke.invoke_tool(services, context, tool.name, {}, invoke.ORIGIN_MCP, tool=tool))


def test_scheduler_goal_check_and_api_image_edit_leave_audit_rows(services, tmp_path, monkeypatch):
    from engine.assistant.scheduler import goals
    from engine.tools.code import tests as test_tools
    from engine.tools.media import image_edit

    async def fake_tests(self, arguments, context):
        return ToolResult("1 passed")

    monkeypatch.setattr(test_tools.RunTestsTool, "run", fake_tests)
    conversation = services.conversations.create_conversation()
    context = _context(services, conversation["id"])
    check = asyncio.run(goals.run_tests_check("test_a.py", context, 30))
    assert check["status"] == goals.NOT_RUN                     # the fake leaves no test record: never "passed"
    assert _rows(services, "run_tests") == [("scheduler", OUTCOME_OK)]
    # the API route of the painted-area edit, as the interface calls it
    from types import SimpleNamespace

    from engine.api.routes.files import images

    async def english(_services, instruction):
        return instruction

    class Mask:
        async def read(self, size):
            return b"mask"

    monkeypatch.setattr(images, "english_prompt", english)
    picture = services.files.save_bytes(conversation["id"], "a.png", b"png")
    produced = tmp_path / "edited.png"
    produced.write_bytes(b"png")
    async def fake_edit_files(self, arguments, context):
        return ToolResult("edited", files=[produced])

    monkeypatch.setattr(image_edit.EditImageTool, "run", fake_edit_files)
    answer = asyncio.run(images._edit_painted_area(picture["id"], "a cat", 0.5, Mask(), None, services,
                                                   SimpleNamespace(is_busy=lambda _id: False)))
    assert answer["files"] and _rows(services, "edit_image") == [("api", OUTCOME_OK)]


class Expanding(Probe):
    name = "probe_expand"

    def expand_arguments(self, arguments, context):
        return {**arguments, "path": arguments["path"] + ".expanded"}


def test_mcp_run_call_applies_expand_arguments_like_the_loop(services, monkeypatch):
    from engine.integrations import mcp_server

    tool = Expanding()
    monkeypatch.setattr(mcp_server, "exposed_tools", lambda _services, **_: {tool.name: tool})
    services.permissions.set_policy(tool.name, "auto")
    conversation = services.conversations.create_conversation()

    async def emit(event):
        return None

    result = asyncio.run(mcp_server.run_call(services, conversation, None, tool.name, {"path": "a", "count": "1"}, emit))
    assert result.ok and tool.seen == [{"path": "a.expanded", "count": 1}]
    assert _rows(services, tool.name) == [("mcp", OUTCOME_OK)]


class Slow(Probe):
    name = "probe_slow"

    def __init__(self, gate):
        super().__init__()
        self.gate = gate

    async def run(self, arguments, context):
        await self.gate.wait()                       # held open until the second call has started
        return await super().run(arguments, context)


def test_concurrent_mcp_calls_of_one_chat_share_one_turn_of_grants(services, monkeypatch):
    """Two calls running together in one chat: the second must not end the grants of the first (one turn)."""
    from engine.integrations import mcp_server

    turns = []
    monkeypatch.setattr(services.permissions, "begin_turn", lambda chat: turns.append(chat))
    conversation = services.conversations.create_conversation()

    async def emit(event):
        return None

    async def both():
        gate = asyncio.Event()
        slow, quick = Slow(gate), Probe()
        monkeypatch.setattr(mcp_server, "exposed_tools", lambda _services, **_: {slow.name: slow, quick.name: quick})
        for tool in (slow, quick):
            services.permissions.set_policy(tool.name, "auto")
        first = asyncio.create_task(mcp_server.run_call(services, conversation, None, slow.name, {"path": "a"}, emit))
        await asyncio.sleep(0)
        second = await mcp_server.run_call(services, conversation, None, quick.name, {"path": "b"}, emit)
        gate.set()
        return await first, second

    first, second = asyncio.run(both())
    assert first.ok and second.ok and turns == [conversation["id"]]     # one turn for the calls that ran together
    assert not mcp_server._IN_FLIGHT
    asyncio.run(mcp_server.run_call(services, conversation, None, "probe_files", {"path": "c"}, emit))
    assert turns == [conversation["id"]] * 2                             # a later call starts a new turn
