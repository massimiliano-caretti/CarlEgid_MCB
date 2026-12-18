"""
The WEB button (engine/core/platform/net_block.py): a user blocks the Internet for his own CarlEgid only, kept after a
restart; his work's sockets, tools and sandboxed programs do not go online, and the model is told how to say so.
"""

from __future__ import annotations

import asyncio
import socket
import stat

import pytest

from engine.core.platform import net_block


@pytest.fixture()
def state(tmp_path):
    net_block.configure(tmp_path, owner_id="owner-1")
    yield tmp_path
    net_block.configure(None)


def test_the_block_is_per_user_and_survives_a_restart(state):
    assert not net_block.blocked_for("u1")
    assert net_block.set_blocked("u1", True) is True
    assert net_block.blocked_for("u1") and not net_block.blocked_for("u2") and not net_block.blocked_for(None)
    saved = state / net_block.FILE_NAME
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    net_block.configure(state, owner_id="owner-1")              # a restart: read from the saved file
    assert net_block.blocked_for("u1")
    assert net_block.set_blocked(None, True) and net_block.blocked_for("owner-1")   # no user: the framework owner
    assert net_block.set_blocked("u1", False) is False
    assert not net_block.blocked_for("u1") and net_block.blocked_for(None)


def test_a_blocked_users_work_does_not_reach_the_internet(state):
    net_block.install()
    net_block.set_blocked("u1", True)
    with net_block.acting_for("u1"):                  # the checks the wrapped sockets run (the suite's own guard
        with pytest.raises(net_block.NetworkBlocked) as refused:    # sits above them: no real packet leaves here)
            net_block._check(("93.184.216.34", 443), socket.AF_INET)
        assert "WEB button" in str(refused.value) and "unblocks it" in str(refused.value)
        with pytest.raises(net_block.LookupBlocked):
            net_block._check_lookup("example.com")
        net_block._check("/run/carlegid.sock", socket.AF_UNIX)       # a Unix socket is this computer
        net_block._check(("192.168.1.10", 8123), socket.AF_INET)   # the home network stays reachable
        net_block._check(("homeassistant.local", 8123), socket.AF_INET)
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        try:                                                     # this computer stays reachable
            socket.create_connection(server.getsockname(), timeout=1).close()
        finally:
            server.close()
    with net_block.acting_for("u2"):                             # another user's work: his button is not pressed
        net_block._check(("93.184.216.34", 443), socket.AF_INET)
    net_block._check(("93.184.216.34", 443), socket.AF_INET)       # nobody's work (the engine itself): never blocked


def test_the_tasks_a_blocked_turn_starts_are_blocked_too(state):
    net_block.set_blocked("u1", True)

    async def child():
        return net_block.current_blocked()

    async def turn():
        net_block.act_for("u1")
        return await asyncio.create_task(child())

    assert asyncio.run(turn()) is True
    assert net_block.current_blocked() is False                  # the turn's mark stays in the turn's task


def test_a_blocked_turn_offers_no_internet_tool_and_tells_the_model_why(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.agents.loop.tools import NET_BLOCKED_TURN_NOTE
    from tests.support.reliability_chat import MODEL, SequenceTool, drain, final_chunk, offline

    web = SequenceTool("web_fetch", [("page", True)], read_only=True)
    web.group = "web"
    local = SequenceTool("read_file", [("text", True)], read_only=True)
    scripted = offline(services, [[final_chunk("It needs the Internet: press the red WEB button to unblock it.")]],
                       [web, local])
    offered = []
    original = scripted.__call__

    def watching(model, messages, tools=None, think=None, options=None):
        offered.append([tool["function"]["name"] for tool in tools or []])
        return original(model, messages, tools, think, options)
    services.ollama.chat_stream = watching
    net_block.set_blocked(None, True)
    try:
        events = asyncio.run(drain(ChatRunner(services).stream_turn(ChatTurnRequest(
            conversation_id=None, message="What is the weather in Rome today?", model=MODEL, language="en"))))
    finally:
        net_block.set_blocked(None, False)
    assert events[-1]["type"] == "done"
    assert offered and "web_fetch" not in offered[0] and "read_file" in offered[0]
    assert any(NET_BLOCKED_TURN_NOTE[:60] in str(m.get("content")) for m in scripted.calls[0])


def test_a_blocked_users_sandboxed_program_gets_no_network(services, tmp_path):
    from engine.sandbox.core.plan import NET_BLOCKED_REASON, plan_for
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        pass
    chat = services.conversations.create_conversation()
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=ignore, user_id="u9")
    net_block.set_blocked("u9", True)
    try:
        plan = plan_for(context, purpose="install")             # an install would get the network
    finally:
        net_block.set_blocked("u9", False)
    assert not plan.network and plan.network_reason == NET_BLOCKED_REASON
    assert plan_for(context, purpose="install").network          # unblocked: as before


def test_the_button_routes_answer_for_the_signed_in_user(state):
    from engine.api.routes.system import network_block as route

    assert asyncio.run(route.network_block(user_id="u5"))["blocked"] is False
    pressed = asyncio.run(route.set_network_block(route.NetworkBlockBody(blocked=True), user_id="u5"))
    assert pressed["blocked"] is True and isinstance(pressed["refused"], int)
    assert asyncio.run(route.network_block(user_id="u6"))["blocked"] is False


def test_a_connection_already_open_is_cut_when_its_user_presses_the_button(state):
    """The owner's report 2026-11-08: a connection opened before the block kept transmitting."""
    net_block.install()
    mine, peer = socket.socketpair()
    other, other_peer = socket.socketpair()
    try:
        with net_block._open_lock:                        # as _remember() records an Internet connection at connect
            net_block._open[mine] = ("u1", "93.184.216.34", 443)
            net_block._open[other] = ("u2", "93.184.216.34", 443)
        mine.sendall(b"before")                           # open and transmitting
        assert peer.recv(16) == b"before"
        net_block.set_blocked("u1", True)
        assert peer.recv(16) == b""                       # shut down at once: the other end sees the end of the stream
        with pytest.raises(OSError):                      # and nothing more goes out on it
            mine.sendall(b"after")
        other.sendall(b"still")                           # another user's connection is untouched
        assert other_peer.recv(16) == b"still"
    finally:
        for sock in (mine, peer, other, other_peer):
            sock.close()


def test_a_press_in_another_process_cuts_this_ones_connections(state):
    import json
    import os

    mine, peer = socket.socketpair()
    try:
        with net_block._open_lock:
            net_block._open[mine] = ("u7", "93.184.216.34", 443)
        saved = state / net_block.FILE_NAME           # another CarlEgid process saved the press
        saved.write_text(json.dumps({"users": ["u7"]}))
        os.utime(saved, ns=(1, 1))
        net_block._state["checked"] = 0.0
        assert net_block.blocked_for("u7")
        assert peer.recv(16) == b""
    finally:
        mine.close()
        peer.close()


def test_only_internet_connections_of_marked_work_are_recorded(state):
    sock = socket.socket()
    try:
        net_block._remember(sock, ("93.184.216.34", 443))  # nobody's work: not recorded
        assert sock not in net_block._open
        with net_block.acting_for("u3"):
            net_block._remember(sock, ("127.0.0.1", 11434))   # this computer: not recorded
            assert sock not in net_block._open
            net_block._remember(sock, ("93.184.216.34", 443))
        assert net_block._open.get(sock) == ("u3", "93.184.216.34", 443)
    finally:
        sock.close()


def test_a_call_outside_a_turn_is_its_users_work_too(services):
    """F150 live: an MCP client's call (DirectCall) of a tool with its own sockets is cut like a turn's call."""
    from engine.agents.loop.direct_call import DirectCall
    from engine.tools.framework.base import Tool, ToolContext, ToolResult

    seen = []

    class Podcasts(Tool):                     # like play_media: not a web tool, but it searches online in-process
        name, read_only, group = "podcast_lookup", True, "presentation"
        description = "Looks a podcast up."
        input_schema = {"type": "object", "properties": {}}

        async def run(self, arguments, context):
            seen.append(net_block.current_blocked())
            return ToolResult("ok")

    async def ignore(event):
        pass

    tool = Podcasts()
    chat = services.conversations.create_conversation()
    context = ToolContext(conversation_id=chat["id"], model_name="", services=services, emit=ignore, user_id=None)
    services.permissions.set_default_policy(tool.name, "auto")

    async def call():
        return await DirectCall(services, context, {tool.name: tool})._run_tool_safely(
            {"id": "c1", "name": tool.name, "arguments": {}})

    async def inside_another_users_turn():
        with net_block.acting_for("u2"):      # work already marked keeps its mark
            return await call()

    net_block.set_blocked(None, True)
    try:
        asyncio.run(call())
        asyncio.run(inside_another_users_turn())
    finally:
        net_block.set_blocked(None, False)
    asyncio.run(call())
    assert seen == [True, False, False]
    assert net_block.current_blocked() is False
