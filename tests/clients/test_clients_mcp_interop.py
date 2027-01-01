"""
Interoperability of `carlegid mcp-serve` with the official MCP client SDK (`mcp`, skipped when it is not installed):
the real CLI server runs as a subprocess over stdio (tests/support/mcp_serve_double.py: the engine's own MCP-side
functions on test tools) and the SDK's ClientSession talks to it at every protocol version CarlEgid supports:
initialize and version negotiation, tools/list, a successful call, a call with invalid input, an unknown tool, a
structured result the SDK validates against the output schema, a permission asked with elicitation, a cancelled call.
At 2026-07-28 the SDK's Client (mcp 2.3.0 implements the revision: mcp/client/_probe.py, _input_required.py) probes
server/discover, and the permission is asked through an input_required result its driver answers and retries.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")
types = pytest.importorskip("mcp.types")

from mcp import Client, ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp.shared.exceptions import MCPError  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli.mcp_serve import SUPPORTED_VERSIONS  # noqa: E402

DOUBLE = PROJECT_ROOT / "tests" / "support" / "mcp_serve_double.py"


async def _elicit(context, params):
    return types.ElicitResult(action="accept", content={"decision": "allow_once"})


async def _session_at(version: str, scenario) -> None:
    parameters = StdioServerParameters(command=sys.executable, args=[str(DOUBLE)])
    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream, elicitation_callback=_elicit) as session:
            if version == "2025-11-25":
                result = await session.initialize()                    # the SDK's own handshake (its latest)
            else:
                capabilities = types.ClientCapabilities(
                    elicitation=types.ElicitationCapability() if version >= "2025-06-18" else None)
                result = await session.send_request(types.InitializeRequest(params=types.InitializeRequestParams(
                    protocol_version=version, capabilities=capabilities,
                    client_info=types.Implementation(name="interop-test", version="1"))), types.InitializeResult)
                session.adopt(result)
                await session.send_notification(types.InitializedNotification())
            assert result.protocol_version == version
            assert result.capabilities.tools is not None and result.capabilities.tools.list_changed is False
            await scenario(session)


@pytest.mark.parametrize("version", SUPPORTED_VERSIONS)
def test_the_sdk_client_works_at_every_supported_version(version):
    async def scenario(session):
        listing = await session.list_tools()
        tools = {tool.name: tool for tool in listing.tools}
        assert set(tools) == {"echo", "weather", "broken", "guarded", "slow"} and listing.next_cursor is None
        echo, weather = tools["echo"], tools["weather"]
        assert echo.input_schema["required"] == ["text"]
        if version >= "2025-06-18":
            assert echo.title == "Echo" and weather.output_schema["required"] == ["temperature", "conditions"]
        else:
            assert echo.title is None and weather.output_schema is None
        if version >= "2025-03-26":
            assert echo.annotations.read_only_hint is True and echo.annotations.destructive_hint is None
            assert weather.annotations.open_world_hint is True                 # declared by the tool itself
        else:
            assert echo.annotations is None

        done = await session.call_tool("echo", {"text": "hello"})
        assert not done.is_error and done.content[0].text == "hello"

        if version == "2025-11-25":                                       # a tool execution error
            invalid = await session.call_tool("echo", {})
            assert invalid.is_error and "missing required argument `text`" in invalid.content[0].text
        else:                                                             # a protocol error
            with pytest.raises(MCPError) as caught:
                await session.call_tool("echo", {})
            assert caught.value.code == -32602 and "missing required argument `text`" in caught.value.message

        with pytest.raises(MCPError) as caught:
            await session.call_tool("nope", {})
        assert caught.value.code == -32602 and "Unknown tool: nope" in caught.value.message

        structured = await session.call_tool("weather", {})               # the SDK validates it against the schema
        assert not structured.is_error
        if version >= "2025-06-18":
            assert structured.structured_content == {"temperature": 22.5, "conditions": "cloudy"}
        else:
            assert structured.structured_content is None
        broken = await session.call_tool("broken", {})
        assert broken.is_error and "does not match its output schema" in broken.content[0].text

        guarded = await session.call_tool("guarded", {"text": "ok"})
        if version >= "2025-06-18":
            assert not guarded.is_error and guarded.content[0].text == "ok"     # asked and allowed
        else:
            assert guarded.is_error                                     # no elicitation before 2025-06-18: refused

        with anyio.move_on_after(1.0):                                  # the SDK sends notifications/cancelled
            await session.call_tool("slow", {})
        again = await session.call_tool("echo", {"text": "still here"})
        assert again.content[0].text == "still here"

    anyio.run(_session_at, version, scenario)


def test_the_sdk_client_at_2026_07_28():
    """
    The SDK's Client in its default mode ("auto": server/discover probe, fallback to initialize) adopts 2026-07-28
    (the double says revision_2026 on); its multi round-trip driver answers the permission dialog with the elicitation
    callback and retries the call with inputResponses and requestState.
    """
    async def scenario():
        parameters = StdioServerParameters(command=sys.executable, args=[str(DOUBLE)])
        async with Client(parameters, elicitation_callback=_elicit) as client:
            assert client.session.protocol_version == "2026-07-28" and client.session.discover_result is not None
            assert client.session.server_capabilities.tools.list_changed is False
            listing = await client.list_tools()
            assert {tool.name for tool in listing.tools} == {"echo", "weather", "broken", "guarded", "slow"}
            assert listing.ttl_ms == 0 and listing.cache_scope == "private"
            done = await client.call_tool("echo", {"text": "hello"})
            assert not done.is_error and done.content[0].text == "hello" and done.result_type == "complete"
            invalid = await client.call_tool("echo", {})
            assert invalid.is_error and "missing required argument `text`" in invalid.content[0].text
            with pytest.raises(MCPError) as caught:
                await client.call_tool("nope", {})
            assert caught.value.code == -32602
            structured = await client.call_tool("weather", {})
            assert structured.structured_content == {"temperature": 22.5, "conditions": "cloudy"}
            guarded = await client.call_tool("guarded", {"text": "ok"})          # asked through input_required
            assert not guarded.is_error and guarded.content[0].text == "ok"
            with anyio.move_on_after(1.0):                                   # the SDK sends notifications/cancelled
                await client.call_tool("slow", {})
            again = await client.call_tool("echo", {"text": "still here"})
            assert again.content[0].text == "still here"

    anyio.run(scenario)
