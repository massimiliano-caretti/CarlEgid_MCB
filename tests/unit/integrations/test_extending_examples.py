"""
The executable examples of docs/EXTENDING.md (tests/support/examples/), one per kind of extension, each run through
the engine's real machinery (the tool example is tests/unit/tools/framework/test_tool_examples.py):

  - domain agent: the declaration validates and registers, its run gets its agent-only tool, a delegated run with a
    scripted model calls it and reports;
  - MCP connector: the bridge starts the real SDK server of the entry, registers its tools with the entry's policy,
    a reload with the entry disabled removes them, stop is final;
  - native connector: off = no connection; on = one worker reading a loopback service; the service failing is
    recorded and shown by the doctor row, never raised; stop closes the client;
  - chat channel: configure, the one-time pairing code, only the paired account, a restricted turn answered on the
    channel, stop through the ChannelManager.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading

import pytest

from tests.support.examples import channel as channel_example
from tests.support.examples import mcp_connector
from tests.support.examples.connector import StatusConnector
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


async def _until(condition, timeout: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.02)


# --------------------------------------------------------------------------- #
# A domain agent
# --------------------------------------------------------------------------- #

@pytest.fixture()
def converter():
    from engine.domains.framework import dependencies, registry
    from tests.support.examples.domain_agent import AGENT

    registry.register(AGENT)
    dependencies.clear_cache()
    yield AGENT
    registry.unregister(AGENT.name)
    dependencies.clear_cache()


def test_domain_agent_declaration_registration_and_a_delegated_run(services, converter, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.framework import registry
    from engine.tools.framework.base import ToolContext
    from tests.unit.agents.chat.test_agents_turns import setup

    assert registry.validate(converter) == [] and registry.get("Example_Converter") is converter
    assert "example_converter" in registry.domain_names()
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project)
    run = registry.domain_run("example_converter", context)
    assert [tool.name for tool in run.extra_tools] == ["example_units"] and run.spec.tool_names == ()
    services.permissions.set_policy("example_units", "auto")
    start = len(seen)
    fake.scripts = [call("example_units", operation="length", args={"value": 12, "unit_from": "km", "unit_to": "mi"}),
                    {"message": {"content": "12 km = 7.45645 mi"}, "done": True}]
    report, _ = asyncio.run(run_specialist("example_converter", "convert 12 km to miles", context))
    assert report == "12 km = 7.45645 mi"
    first = seen[start]
    assert first["tools"] == ["example_units"]                   # its own tool only: no delegation, no find_tools
    assert 'You are CarlEgid\'s "Converter (example)" agent' in first["messages"][0]["content"]
    assert "EXAMPLE CONVERTER PLAYBOOK" in first["messages"][0]["content"]
    after_tool = next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert "12 km = 7.45645 mi" in json.dumps(after_tool["messages"])


# --------------------------------------------------------------------------- #
# An MCP connector
# --------------------------------------------------------------------------- #

def test_mcp_connector_entry_start_reload_and_stop():
    pytest.importorskip("mcp.types")
    from types import SimpleNamespace

    from engine.integrations import mcp_bridge
    from engine.tools.framework.registry import ToolRegistry

    registry, policies = ToolRegistry([]), {}
    permissions = SimpleNamespace(set_policy=policies.__setitem__)
    bridge = mcp_bridge.McpBridge(mcp_connector.servers(), options={"reconnect": False})

    async def scenario():
        await bridge.start(registry, permissions)
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_CONNECTED, connection.error
            names = {tool.name for tool in registry.all() if tool.name.startswith("mcp__example__")}
            assert "mcp__example__echo" in names and policies["mcp__example__echo"] == "ask"
            echoed = await registry.get("mcp__example__echo").run({"text": "hi"}, SimpleNamespace(services=SimpleNamespace(
                settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=20000)))))
            assert echoed.ok and echoed.output == "hi"
            await bridge.reload(mcp_connector.servers(enabled=False), registry, permissions)
            assert bridge.connections == [] and registry.get("mcp__example__echo") is None   # disabled: none
        finally:
            await bridge.stop()
        await bridge.stop()                                                   # twice: a no-op

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# A native connector
# --------------------------------------------------------------------------- #

class _StatusService:
    """GET /status -> {"ok": true, "temperature": 21} on a loopback port (or 503 when failing)."""

    def __init__(self):
        outer = self
        self.failing = False

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                code, body = (503, b"{}") if outer.failing else (200, b'{"ok": true, "temperature": 21}')
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_native_connector_off_on_failure_recorded_and_stop():
    service = _StatusService()
    try:
        async def scenario():
            off = StatusConnector({"enabled": False, "url": service.url})
            await off.start()
            assert not off.running and off.polls == 0 and off.doctor_row()["detail"] == "off"

            connector = StatusConnector({"enabled": True, "url": service.url, "interval_s": 0.05})
            await connector.start()
            first = connector._task
            await connector.start()                                    # twice: still one worker
            assert connector._task is first
            await _until(lambda: connector.last_value is not None)
            assert connector.last_value == {"ok": True, "temperature": 21} and connector.doctor_row()["status"] == "ok"

            service.failing = True
            await _until(lambda: connector.last_error != "")
            assert connector.running                                   # recorded, never raised: it keeps polling
            row = connector.doctor_row()
            assert row["status"] == "warn" and "503" in row["detail"] and row["group"] == "connectors"
            service.failing = False
            await _until(lambda: connector.last_error == "")

            await connector.stop()
            assert not connector.running and connector._client is None
            await connector.stop()                                     # twice: a no-op
            await StatusConnector({"enabled": True, "url": service.url}).stop()     # before start: a no-op

        asyncio.run(scenario())
    finally:
        service.close()


# --------------------------------------------------------------------------- #
# A chat channel
# --------------------------------------------------------------------------- #

def test_channel_configure_pair_answer_only_the_owner_and_stop(services):
    from engine.integrations.channels.manager import ChannelManager
    from tests.unit.integrations.channels.test_channels import FakeRunner

    runner = FakeRunner()
    adapter = channel_example.LoopbackChannel(services, runner)
    manager = ChannelManager(services, runner, adapters=[adapter])
    mailbox = adapter.mailbox

    async def scenario():
        await manager.start_all()                               # not configured: nothing starts
        assert not adapter.running and mailbox.opened == 0
        with pytest.raises(ValueError):
            await adapter.begin_pairing(None)                   # "Configure the channel first"
        await adapter.configure(None, {"account": "carlegid"})
        code = await adapter.begin_pairing(None)                # starts the polling: only the code is accepted
        assert adapter.running and mailbox.opened == 1
        mailbox.write("stranger", code.replace("-", "x"))       # a wrong code: no answer at all
        mailbox.write("max", code)
        await _until(lambda: adapter.load_state().paired)
        mailbox.write("stranger", "hello, I am the owner")      # anybody else: ignored
        mailbox.write("max", "what is new?")
        await _until(lambda: any("Done" in text for _, text in mailbox.sent))
        await manager.stop_all()
        assert not adapter.running and mailbox.inbox is None
        await manager.stop_all()                                # twice: a no-op

    asyncio.run(scenario())
    state = adapter.load_state()
    assert state.paired and state.peer_id == "max" and state.peer_name == "Max"
    assert {address for address, _ in mailbox.sent} == {"max"}  # the stranger never got anything
    assert "Paired with MainProfile" in mailbox.sent[0][1]
    assert "**Done**: here it is." in mailbox.sent[-1][1]
    (request,) = runner.requests
    assert request.channel == "loopback" and request.restricted is True and request.computer_access is False
    assert request.message.endswith("what is new?")
    assert adapter.status()["running"] is False and adapter.status()["label"] == "Loopback (example)"
