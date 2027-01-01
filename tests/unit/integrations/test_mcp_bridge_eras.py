"""
The MCP bridge and the protocol eras (engine/integrations/mcp_client_era.py): a server that speaks ONLY 2026-07-28
(tests/support/fake_mcp_modern_server.py) is reached through the server/discover probe and every request carries the
per-request _meta; without the probe it is not reachable (as before). A Streamable HTTP server
(tests/support/fake_mcp_server.py in its http mode, a subprocess of the test stopped by its PID) that dies is noticed by
the periodic check, its tools are removed at once and come back when it answers again; without the check they stay
offered, unless a 2026-07-28 subscriptions/listen stream is open (its failed reopening ends the session: measured
2026-10-15 with SDK 2.3.0, the tests below pin both cases).
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_bridge
from engine.integrations.mcp_remote_tool import McpTool
from engine.tools.framework.registry import ToolRegistry

pytest.importorskip("mcp.client._probe")                  # an SDK with the 2026-07-28 revision
SUPPORT = Path(__file__).resolve().parents[2] / "support"
MODERN_SERVER = SUPPORT / "fake_mcp_modern_server.py"
FAKE_SERVER = SUPPORT / "fake_mcp_server.py"
CONTEXT = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
    agent=SimpleNamespace(max_tool_output_chars=20000))))
PERMISSIONS = SimpleNamespace(set_policy=lambda name, policy: None)
ALL_TOOLS = {"mcp__fake__read_page", "mcp__fake__erase_page", "mcp__fake__echo", "mcp__fake__add_tool",
             "mcp__fake__die"}


def _names(registry: ToolRegistry) -> set[str]:
    return {tool.name for tool in registry.all() if isinstance(tool, McpTool)}


async def _until(condition, timeout: float = 20.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.05)


def _modern(tmp_path, **options):
    log = tmp_path / "requests.jsonl"
    config = {"modern": {"command": sys.executable, "args": [str(MODERN_SERVER), str(log)], "permission": "auto"}}
    return mcp_bridge.McpBridge(config, options=options), ToolRegistry([]), log


def test_a_server_that_speaks_only_2026_07_28_is_reached_through_the_probe(tmp_path):
    bridge, registry, log = _modern(tmp_path)

    async def scenario():
        await bridge.start(registry, PERMISSIONS)
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_CONNECTED, connection.error
            assert connection.protocol_version == "2026-07-28" and _names(registry) == {"mcp__modern__echo"}
            echoed = await registry.get("mcp__modern__echo").run({"text": "hi"}, CONTEXT)
            assert echoed.ok and echoed.output == "hi"
        finally:
            await bridge.stop()

    asyncio.run(scenario())
    sent = [json.loads(line) for line in log.read_text().splitlines()]
    requests = [message for message in sent if "id" in message]
    assert requests[0]["method"] == "server/discover"                    # the probe comes first
    assert [message["method"] for message in requests[1:]] == ["tools/list", "tools/call"]
    assert all(message["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
               and "io.modelcontextprotocol/clientCapabilities" in message["params"]["_meta"] for message in requests)


def test_without_the_probe_a_modern_only_server_is_not_reachable(tmp_path):
    bridge, registry, _ = _modern(tmp_path, discover_probe=False)

    async def scenario():
        await bridge.start(registry, PERMISSIONS)
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_ERROR and "2026-07-28" in connection.error
            assert not _names(registry)
        finally:
            await bridge.stop()

    asyncio.run(scenario())


def test_diagnose_reports_the_era(tmp_path):
    config = {"command": sys.executable, "args": [str(MODERN_SERVER)]}
    report = asyncio.run(mcp_bridge.diagnose_server("modern", config, timeout=30))
    assert report["ok"], report
    assert report["server"] == {"name": "modern-only", "version": "1.0", "protocol": "2026-07-28"}
    assert report["tools"] == ["echo"]


# --------------------------------------------------------------------------- #
# A Streamable HTTP server that dies
# --------------------------------------------------------------------------- #

def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _start_http(port: int) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, str(FAKE_SERVER), "2", "http", str(port)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return process
        except OSError:
            assert process.poll() is None, "the HTTP test server did not start"
            time.sleep(0.1)
    process.kill()
    raise AssertionError("the HTTP test server did not open its port")


def _stop(process: subprocess.Popen | None) -> None:
    if process is not None and process.poll() is None:
        process.kill()                                    # our own subprocess, by its PID
        process.wait(10)


@pytest.mark.parametrize("probe, protocol", [(True, "2026-07-28"), (False, "2025-11-25")])
def test_a_streamable_http_server_that_dies_is_detected_and_comes_back(probe, protocol):
    port = _free_port()
    servers = [_start_http(port)]
    options = {"http_check_s": 0.3, "reconnect": True, "reconnect_max_s": 0.3, "reconnect_attempts": 100,
               "discover_probe": probe}
    bridge = mcp_bridge.McpBridge({"fake": {"url": f"http://127.0.0.1:{port}/mcp", "permission": "auto"}},
                                  options=options)
    registry = ToolRegistry([])

    async def scenario():
        await bridge.start(registry, PERMISSIONS)
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_CONNECTED, connection.error
            assert connection.protocol_version == protocol and _names(registry) == ALL_TOOLS
            echo = registry.get("mcp__fake__echo")
            assert (await echo.run({"text": "hi"}, CONTEXT)).output == "hi"
            _stop(servers[0])
            failed = await echo.run({"text": "again"}, CONTEXT)        # a failed call, never an exception
            assert not failed.ok
            await _until(lambda: not _names(registry))                # no dead tool is offered
            assert connection.status in (mcp_bridge.STATUS_STARTING, mcp_bridge.STATUS_ERROR)
            servers.append(_start_http(port))                          # the server is back
            await _until(lambda: _names(registry) == ALL_TOOLS)
            assert connection.status == mcp_bridge.STATUS_CONNECTED
            assert (await registry.get("mcp__fake__echo").run({"text": "back"}, CONTEXT)).output == "back"
        finally:
            await bridge.stop()

    try:
        asyncio.run(scenario())
    finally:
        for server in servers:
            _stop(server)


@pytest.mark.parametrize("probe, listen", [(False, True), (True, False)])
def test_without_the_check_a_dead_http_server_keeps_its_tools(probe, listen):
    """
    What http_check_s fixes: over HTTP with no long-lived stream open (a handshake-era session, or a 2026-07-28 one
    without a subscriptions/listen stream) nothing ends the session until a request fails.
    """
    port = _free_port()
    server = _start_http(port)
    options = {"http_check_s": 0, "reconnect": False, "discover_probe": probe, "follow_list_changed": listen}
    bridge = mcp_bridge.McpBridge({"fake": {"url": f"http://127.0.0.1:{port}/mcp", "permission": "auto"}},
                                  options=options)
    registry = ToolRegistry([])

    async def scenario():
        await bridge.start(registry, PERMISSIONS)
        try:
            assert _names(registry) == ALL_TOOLS
            _stop(server)
            await asyncio.sleep(1.5)
            assert _names(registry) == ALL_TOOLS                      # still offered, although the server is gone
            assert bridge.connections[0].status == mcp_bridge.STATUS_CONNECTED
        finally:
            await bridge.stop()

    try:
        asyncio.run(scenario())
    finally:
        _stop(server)


def test_without_the_check_an_open_listen_stream_still_notices_a_dead_http_server():
    """
    At 2026-07-28 with follow_list_changed the subscriptions/listen stream is a long-lived request: when the server
    dies the SDK's Streamable HTTP transport fails to reopen it (ConnectError) and that error ends the session, so
    the tools are removed even with http_check_s = 0. The check still matters for the sessions without that stream.
    """
    port = _free_port()
    server = _start_http(port)
    bridge = mcp_bridge.McpBridge({"fake": {"url": f"http://127.0.0.1:{port}/mcp", "permission": "auto"}},
                                  options={"http_check_s": 0, "reconnect": False, "discover_probe": True,
                                           "follow_list_changed": True})
    registry = ToolRegistry([])

    async def scenario():
        await bridge.start(registry, PERMISSIONS)
        try:
            (connection,) = bridge.connections
            assert connection.protocol_version == "2026-07-28" and _names(registry) == ALL_TOOLS
            _stop(server)
            await _until(lambda: not _names(registry), timeout=10)    # no dead tool is offered
            assert connection.status == mcp_bridge.STATUS_ERROR
        finally:
            await bridge.stop()

    try:
        asyncio.run(scenario())
    finally:
        _stop(server)
