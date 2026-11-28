"""
`carlegid mcp-serve` (the real McpServer of integrations/cli/carlegid_cli) over stdio in front of a REAL engine in
process: build_services on isolated settings in the folder given as argv[1], the real fine-tuning tools
(finetune_read / finetune_run), mcp_server.run_call with its whole permission path (the permission dialog of start is
a real PermissionManager request, answered by the MCP client), the real resources functions. Only the machine and the
trainer are fakes (tests/support/finetune_fakes.py): no GPU, no training, no download. The SDK interop tests
(tests/clients/test_clients_mcp_finetune_interop.py) drive it.

  argv[1]   the data folder (settings, database, data/training/lora/)
  argv[2]   "on" (default): finetune_run in allow_modifying; "readonly": finetune_read only
  env CARLEGID_DOUBLE_PLAN_MODE=1   the session's chat in "Plan first" (read-only) mode

The suite's network guard (tests/support/network_guard.py) is installed in this process too: at the end the
connections it refused are written to <argv[1]>/network_guard.json (the tests require an empty list).
"""

from __future__ import annotations

import asyncio
import os
import queue
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "integrations" / "cli")]


def _services(folder: Path):
    from tests import conftest                                    # its isolated settings template
    folder.mkdir(parents=True, exist_ok=True)

    os.environ["CARLEGID_CONFIG"] = str(conftest.write_isolated_config(folder))
    from engine.app.container import build_services
    from engine.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    settings.ensure_directories()
    services = build_services(settings)
    conftest._offline_model_queries(services.ollama)
    return services


class EngineSide:
    """The engine routes of engine/api/routes/integrations/mcp_serve.py, in process, on a loop of their own."""

    def __init__(self, services, plan_mode: bool):
        self.services, self.plan_mode = services, plan_mode
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def get(self, path: str) -> dict:
        from engine.integrations import mcp_resources, mcp_server

        if path == "/api/mcp-serve/resources":
            return {"resources": mcp_resources.listed(self.services)}
        offered = mcp_server.exposed_tools(self.services)
        return {"tools": mcp_server.describe(offered), "jobs": mcp_server.jobs(offered), "revision_2026": True}

    def post(self, path: str, body: dict) -> dict:
        from carlegid_cli.client import EngineError

        from engine.integrations import mcp_resources

        if path == "/api/mcp-serve/resource":
            try:
                return {"contents": mcp_resources.read(self.services, body["uri"])}
            except mcp_resources.ResourceNotFound as exc:
                raise EngineError(404, str(exc)) from exc
        return {"cancelled": False}

    def list_projects(self) -> list:
        return []

    def create_conversation(self, model=None, project_id=None) -> dict:
        conversation = self.services.conversations.create_conversation()
        if self.plan_mode:
            self.services.conversations.update_conversation(conversation["id"], plan_mode=True)
        return conversation

    def set_code_folder(self, conversation_id, folder) -> dict:
        return {}

    def patch(self, path, body) -> dict:
        return {}

    def resolve_permission(self, request_id: str, decision: str) -> None:
        self.loop.call_soon_threadsafe(self.services.permissions.resolve, request_id, decision)

    def stream_chat(self, body: dict, path: str = "/api/chat"):
        from engine.integrations import mcp_server

        events: queue.Queue = queue.Queue()

        async def emit(event) -> None:
            if event.type in ("permission_request", "permission_resolved"):
                events.put({"type": event.type, **(event.data or {})})

        async def call() -> None:
            conversation = self.services.conversations.get_conversation(body["conversation_id"])
            try:
                result = await mcp_server.run_call(self.services, conversation, None, body["name"],
                                                   body["arguments"], emit)
                events.put({"type": "tool_result", **mcp_server.result_event(body["name"], result)})
            except Exception as exc:                                       # noqa: BLE001 - shown to the test
                events.put({"type": "tool_result", "ok": False, "output": repr(exc), "error_kind": ""})
            events.put(None)

        asyncio.run_coroutine_threadsafe(call(), self.loop)
        while (event := events.get()) is not None:
            yield event


def main() -> int:
    out = sys.stdout
    sys.stdout = sys.stderr                              # nothing but protocol messages on stdout
    folder = Path(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "on"
    from tests.support import network_guard

    network_guard.install()
    network_guard.STATE.test = "mcp_finetune_double"
    services = _services(folder)
    from tests.support.finetune_fakes import FakeTrainer, fake_machine

    fake_machine(setattr)
    services.shells.start_background = FakeTrainer().start_background
    tools = ["finetune_read", "finetune_run"]
    services.settings.integrations["mcp_serve"] = {"tools": tools, "revision_2026": True,
                                                   "allow_modifying": ["finetune_run"] if mode == "on" else []}
    from carlegid_cli.mcp_serve import McpServer

    def write(line: str) -> None:
        out.write(line + "\n")
        out.flush()

    engine = EngineSide(services, os.environ.get("CARLEGID_DOUBLE_PLAN_MODE") == "1")
    server = McpServer(lambda: engine, str(folder), write=write, permission_timeout=float(
        os.environ.get("CARLEGID_DOUBLE_PERMISSION_TIMEOUT", "10")))
    try:
        return server.serve(sys.stdin)
    finally:
        import json

        (folder / "network_guard.json").write_text(json.dumps(network_guard.STATE.violations))


if __name__ == "__main__":
    raise SystemExit(main())
