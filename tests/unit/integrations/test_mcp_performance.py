"""
MCP performance (block B, the owner 2026-11-27): calls of one remote session answer together (engine/integrations/
mcp_web.py), and a remote tool its server marks read-only and not destructive is a concurrent read for the scheduling
of one answer only (engine/integrations/mcp_remote_tool.py concurrent_read): never a permission.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

from engine.integrations import mcp_web
from engine.integrations.mcp_remote_tool import McpTool


class SlowSession:
    """A remote session whose calls take 0.2 s each; records how many answer at the same time."""

    def __init__(self):
        self.now, self.most = 0, 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def initialize(self):
        return None

    async def call_tool(self, name, arguments, read_timeout_seconds=None):
        self.now += 1
        self.most = max(self.most, self.now)
        await asyncio.sleep(0.2)
        self.now -= 1
        if name == "broken":                                     # the server's JSON-RPC error: the session lives on
            raise type("McpError", (Exception,), {"error": SimpleNamespace(code=-32000, message="tool failed")})()
        return f"{name} done"


def test_calls_of_one_remote_session_answer_together(monkeypatch):
    session = SlowSession()

    @asynccontextmanager
    async def client(url):
        yield (None, None)

    import mcp
    import mcp.client.streamable_http as transport

    monkeypatch.setattr(transport, "streamable_http_client", client)
    monkeypatch.setattr(mcp, "ClientSession", lambda read, write, read_timeout_seconds=None: session)
    remote = mcp_web.RemoteMcp("https://search.example/mcp", label="search")

    async def four():
        started = time.monotonic()
        results = await asyncio.gather(*(remote.call(name, {}) for name in ("a", "b", "broken", "c")),
                                       return_exceptions=True)
        remote.close()
        return results, time.monotonic() - started

    results, seconds = asyncio.run(four())
    assert results[0] == "a done" and results[1] == "b done" and results[3] == "c done"
    assert getattr(results[2], "error", None) is not None       # one call's failure reaches only its caller
    assert session.most == 4 and seconds < 0.6                  # together: about one call's time, not four


def _tool(hints=None, **options):
    annotations = SimpleNamespace(**{"readOnlyHint": None, "destructiveHint": None, **(hints or {})})
    connection = SimpleNamespace(name="docs", config={"command": "x"}, options=options)
    return McpTool(connection, SimpleNamespace(name="search_pages", description="Searches the pages",
                                               inputSchema={}, annotations=annotations))


def test_a_read_only_hint_schedules_the_call_with_other_reads_but_grants_nothing():
    reader = _tool({"readOnlyHint": True})
    assert reader.concurrent_read is True and reader.read_only is False        # scheduling only, never a permission
    assert _tool({"readOnlyHint": True, "destructiveHint": True}).concurrent_read is False
    assert _tool({"readOnlyHint": None}).concurrent_read is False
    assert _tool({"readOnlyHint": True}, parallel_reads=False).concurrent_read is False   # a server not trusted


def test_the_parallel_plan_puts_hinted_reads_together_only_without_a_dialog():
    from engine.agents.loop import parallel_calls

    reader = _tool({"readOnlyHint": True})
    plain = _tool()
    loop = SimpleNamespace(_tools={"r": reader, "p": plain}, _runs_without_dialog=lambda call, writes=False: True)
    assert parallel_calls.classify(loop, {"name": "r", "arguments": {}})[0] == parallel_calls.READ
    assert parallel_calls.classify(loop, {"name": "p", "arguments": {}})[0] == parallel_calls.SERIAL
    loop._runs_without_dialog = lambda call, writes=False: False                # it would ask: alone
    assert parallel_calls.classify(loop, {"name": "r", "arguments": {}})[0] == parallel_calls.SERIAL


def test_progress_keeps_a_long_call_alive_and_silence_ends_it():
    import pytest

    from engine.integrations import mcp_remote_tool as remote

    async def reporting(alive, beats):
        for _ in range(beats):                       # a progress every 0.05 s, a timeout of 0.12 s
            await asyncio.sleep(0.05)
            alive["at"] = time.monotonic()
        return "finished"

    alive = {"at": time.monotonic()}
    assert asyncio.run(remote.until_quiet(reporting(alive, 6), 0.12, alive)) == "finished"   # 0.3 s > the timeout

    async def silent():
        await asyncio.sleep(1)

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(remote.until_quiet(silent(), 0.1, {"at": time.monotonic()}))
    cap = remote.MAX_CALL_S
    remote.MAX_CALL_S = 0.15                         # a server reporting forever still ends at the cap
    try:
        alive = {"at": time.monotonic()}
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(remote.until_quiet(reporting(alive, 20), 0.12, alive))
    finally:
        remote.MAX_CALL_S = cap
