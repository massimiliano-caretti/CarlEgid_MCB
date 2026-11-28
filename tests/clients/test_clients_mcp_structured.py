"""
The first wave of structured results (AR-8) through `carlegid mcp-serve` with the official MCP client SDK (`mcp`,
skipped when it is not installed): the CLI's real McpServer over the engine's own mcp_server functions with real
services (tests/support/examples/mcp_example.py EngineSide), connected in process to the SDK's ClientSession by two
memory streams. The SDK reads each tool's outputSchema from tools/list and VALIDATES every structuredContent against
it ("has an output schema but did not return structured content" / a schema violation raise), so a call that
returns here conforms on the client side too.
"""

from __future__ import annotations

import io
import queue

import pytest

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")
types = pytest.importorskip("mcp.types")

from mcp import ClientSession  # noqa: E402
from mcp.shared.message import SessionMessage  # noqa: E402

from engine.tools.code.math import MathTool  # noqa: E402
from engine.tools.desktop import hardware_sensors  # noqa: E402
from engine.core.ids import safe_child  # noqa: E402
from tests.support.examples.mcp_example import ROOT, EngineSide, McpServer  # noqa: E402

WAVE = ["math", "search_code", "find_files", "query_sqlite", "hardware_sensors"]


class SeededEngine(EngineSide):
    """EngineSide whose new conversation's working folder holds a small code folder and a database."""

    def create_conversation(self, model=None, project_id=None) -> dict:
        import sqlite3

        conversation = super().create_conversation(model, project_id)
        from engine.storage.temporary_chat import chat_folder

        folder = chat_folder(self.services.settings.paths.workspace_dir, conversation["id"], "workspace")   # its home
        (folder / "src").mkdir(parents=True, exist_ok=True)
        (folder / "src" / "prices.py").write_text("def round_price(x):\n    return round(x, 2)\n", encoding="utf-8")
        connection = sqlite3.connect(folder / "shop.db")
        with connection:
            connection.execute("CREATE TABLE items (name TEXT, price REAL)")
            connection.execute("INSERT INTO items VALUES ('apple', 1.5)")
        connection.close()
        return conversation


async def _session(services, scenario) -> None:
    """The SDK's ClientSession talking to an in-process McpServer (JSON lines both ways)."""
    outbox: queue.Queue = queue.Queue()
    server = McpServer(lambda: SeededEngine(services), str(ROOT), write=outbox.put, err=io.StringIO(),
                       permission_timeout=5.0)
    to_client, client_reads = anyio.create_memory_object_stream(100)
    client_writes, to_server = anyio.create_memory_object_stream(100)

    async def client_to_server():
        async for message in to_server:
            server.handle_line(message.message.model_dump_json(by_alias=True, exclude_unset=True))

    async def server_to_client():
        while True:
            line = await anyio.to_thread.run_sync(outbox.get)
            if line is None:
                return
            await to_client.send(SessionMessage(types.jsonrpc_message_adapter.validate_json(line, by_name=False)))

    async with anyio.create_task_group() as group:
        group.start_soon(client_to_server)
        group.start_soon(server_to_client)
        try:
            async with ClientSession(client_reads, client_writes) as session:
                await session.initialize()
                await scenario(session)
        finally:
            outbox.put(None)
            server.join()
            group.cancel_scope.cancel()


def test_the_sdk_client_validates_the_structured_results(services, monkeypatch):
    services.settings.integrations["mcp_serve"] = {"tools": WAVE}

    async def computed(self, request, context, timeout_s):
        return {"ok": True, "status": "solved", "result_latex": "x = 2", "result_text": "x = 2", "steps": [],
                "checks": [{"solution": "x = 2", "outcome": "exact", "details": []}], "warnings": []}, ""

    monkeypatch.setattr(MathTool, "_compute", computed)
    monkeypatch.setattr(hardware_sensors, "hwmon_readings", lambda: [
        {"chip": "coretemp", "kind": "CPU", "sensors": [("Package id 0", 50.0, 100.0)]}])

    async def no_gpu():
        return []

    monkeypatch.setattr(hardware_sensors, "nvidia_readings", no_gpu)
    seen: dict[str, dict] = {}

    async def scenario(session):
        listing = await session.list_tools()
        tools = {tool.name: tool for tool in listing.tools}
        assert set(WAVE) <= set(tools)
        assert all(tools[name].output_schema["type"] == "object" for name in WAVE)
        calls = {"math": {"operation": "solve", "expression": "x - 2 = 0"},
                 "search_code": {"pattern": "round"},
                 "find_files": {"pattern": "**/*.py"},
                 "query_sqlite": {"path": "shop.db", "sql": "SELECT * FROM items"},
                 "hardware_sensors": {}}
        for name, arguments in calls.items():
            result = await session.call_tool(name, arguments)        # the SDK validates structuredContent here
            assert not result.is_error, (name, result.content)
            assert isinstance(result.structured_content, dict), name
            seen[name] = result.structured_content
        listed = await session.call_tool("query_sqlite", {"path": "shop.db"})
        assert listed.structured_content["kind"] == "describe"

    anyio.run(_session, services, scenario)
    assert seen["math"]["result"] == "x = 2" and seen["math"]["verified"] is True
    assert [(hit["path"], hit["line"]) for hit in seen["search_code"]["matches"]] == [("src/prices.py", 1),
                                                                                      ("src/prices.py", 2)]
    assert seen["find_files"]["files"] == ["src/prices.py"]
    assert seen["query_sqlite"]["rows"] == [["apple", 1.5]]
    assert seen["hardware_sensors"]["sensors"][0]["celsius"] == 50.0
