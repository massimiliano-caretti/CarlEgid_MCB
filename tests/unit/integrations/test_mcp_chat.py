"""
MCP servers of one chat request (engine/integrations/mcp_chat.py), the engine side of carlegid_sdk's custom tools:
  - validation: loopback http(s) only, names, headers, at most MAX_SERVERS;
  - POST /api/chat: refused for a network user (403) and for wrong servers (400);
  - the scope: another chat's request tools are never offered nor run, a name taken by a configured connector is
    refused;
  - two turns through the real ChatRunner with the SDK's own MCP server (integrations/python-client) on the real
    bridge: the tool is offered although the selector did not pick it, called with the request's allow rule, its
    result reaches the stream, and it leaves the bridge at the end of each turn (its permission answered as the
    script's callback would).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_chat

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "integrations" / "python-client"))

URL = "http://127.0.0.1:41234/mcp"


# --------------------------------------------------------------------------- #
# Validation and the route
# --------------------------------------------------------------------------- #

def test_only_loopback_http_servers_with_clean_names_are_accepted():
    assert mcp_chat.validated(None) == {} and mcp_chat.validated({}) == {}
    good = mcp_chat.validated({"calc": {"url": URL, "headers": {"Authorization": "Bearer x"}},
                               "v6": {"url": "https://[::1]:9/mcp"}, "named": {"url": "http://localhost:5/mcp"}})
    assert good["calc"] == {"url": URL, "headers": {"Authorization": "Bearer x"}} and good["v6"]["headers"] == {}
    for wrong in ({"calc": {"url": "http://192.168.1.4:80/mcp"}}, {"calc": {"url": "http://example.com/mcp"}},
                  {"calc": {"url": "file:///etc/passwd"}}, {"calc": {"command": "rm"}}, {"Calc!": {"url": URL}},
                  {"calc": "http://127.0.0.1/mcp"}, {"calc": {"url": URL, "headers": {"a": 1}}}, ["calc"],
                  {f"s{n}": {"url": URL} for n in range(mcp_chat.MAX_SERVERS + 1)}):
        with pytest.raises(ValueError):
            mcp_chat.validated(wrong)


def test_the_route_refuses_network_users_and_wrong_servers():
    from fastapi import HTTPException

    from engine.api.routes.chat.chat import ChatBody, chat

    def answer(access, servers):
        with pytest.raises(HTTPException) as refused:
            asyncio.run(chat(ChatBody(message="hi", mcp_servers=servers), access=access, runner=None))
        return refused.value

    network = SimpleNamespace(restricted=True, local=False, user_id="u2", user=None)
    other_host = SimpleNamespace(restricted=False, local=False, user_id=None, user=None)
    owner = SimpleNamespace(restricted=False, local=True, user_id=None, user=None)
    assert answer(network, {"calc": {"url": URL}}).status_code == 403
    assert answer(other_host, {"calc": {"url": URL}}).status_code == 403
    wrong = answer(owner, {"calc": {"url": "http://example.com/x"}})
    assert wrong.status_code == 400 and "this computer" in str(wrong.detail)


# --------------------------------------------------------------------------- #
# Scope
# --------------------------------------------------------------------------- #

def _tool(name, chat_id=None):
    return SimpleNamespace(name=name, _connection=SimpleNamespace(config={"chat_id": chat_id} if chat_id else {}))


def test_another_chats_tools_are_never_offered_nor_run():
    mine, other, configured, builtin = _tool("mcp__a__x", "c1"), _tool("mcp__b__y", "c2"), _tool("mcp__s__z"), \
        SimpleNamespace(name="read_file")
    bridge = SimpleNamespace(connections=[SimpleNamespace(config={"chat_id": "c1"}, tools=[mine]),
                                          SimpleNamespace(config={"chat_id": "c2"}, tools=[other])])
    services = SimpleNamespace(mcp=bridge)
    names = [t.name for t in mcp_chat.with_chat_tools(services, [builtin, configured, other], "c1")]
    assert names == ["read_file", "mcp__s__z", "mcp__a__x"]
    assert mcp_chat.call_refusal({"chat_id": "c1"}, "c1") == "" and mcp_chat.call_refusal({}, "c9") == ""
    assert "another chat" in mcp_chat.call_refusal({"chat_id": "c1"}, "c2")


def test_a_name_taken_by_a_configured_connector_is_refused(services):
    services.settings.mcp_servers = {"calc": {"url": "http://127.0.0.1:1/mcp"}}
    services.mcp = SimpleNamespace(sync=None, connections=[])
    problem = asyncio.run(mcp_chat.register(services, "c1", {"calc": {"url": URL, "headers": {}}}))
    assert "calc" in problem and mcp_chat.active_configs() == {}


# --------------------------------------------------------------------------- #
# Two turns through the real ChatRunner, the SDK's server on the real bridge
# --------------------------------------------------------------------------- #

def test_two_turns_offer_call_and_release_the_request_tool(services, tmp_path):
    pytest.importorskip("mcp")
    from carlegid_sdk import create_mcp_server, tool

    from engine.agents.chat.runner import ChatTurnRequest
    from engine.integrations.mcp_bridge import McpBridge
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    @tool("add", "Add two numbers", {"a": float, "b": float})
    def add(args):
        return str(args["a"] + args["b"])

    root = tmp_path / "proj"
    root.mkdir()
    services.settings.agent.instruction_lint = False
    services.settings.mcp_servers = {}
    services.mcp = McpBridge({}, options={"discover_probe": False, "reconnect": False, "http_check_s": 0})
    runner, fake, _ = runner_with_small_model(services, root, enabled=False)
    offered: list[list[str]] = []
    original = fake.chat_stream

    def chat_stream(model, messages, tools=None, **kwargs):
        offered.append([str((t.get("function") or {}).get("name") or t.get("name")) for t in tools or []])
        return original(model, messages, tools=tools, **kwargs)
    services.ollama.chat_stream = chat_stream
    asked: list[str] = []

    async def request(conversation_id, tool_name, arguments, summary, emit, **options):
        asked.append(tool_name)          # the script's can_use_tool (or the owner) answering; after the first result
        return True                      # (external content) the chat's next calls ask, whatever the allow rule
    services.permissions.request = request

    async def scenario(server):
        conversation = services.conversations.create_conversation(model=MODEL)
        outputs = []
        for numbers in ((2, 3), (20, 22)):
            fake.scripts = [call("mcp__calc__add", a=numbers[0], b=numbers[1]),
                            {"message": {"content": "Done."}, "done": True}]
            events = await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], message="Add them", model=MODEL, language="en",
                mcp_servers={"calc": server.config()}, permission_rules={"allow": ["mcp__calc__add"], "deny": []})))
            outputs.append([e.get("output") for e in events if e.get("type") == "tool_result"])
            assert any(e.get("type") == "done" for e in events)
            assert services.tools.get("mcp__calc__add") is None and mcp_chat.active_configs() == {}
        return outputs

    with create_mcp_server("calc", [add]) as server:
        outputs = asyncio.run(scenario(server))
    assert "\n5\n" in outputs[0][0] and "\n42\n" in outputs[1][0]             # wrapped as external content
    assert set(asked) <= {"mcp__calc__add"}
    assert server.calls == [("add", {"a": 2, "b": 3}), ("add", {"a": 20, "b": 22})]
    assert any("mcp__calc__add" in names for names in offered)
