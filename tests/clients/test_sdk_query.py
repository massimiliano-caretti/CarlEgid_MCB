"""
carlegid_sdk (integrations/python-client) against the in-memory engine transport of the CLI tests
(tests/support/in_memory_engine.py: no server, no socket):
  - typed message parsing of every event kind, unknown events passed through as RawEvent;
  - query(): the request fields of the options (rules, mode, instructions, max_turns, mcp_servers, extra), the
    ResultMessage (text, usage, duration, denied);
  - the session: several turns in one chat, resume / continue, cwd (chat created, code folder set), interrupt,
    set_permission_mode / set_model;
  - the permission callback round trip: allow / allow_always / deny / ask (left to the owner), a destructive
    request never approved by a script, async callbacks, a failing callback denies at once and raises, the
    fallback without a callback; the API version check warns on a mismatch.
"""

from __future__ import annotations

import asyncio
import warnings

import pytest

from tests.support.in_memory_engine import InMemoryEngine

from carlegid_sdk import (Allow, AssistantMessage, CarlEgidClient, CarlEgidCompatibilityWarning, CarlEgidOptions,
                          PermissionRequest, Policy, RawEvent, ResultMessage, SystemMessage, TextDelta, ToolResult,
                          ToolUse, create_mcp_server, parse_event, query, tool)

TOOL_TURN = [{"type": "message_start", "message_id": "m1", "model": "qwen3"},
             {"type": "tool_call", "call_id": "t1", "name": "read_file", "arguments": {"path": "a.txt"}},
             {"type": "tool_result", "call_id": "t1", "name": "read_file", "ok": True, "output": "hello"},
             {"type": "token", "text": "It says "},
             {"type": "token", "text": "hello."},
             {"type": "message_end", "message": {"id": "m1", "content": "It says hello.", "model": "qwen3"}},
             {"type": "activity", "phase": "done",
              "turn": {"elapsed_s": 2.5, "output_tokens": 30, "prompt_tokens": 900, "tokens_per_s": 12.0, "steps": 2}}]


def permission(request_id: str = "r1", tool_name: str = "run_shell", **extra) -> dict:
    return {"type": "permission_request", "request_id": request_id, "tool": tool_name,
            "arguments": {"command": "ls"}, "summary": "Run ls", "warning": "", "folder": "", **extra}


def collect(prompt: str, options: CarlEgidOptions | None = None, engine: InMemoryEngine | None = None) -> list:
    async def run():
        return [message async for message in query(prompt, options, transport=engine)]
    return asyncio.run(run())


@pytest.fixture()
def engine():
    fake = InMemoryEngine()
    fake.script = list(TOOL_TURN)
    return fake


# --------------------------------------------------------------------------- #
# Typed messages
# --------------------------------------------------------------------------- #

def test_every_event_kind_parses_to_its_message():
    assert parse_event({"type": "conversation", "conversation": {"id": "c1"}}) == SystemMessage(conversation_id="c1")
    assert parse_event({"type": "token", "text": "a"}) is None
    assert parse_event({"type": "token", "text": "a"}, partial=True) == TextDelta(text="a")
    use = parse_event(TOOL_TURN[1])
    assert isinstance(use, ToolUse) and use.name == "read_file" and use.input == {"path": "a.txt"} and use.call_id == "t1"
    result = parse_event(TOOL_TURN[2])
    assert isinstance(result, ToolResult) and result.ok and result.output == "hello"
    end = parse_event(TOOL_TURN[5])
    assert isinstance(end, AssistantMessage) and end.text == "It says hello." and end.model == "qwen3"
    asked = parse_event(permission(destructive=True))
    assert isinstance(asked, PermissionRequest) and asked.destructive and asked.input == {"command": "ls"}
    unknown = parse_event({"type": "brand_new_event", "x": 1})
    assert isinstance(unknown, RawEvent) and unknown.type == "brand_new_event" and unknown.raw["x"] == 1
    assert parse_event({"type": "error", "text": "Model not available"}).text == "Model not available"


def test_query_yields_typed_messages_and_the_result(engine):
    messages = collect("What is in a.txt?", engine=engine)
    kinds = [type(message).__name__ for message in messages]
    assert kinds[0] == "SystemMessage" and kinds[-1] == "ResultMessage"
    assert ["ToolUse", "ToolResult", "AssistantMessage"] == [k for k in kinds if k in ("ToolUse", "ToolResult",
                                                                                        "AssistantMessage")]
    result = messages[-1]
    assert isinstance(result, ResultMessage) and result.result == "It says hello." and not result.is_error
    assert result.conversation_id == "c-auto" and result.duration_s == 2.5 and result.num_turns == 2
    assert result.usage.output_tokens == 30 and result.usage.prompt_tokens == 900 and result.total_cost_usd == 0.0
    assert result.model == "qwen3" and "It says hello." in result._repr_html_()


def test_partial_messages_are_opt_in(engine):
    deltas = [m.text for m in collect("x", CarlEgidOptions(include_partial_messages=True), engine)
              if isinstance(m, TextDelta)]
    assert deltas == ["It says ", "hello."]


# --------------------------------------------------------------------------- #
# The request fields
# --------------------------------------------------------------------------- #

def test_the_options_become_the_chat_request_fields(engine):
    options = CarlEgidOptions(model="qwen3", effort="deep", permission_mode="accept_edits",
                              allowed_tools=["Bash(git status:*)", "Read(src/**)"], disallowed_tools=["WebFetch"],
                              policy=Policy(allow=["run_tests"], deny=["install_package"]),
                              system_prompt="Be terse.", append_system_prompt="Answer in English.", max_turns=7,
                              extra={"arena_attempts": 2, "freeze_memory": True})
    collect("go", options, engine)
    body = engine.chats[0]
    assert body["model"] == "qwen3" and body["effort"] == "deep" and body["permission_mode"] == "accept_edits"
    assert body["permission_rules"] == {"allow": ["Bash(git status:*)", "Read(src/**)", "run_tests"],
                                        "deny": ["WebFetch", "install_package"]}
    assert body["system_prompt_append"] == "Be terse.\n\nAnswer in English." and body["max_steps"] == 7
    assert body["arena_attempts"] == 2 and body["freeze_memory"] is True and "mcp_servers" not in body


def test_defaults_send_no_headless_field(engine):
    collect("go", None, engine)
    body = engine.chats[0]
    assert not {"permission_rules", "system_prompt_append", "max_steps", "mcp_servers"} & set(body)
    assert body["permission_mode"] == "ask" and body["conversation_id"] is None


def test_wrong_options_are_refused_before_anything_is_sent():
    for wrong in ({"permission_mode": "yolo"}, {"effort": "max"}, {"max_turns": 0}, {"permission_fallback": "allow"},
                  {"system_prompt": "x" * 20_001}, {"policy": Policy(otherwise="allow")}):
        with pytest.raises(ValueError):
            CarlEgidClient(CarlEgidOptions(**wrong), InMemoryEngine())


def test_custom_tools_travel_as_the_chat_mcp_servers(engine):
    @tool("add", "Add two numbers", {"a": float, "b": float})
    def add(args):
        return str(args["a"] + args["b"])

    server = create_mcp_server("calc", [add])
    collect("2+2?", CarlEgidOptions(mcp_servers={"calc": server, "other": {"url": "http://127.0.0.1:9/mcp"}}), engine)
    servers = engine.chats[0]["mcp_servers"]
    assert servers["calc"]["url"].startswith("http://127.0.0.1:") and servers["calc"]["url"].endswith("/mcp")
    assert servers["calc"]["headers"] == {"Authorization": f"Bearer {server.token}"}
    assert servers["other"] == {"url": "http://127.0.0.1:9/mcp"}
    with pytest.raises(RuntimeError):
        server.url                                         # stopped with the session


# --------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------- #

def test_a_session_keeps_its_chat_and_its_controls(engine):
    async def run():
        async with CarlEgidClient(CarlEgidOptions(resume="c-7"), engine) as client:
            first = await client.ask("one")
            await client.set_permission_mode("plan")
            await client.set_model("qwen3:14b")
            second = await client.ask("two")
            with pytest.raises(ValueError):
                await client.set_permission_mode("everything")
            stopped = await client.interrupt()
            return first, second, stopped
    first, second, stopped = asyncio.run(run())
    assert first.conversation_id == second.conversation_id == "c-7" and stopped
    assert [body["conversation_id"] for body in engine.chats] == ["c-7", "c-7"]
    assert engine.chats[1]["permission_mode"] == "plan" and engine.chats[1]["model"] == "qwen3:14b"
    assert ("POST", "/api/chat/c-7/stop", {}) in engine.requests


def test_continue_takes_the_most_recent_chat(engine):
    collect("again", CarlEgidOptions(continue_conversation=True), engine)
    assert engine.chats[0]["conversation_id"] == "c-recent"


def test_cwd_creates_the_chat_with_its_code_folder(engine, tmp_path):
    collect("fix it", CarlEgidOptions(cwd=str(tmp_path)), engine)
    assert ("PATCH", "/api/conversations/c-1", {"code_folder": str(tmp_path.resolve())}) in engine.requests
    assert engine.chats[0]["conversation_id"] == "c-1"
    with pytest.raises(ValueError):
        collect("x", CarlEgidOptions(cwd=str(tmp_path / "missing")), InMemoryEngine())


def test_an_interrupted_turn_ends_with_an_interrupted_result(engine):
    async def run():
        async with CarlEgidClient(CarlEgidOptions(resume="c-3"), engine) as client:
            await client.query("long work")
            messages = []
            async for message in client.receive_response():
                if isinstance(message, SystemMessage):
                    await client.interrupt()
                messages.append(message)
            return messages[-1]
    result = asyncio.run(run())
    assert result.interrupted and result.is_error


def test_receive_without_query_is_an_error(engine):
    async def run():
        async with CarlEgidClient(None, engine) as client:
            async for _ in client.receive_response():
                pass
    with pytest.raises(RuntimeError):
        asyncio.run(run())


# --------------------------------------------------------------------------- #
# The permission callback round trip
# --------------------------------------------------------------------------- #

def test_the_callback_answers_through_the_permission_route(engine):
    engine.script = [permission("r1"), permission("r2", "write_file"), permission("r3", "web_fetch"),
                     permission("r4", "edit_file")] + TOOL_TURN
    seen = []

    def decide(tool_name, arguments, context):
        seen.append((tool_name, arguments, context.request_id, context.conversation_id))
        return {"run_shell": "allow", "write_file": Allow(always=True), "web_fetch": "deny"}.get(tool_name, "ask")

    messages = collect("go", CarlEgidOptions(can_use_tool=decide), engine)
    assert engine.decisions() == {"r1": "allow_once", "r2": "allow_always", "r3": "deny"}      # r4 left to the owner
    asked = [m for m in messages if isinstance(m, PermissionRequest)]
    assert [m.decision for m in asked] == ["allow_once", "allow_always", "deny", ""]
    assert seen[0] == ("run_shell", {"command": "ls"}, "r1", "c-auto")
    assert messages[-1].denied == ["web_fetch"]


def test_an_async_callback_is_awaited(engine):
    engine.script = [permission("r1")]

    async def decide(tool_name, arguments, context):
        await asyncio.sleep(0)
        return "allow"
    collect("go", CarlEgidOptions(can_use_tool=decide), engine)
    assert engine.decisions() == {"r1": "allow_once"}
    sent = [body for method, path, body in engine.requests if path.startswith("/api/permissions/")]
    assert [body["by"] for body in sent] == ["script"]     # the audit log names the script's callback (S2)


def test_a_destructive_request_is_never_approved_by_a_script(engine):
    engine.script = [permission("r1", "delete_file", destructive=True)]
    collect("clean", CarlEgidOptions(can_use_tool=lambda *args: Allow(always=True)), engine)
    assert engine.decisions() == {}                        # the dialog stays for the owner


def test_a_failing_callback_denies_at_once_and_raises(engine):
    engine.script = [permission("r1")]

    def broken(*args):
        raise RuntimeError("callback bug")
    with pytest.raises(RuntimeError, match="callback bug"):
        collect("go", CarlEgidOptions(can_use_tool=broken), engine)
    assert engine.decisions() == {"r1": "deny"}


def test_without_a_callback_the_fallback_decides(engine):
    engine.script = [permission("r1"), {"type": "permission_resolved", "request_id": "r1", "decision": "deny"}]
    result = collect("go", None, engine)[-1]
    assert engine.decisions() == {} and result.denied == ["run_shell"]    # asked to the owner, who refused
    unattended = InMemoryEngine()
    unattended.script = [permission("r9")]
    collect("go", CarlEgidOptions(policy=Policy(otherwise="deny")), unattended)
    assert unattended.decisions() == {"r9": "deny"}


def test_an_unknown_answer_is_a_denial(engine):
    engine.script = [permission("r1")]
    collect("go", CarlEgidOptions(can_use_tool=lambda *args: "sure"), engine)
    assert engine.decisions() == {"r1": "deny"}


# --------------------------------------------------------------------------- #
# API version check
# --------------------------------------------------------------------------- #

def test_the_engine_version_is_checked_once_and_a_mismatch_warns(engine, monkeypatch):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        collect("go", None, engine)                       # G:001.x: no warning
    other = InMemoryEngine()
    monkeypatch.setattr("tests.support.in_memory_engine.VERSION", "G:002.0001")
    with pytest.warns(CarlEgidCompatibilityWarning):
        collect("go", None, other)
    assert sum(1 for _, path, _ in other.requests if path == "/api/version") == 1
