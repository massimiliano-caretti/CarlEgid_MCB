"""
(d) The example tools through `carlegid mcp-serve`, in process: the CLI's real McpServer (integrations/cli/
carlegid_cli/mcp_serve.py) speaks JSON-RPC; the HTTP hop to the engine is replaced by EngineSide, which answers with
the same engine functions the routes call (engine/api/routes/integrations/mcp_serve.py: mcp_server.describe /
exposed_tools for GET /api/mcp-serve/tools, mcp_server.run_call + result_event for POST /api/mcp-serve/call).
So the descriptor, the strict argument check, the permission path, the audit and the structured result are the
engine's own; only the transport is skipped.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "integrations" / "cli") not in sys.path:
    sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli.mcp_serve import McpServer  # noqa: E402

from engine.core import stream_events  # noqa: E402
from engine.integrations import mcp_server  # noqa: E402


class EngineSide:
    """What the CLI asks the engine, answered in process by the engine's own mcp_server functions."""

    def __init__(self, services):
        self.services = services

    def get(self, path: str) -> dict:
        assert path == "/api/mcp-serve/tools", path
        return {"tools": mcp_server.describe(mcp_server.exposed_tools(self.services)),
                "revision_2026": bool(mcp_server.serve_options(self.services.settings).get("revision_2026"))}

    def list_projects(self) -> list:
        return []

    def create_conversation(self, model=None, project_id=None) -> dict:
        return self.services.conversations.create_conversation()

    def set_code_folder(self, conversation_id, folder) -> dict:
        return {}

    def patch(self, path, body) -> dict:
        return {}

    def post(self, path, body) -> dict:
        return {"cancelled": False}

    def resolve_permission(self, request_id, decision) -> None:
        return None

    def stream_chat(self, body: dict, path: str = "/api/chat"):
        assert path == "/api/mcp-serve/call", path
        conversation = self.services.conversations.get_conversation(body["conversation_id"])
        events: list[dict] = []

        async def emit(event: stream_events.StreamEvent) -> None:
            events.append({"type": event.type, **(event.data or {})})

        result = asyncio.run(mcp_server.run_call(self.services, conversation, None, body["name"], body["arguments"],
                                                 emit))
        yield from (event for event in events if event["type"] == "permission_request")
        yield {"type": "tool_result", **mcp_server.result_event(body["name"], result)}


def session(services, version: str = "2025-11-25") -> tuple[McpServer, list[dict]]:
    """An initialized McpServer over EngineSide and the list its JSON-RPC answers are written to."""
    written: list[dict] = []
    server = McpServer(lambda: EngineSide(services), str(ROOT), write=lambda line: written.append(json.loads(line)),
                       err=io.StringIO(), permission_timeout=5.0)
    request(server, written, 0, "initialize", {"protocolVersion": version, "capabilities": {},
                                               "clientInfo": {"name": "example", "version": "1"}})
    return server, written


def request(server: McpServer, written: list[dict], request_id: int, method: str, params: dict | None = None) -> dict:
    """One JSON-RPC request; its answer (result or error)."""
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}))
    server.join()
    return next(message for message in written if message.get("id") == request_id and "method" not in message)
