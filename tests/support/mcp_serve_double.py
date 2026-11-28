"""
`carlegid mcp-serve` (the real McpServer of integrations/cli/carlegid_cli/mcp_serve.py) over stdio, with an engine
double that uses the engine's own checks (engine/agents/loop/argument_check.py strict_refusal and structured_check,
strict as for MCP) and MCP-side functions (engine/integrations/mcp_server.py: describe, structured_result,
result_event) on a few test tools. Run as a script; the interoperability tests drive it with the
official `mcp` SDK client (tests/clients/test_clients_mcp_interop.py).

Test tools: echo(text) read-only; weather() with an output schema and a conforming structured result; broken() with an
output schema and a result that does not follow it; guarded() asks a permission first (elicitation); slow() runs until
POST /api/mcp-serve/cancel stops it. The engine double says revision_2026 on (2026-07-28 served too).
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "integrations" / "cli")]

from engine.agents.loop import argument_check  # noqa: E402
from engine.integrations import mcp_server  # noqa: E402
from engine.tools.framework.base import ERROR_PROTOCOL, Tool, ToolResult  # noqa: E402
from engine.tools.framework.definition import ToolAnnotations  # noqa: E402
from carlegid_cli.mcp_serve import McpServer  # noqa: E402

WEATHER_SCHEMA = {"type": "object", "properties": {"temperature": {"type": "number"}, "conditions": {"type": "string"}},
                  "required": ["temperature", "conditions"]}


class Echo(Tool):
    name, title, read_only = "echo", "Echo", True
    description = "Returns the text it is given."
    input_schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}

    async def run(self, arguments, context):
        return ToolResult(arguments["text"])


class Weather(Tool):
    name, read_only, output_schema = "weather", True, WEATHER_SCHEMA
    description = "Current weather."
    input_schema = {"type": "object", "properties": {}}
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)

    async def run(self, arguments, context):
        return ToolResult("22.5 degrees, cloudy", structured={"temperature": 22.5, "conditions": "cloudy"})


class Broken(Weather):
    name = "broken"

    async def run(self, arguments, context):
        return ToolResult('{"temperature": "warm"}')


class Guarded(Echo):
    name, title, read_only = "guarded", None, False
    description = "Asks a permission, then echoes."


class Slow(Echo):
    name, title = "slow", None
    description = "Runs until it is cancelled."
    input_schema = {"type": "object", "properties": {}}


TOOLS = {tool.name: tool for tool in (Echo(), Weather(), Broken(), Guarded(), Slow())}


class EngineDouble:
    """What the CLI asks the engine, answered like engine/api/routes/integrations/mcp_serve.py would."""

    def __init__(self):
        self.decisions: dict[str, str] = {}
        self.decided = threading.Event()
        self.cancelled = threading.Event()

    def get(self, path):
        return {"tools": mcp_server.describe(TOOLS), "revision_2026": True}

    def list_projects(self):
        return []

    def create_conversation(self, model=None, project_id=None):
        return {"id": "c1"}

    def set_code_folder(self, conversation_id, folder):
        return {}

    def patch(self, path, body):
        return {}

    def post(self, path, body):
        assert path == "/api/mcp-serve/cancel" and body["call_id"]
        self.cancelled.set()
        return {"cancelled": True}

    def resolve_permission(self, request_id, decision):
        self.decisions[request_id] = decision
        self.decided.set()

    def stream_chat(self, body, path="/api/chat"):
        import asyncio

        name, arguments = body["name"], body["arguments"]
        tool = TOOLS.get(name)
        if tool is None:
            result = ToolResult.failure(f"Unknown tool: {name}", ERROR_PROTOCOL)
        else:
            call = {"arguments": dict(arguments)}
            refused = argument_check.strict_refusal(tool, call)          # the loop's check, strict as for MCP
            arguments = call["arguments"]
            if refused is not None:
                result = refused
            elif name == "guarded":
                yield {"type": "permission_request", "request_id": "p1", "tool": name, "summary": "Echo it?"}
                self.decided.wait(30)                    # the engine waits for the answer (2026-07-28: a later request)
                self.decided.clear()
                decision = self.decisions.pop("p1", None)
                result = ToolResult(arguments["text"]) if decision in ("allow_once", "allow_always") else \
                    ToolResult.failure(f"DENIED ({decision})")      # the decision the CLI sent, for the tests
            elif name == "slow":
                self.cancelled.wait(30)
                result = ToolResult.failure("the call was cancelled by the MCP client")
            else:
                ran = argument_check.structured_check(tool, call, asyncio.run(tool.run(arguments, None)),
                                                      mcp_server.DirectCall.output_validation)
                result = mcp_server.structured_result(tool, ran, arguments)
        yield {"type": "tool_result", **mcp_server.result_event(name, result)}
        yield {"type": "done"}


def main() -> int:
    out = sys.stdout
    sys.stdout = sys.stderr                              # nothing but protocol messages on stdout

    def write(line: str) -> None:
        out.write(line + "\n")
        out.flush()

    engine = EngineDouble()
    server = McpServer(lambda: engine, str(ROOT), write=write, permission_timeout=10)
    return server.serve(sys.stdin)


if __name__ == "__main__":
    raise SystemExit(main())
