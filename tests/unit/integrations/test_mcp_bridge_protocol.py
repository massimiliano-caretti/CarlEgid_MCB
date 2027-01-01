"""
The MCP bridge against a real MCP server built with the official `mcp` SDK (tests/support/fake_mcp_server.py, over
stdio): tools/list read page by page (nextCursor), annotations given as the SDK's objects read into the canonical
model and used only as hints that add caution, notifications/tools/list_changed followed, a server that dies loses
its tools at once and gets them back when it is started again. Plus the remote descriptions: labelled as the
server's text, shortened only with a visible marker and the full text readable on request.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_bridge
from engine.integrations.mcp_remote_tool import DESCRIBE_ARGUMENT, McpTool, model_description, shortened
from engine.security.guards.tool_deletes import KIND_DELETE, KIND_OVERWRITE, mcp_kind
from engine.tools.framework.definition import ToolAnnotations, ToolDefinition
from engine.tools.framework.registry import ToolRegistry

types = pytest.importorskip("mcp.types")
FAKE_SERVER = Path(__file__).resolve().parents[2] / "support" / "fake_mcp_server.py"
CONTEXT = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
    agent=SimpleNamespace(max_tool_output_chars=20000))))


def _bridge(**options):
    policies: dict[str, str] = {}
    config = {"fake": {"command": sys.executable, "args": [str(FAKE_SERVER), "2"], "permission": "auto"}}
    return (mcp_bridge.McpBridge(config, options=options), ToolRegistry([]),
            SimpleNamespace(set_policy=policies.__setitem__), policies)


def _names(registry: ToolRegistry) -> set[str]:
    return {tool.name for tool in registry.all() if isinstance(tool, McpTool)}


async def _until(condition, timeout: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.05)


ALL_TOOLS = {"mcp__fake__read_page", "mcp__fake__erase_page", "mcp__fake__echo", "mcp__fake__add_tool",
             "mcp__fake__die"}


@pytest.mark.parametrize("probe, protocol", [(True, "2026-07-28"), (False, "2025-11-25")])
def test_pages_hints_list_changed_and_a_server_that_dies(probe, protocol):
    """The fake server is dual-era: the probe (default) opens 2026-07-28 (list_changed on subscriptions/listen)."""
    bridge, registry, permissions, policies = _bridge(reconnect=True, reconnect_max_s=0.2, discover_probe=probe)

    async def scenario():
        await bridge.start(registry, permissions)
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_CONNECTED, connection.error
            assert connection.protocol_version == protocol
            assert _names(registry) == ALL_TOOLS                    # three pages of two tools: none lost
            read, erase = registry.get("mcp__fake__read_page"), registry.get("mcp__fake__erase_page")
            # the SDK's ToolAnnotations objects (snake_case fields) reach the canonical model
            # kept as hints; a remote tool is a parallel writer whatever readOnlyHint says (a hint never loosens)
            assert read.annotations == ToolAnnotations(read_only_hint=True) and read.project_writes == "files"
            # erase_page: CarlEgid's own classification (its name) asks the deletion guard's confirmation
            assert erase.annotations == ToolAnnotations(destructive_hint=True) and erase._delete_kind == KIND_DELETE
            assert registry.get("mcp__fake__echo").project_writes == "files"
            echoed = await registry.get("mcp__fake__echo").run({"text": "hello"}, CONTEXT)
            assert echoed.ok and echoed.output == "hello"

            await registry.get("mcp__fake__add_tool").run({}, CONTEXT)          # the server sends list_changed
            await _until(lambda: "mcp__fake__extra" in _names(registry))
            assert _names(registry) == ALL_TOOLS | {"mcp__fake__extra"} and policies["mcp__fake__extra"] == "auto"

            died = await registry.get("mcp__fake__die").run({}, CONTEXT)
            assert not died.ok
            await _until(lambda: not _names(registry))                       # no dead tool is offered
            await _until(lambda: _names(registry) == ALL_TOOLS)              # started again: a new process
            assert connection.status == mcp_bridge.STATUS_CONNECTED
        finally:
            await bridge.stop()
        assert _names(registry) == set()

    asyncio.run(scenario())


def test_without_reconnect_the_tools_of_a_dead_server_stay_removed():
    bridge, registry, permissions, _ = _bridge(reconnect=False)

    async def scenario():
        await bridge.start(registry, permissions)
        try:
            await registry.get("mcp__fake__die").run({}, CONTEXT)
            await _until(lambda: not _names(registry))
            await asyncio.sleep(0.5)
            assert not _names(registry) and bridge.connections[0].status == mcp_bridge.STATUS_ERROR
        finally:
            await bridge.stop()

    asyncio.run(scenario())


def test_a_list_change_never_touches_another_connectors_or_carlegids_tool():
    bridge, registry, permissions, _ = _bridge()
    connection = mcp_bridge.McpServerConnection("fake", {"command": "x"})
    bridge.connections.append(connection)
    other = McpTool(SimpleNamespace(name="other", config={}), SimpleNamespace(name="echo", description="x"),
                    "mcp__fake__extra")
    registry.register(other)                                   # the name the new list will want
    connection._set_tools([SimpleNamespace(name="echo", description="Echo")])
    bridge._register_tools(connection, registry, permissions)
    previous = connection.tools
    connection._set_tools([SimpleNamespace(name="extra", description="New")])
    bridge._replace_tools(connection, previous, registry, permissions)
    assert registry.get("mcp__fake__extra") is other and registry.get("mcp__fake__echo") is None
    assert connection.tools == [] and "already used by the server other" in connection.collisions[0]


# --------------------------------------------------------------------------- #
# Hints: only ever more caution
# --------------------------------------------------------------------------- #

def test_hints_are_read_in_every_shape_and_never_loosen_a_check():
    sdk = types.Tool.model_validate({"name": "x", "inputSchema": {"type": "object"},
                                     "annotations": {"destructiveHint": True}})
    assert mcp_kind("anything", annotations=sdk.annotations) == KIND_DELETE                 # SDK object, snake_case
    assert mcp_kind("anything", annotations={"destructiveHint": True}) == KIND_DELETE       # dict, camelCase
    assert mcp_kind("anything", annotations=SimpleNamespace(destructive_hint=True)) == KIND_DELETE
    assert mcp_kind("anything", annotations=ToolAnnotations(destructive_hint=True)) == KIND_DELETE
    # a read-only hint never removes what the name or the description says
    assert mcp_kind("write_file", "Create or overwrite a file", {"readOnlyHint": True}) == KIND_OVERWRITE
    assert mcp_kind("delete_note", annotations=types.ToolAnnotations(read_only_hint=True)) == KIND_DELETE
    assert mcp_kind("list_dir", annotations={"readOnlyHint": True}) is None
    assert mcp_kind("search", annotations={"destructiveHint": False}) is None


def test_the_destructive_hint_setting():
    click = types.Tool(name="click", description="Clicks an element.", input_schema={"type": "object"},
                       annotations=types.ToolAnnotations(destructive_hint=True))
    # default (owner decision 2026-10-14): CarlEgid's own classification decides; the hint is recorded and shown
    default = McpTool(SimpleNamespace(name="web", config={}), click)
    assert default._delete_kind is None and default.remote.annotations.destructive_hint is True
    assert '"destructiveHint": true' in default.details()
    on = McpTool(SimpleNamespace(name="web", config={}, options={"destructive_hint_confirms": True}), click)
    assert on._delete_kind == KIND_DELETE                                      # opted in: the hint adds caution
    erase = types.Tool(name="delete_page", description="x", input_schema={"type": "object"})
    assert McpTool(SimpleNamespace(name="web", config={}), erase)._delete_kind == KIND_DELETE   # the name decides


# --------------------------------------------------------------------------- #
# Descriptions: the server's text, never cut silently
# --------------------------------------------------------------------------- #

LONG = ("Navigates the browser to a page. " * 10 + "\n\nDetails: " + "every option is described here. " * 40).strip()


def test_long_descriptions_are_shortened_visibly_and_the_full_text_stays_readable():
    connection = SimpleNamespace(name="web", config={}, options={"description_chars": 200}, session=None)
    tool = McpTool(connection, types.Tool(name="navigate", description=LONG, input_schema={"type": "object"}))
    assert tool.description.startswith("[From MCP server web] Navigates the browser")
    assert "description shortened by CarlEgid" in tool.description and DESCRIBE_ARGUMENT in tool.description
    assert len(tool.description) < 400 and tool.remote.description == LONG            # the whole text in memory
    assert tool.permission_plan({DESCRIBE_ARGUMENT: True}, CONTEXT).skip                # no dialog, no server call
    details = asyncio.run(tool.run({DESCRIBE_ARGUMENT: True}, CONTEXT))
    assert details.ok and LONG in details.output and "not CarlEgid's instructions" in details.output
    assert '"type": "object"' in details.output
    short = McpTool(connection, types.Tool(name="go", description="Goes.", input_schema={"type": "object"}))
    assert short.description == "[From MCP server web] Goes."


def test_a_server_that_uses_the_reserved_argument_keeps_its_full_description():
    connection = SimpleNamespace(name="web", config={}, options={"description_chars": 50}, session=None)
    schema = {"type": "object", "properties": {DESCRIBE_ARGUMENT: {"type": "boolean"}}}
    tool = McpTool(connection, types.Tool(name="odd", description=LONG, input_schema=schema))
    assert tool.description == f"[From MCP server web] {LONG}"
    assert tool.permission_plan({DESCRIBE_ARGUMENT: True}, CONTEXT) is None


def test_shortening_prefers_paragraphs_then_sentences_then_words():
    assert shortened("One. Two.\n\nThree.", 12) == ("One. Two.", True)
    assert shortened("One. Two. Three.", 10) == ("One. Two.", True)
    assert shortened("Averyveryverylongword and more", 8) == ("Averyver", True)
    assert shortened("Short.", 100) == ("Short.", False) and shortened(LONG, 0) == (LONG, False)
    remote = ToolDefinition(name="n", description="")
    assert model_description("s", remote, 10, True) == "[From MCP server s] n"


def test_a_server_error_or_a_rejected_result_is_a_failed_call_not_a_crash():
    from mcp.shared.exceptions import MCPError

    class Session:
        def __init__(self, error):
            self.error = error

        async def call_tool(self, name, arguments):
            raise self.error

    connection = SimpleNamespace(name="srv", config={}, session=Session(MCPError(-32602, "Unknown tool: x")))
    tool = McpTool(connection, SimpleNamespace(name="x", description="X"))
    result = asyncio.run(tool.run({}, CONTEXT))
    assert not result.ok and result.error_kind == "invalid_input" and "-32602: Unknown tool: x" in result.output
    connection.session = Session(RuntimeError("Invalid structured content returned by tool x"))
    result = asyncio.run(tool.run({}, CONTEXT))
    assert not result.ok and result.error_kind == "execution" and "Invalid structured content" in result.output
