"""engine/integrations/mcp_breaker.py: a failing MCP server is refused at once for a while, one trial call decides."""

from __future__ import annotations

import pytest

from engine.integrations import mcp_breaker as B


@pytest.fixture
def clock():
    now = [1000.0]
    B.forget(lambda: now[0])
    yield now
    B.forget()


def test_two_failures_in_a_row_open_then_a_trial_closes(clock):
    assert B.acquire("s") == 0
    B.record("s", failed=True)
    assert B.state("s") == B.CLOSED                      # one failure: still called
    assert B.acquire("s") == 0
    B.record("s", failed=True)
    assert B.state("s") == B.OPEN and B.acquire("s") == pytest.approx(B.WAIT_S)
    clock[0] += B.WAIT_S
    assert B.state("s") == B.HALF_OPEN
    assert B.acquire("s") == 0                            # the trial
    assert B.acquire("s") > 0                             # a second call waits for the trial
    B.record("s", failed=False)
    assert B.state("s") == B.CLOSED and B.acquire("s") == 0


def test_a_failed_trial_doubles_the_wait_up_to_the_maximum(clock):
    for _ in range(B.CONSECUTIVE):
        B.record("s", failed=True)
    waits = []
    for _ in range(6):
        clock[0] += B.WAIT_MAX_S
        assert B.acquire("s") == 0
        B.record("s", failed=True)
        waits.append(B.blocked_for("s"))
    assert waits[0] == pytest.approx(2 * B.WAIT_S) and waits[-1] == pytest.approx(B.WAIT_MAX_S)


def test_a_failure_rate_opens_and_successes_reset_the_streak(clock):
    for failed in (True, False, True, False):
        B.record("s", failed=failed)
    assert B.state("s") == B.OPEN                         # 2 of 4 failed (RATE 0.5, MIN_CALLS 4)
    B.forget(lambda: clock[0])
    for failed in (True, False, False, False, True, False):
        B.record("s", failed=failed)
    assert B.state("s") == B.CLOSED


def test_a_trial_that_says_nothing_is_released(clock):
    for _ in range(B.CONSECUTIVE):
        B.record("s", failed=True)
    clock[0] += B.WAIT_S
    assert B.acquire("s") == 0
    B.release("s")                                        # refused by the person: another call may try
    assert B.acquire("s") == 0
    assert B.summary("other") == {"state": B.CLOSED, "retry_in_s": 0}


def test_a_dead_server_is_refused_at_once_and_hidden_from_find_tools(services, clock):
    """Two transport failures, then the third call never reaches the server (no CALL_TIMEOUT_S wait)."""
    import asyncio
    from types import SimpleNamespace

    from engine.integrations.mcp_remote_tool import McpTool
    from engine.tools.framework.access_guard import unavailable_reason
    from engine.tools.framework.base import ToolContext

    attempts = []

    class Dead:
        async def call_tool(self, name, arguments, **extra):
            attempts.append(name)
            raise ConnectionError("connection reset")

    class Answers:
        async def call_tool(self, name, arguments, **extra):
            attempts.append(name)
            raise type("McpError", (Exception,), {"error": SimpleNamespace(code=-32602, message="bad args")})()

    connection = SimpleNamespace(name="maps", config={"url": "https://maps.example/mcp"}, session=Dead())
    tool = McpTool(connection, SimpleNamespace(name="route", description="Route", inputSchema={}))

    async def emit(event):
        pass

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    run = lambda: asyncio.run(tool.run({}, context))                 # noqa: E731
    assert not run().ok and not run().ok and len(attempts) == 2
    refused = run()
    assert not refused.ok and "not answering" in refused.output and len(attempts) == 2
    assert "not answering" in (unavailable_reason(tool, context) or "")
    clock[0] += B.WAIT_S
    connection.session = Answers()                                   # it answers again, with a JSON-RPC error
    assert not run().ok and len(attempts) == 3
    assert B.state("maps") == B.CLOSED and unavailable_reason(tool, context) is None
