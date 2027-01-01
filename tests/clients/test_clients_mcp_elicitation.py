"""
`carlegid mcp-serve`'s permission dialog answered by the official MCP client SDK (`mcp`, skipped when not installed),
offline: the real CLI server over stdio (tests/support/mcp_serve_double.py), its `guarded` tool asks a permission and
the SDK's elicitation callback answers. Every answer but an explicit, known choice is a DENY (mcp_serve._permission):

    accept allow_once / allow_always   the call runs (allow_always: not offered at 2026-07-28, so denied there)
    accept deny / an unknown choice    denied
    decline, cancel                    denied
At 2025-06-18 and 2025-11-25 through elicitation/create (ClientSession), at 2026-07-28 through the input_required
result the SDK's Client driver answers with the same callback (mcp_modern: "Allow once" and "Deny" only).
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

DOUBLE = Path(__file__).resolve().parents[2] / "tests" / "support" / "mcp_serve_double.py"

# (the client's answer, the decision the engine receives; None = the call runs)
ANSWERS = (
    (("accept", "allow_once"), None),
    (("accept", "allow_always"), None),
    (("accept", "deny"), "deny"),
    (("accept", "run_as_root"), "deny"),           # not one of the offered choices
    (("decline", None), "deny"),
    (("cancel", None), "deny"),
)


class Answers:
    """The elicitation callback: the next scripted answer, and what was asked."""

    def __init__(self):
        self.queue, self.asked = [answer for answer, _ in ANSWERS], []

    async def __call__(self, context, params):
        self.asked.append(params)
        action, decision = self.queue.pop(0)
        return types.ElicitResult(action=action, content={"decision": decision} if decision else None)


async def _every_answer(call, answers: Answers, offered: tuple = ("allow_once", "allow_always", "deny")) -> None:
    for (action, chosen), denied in ANSWERS:
        if action == "accept" and denied is None and chosen not in offered:
            denied = "deny"                        # a choice this revision does not offer
        result = await call("guarded", {"text": "ok"})
        if denied is None:
            assert not result.is_error and result.content[0].text == "ok", (action, chosen)
        else:
            assert result.is_error and f"DENIED ({denied})" in result.content[0].text, (action, chosen)
    assert len(answers.asked) == len(ANSWERS) and not answers.queue
    assert all(params.message == "Echo it?" for params in answers.asked)


def _choices(schema: dict) -> list[str]:
    decision = schema["properties"]["decision"]
    return [item["const"] for item in decision["oneOf"]] if "oneOf" in decision else list(decision["enum"])


@pytest.mark.parametrize("version", ["2025-06-18", "2025-11-25"])
def test_elicitation_create_every_answer(version):
    answers = Answers()

    async def scenario():
        parameters = StdioServerParameters(command=sys.executable, args=[str(DOUBLE)])
        async with stdio_client(parameters) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream, elicitation_callback=answers) as session:
                result = await session.send_request(types.InitializeRequest(params=types.InitializeRequestParams(
                    protocol_version=version, capabilities=types.ClientCapabilities(
                        elicitation=types.ElicitationCapability()),
                    client_info=types.Implementation(name="elicitation-test", version="1"))), types.InitializeResult)
                session.adopt(result)
                await session.send_notification(types.InitializedNotification())
                assert result.protocol_version == version
                await _every_answer(session.call_tool, answers)

    anyio.run(scenario)
    schema = answers.asked[0].requested_schema
    assert schema["required"] == ["decision"]
    assert _choices(schema) == ["allow_once", "allow_always", "deny"]
    assert ("oneOf" in schema["properties"]["decision"]) is (version >= "2025-11-25")   # titled enum from 2025-11-25


def test_input_required_every_answer_at_2026_07_28():
    answers = Answers()

    async def scenario():
        parameters = StdioServerParameters(command=sys.executable, args=[str(DOUBLE)])
        async with Client(parameters, elicitation_callback=answers) as client:
            assert client.session.protocol_version == "2026-07-28"
            await _every_answer(client.call_tool, answers, offered=("allow_once", "deny"))

    anyio.run(scenario)
    assert _choices(answers.asked[0].requested_schema) == ["allow_once", "deny"]
