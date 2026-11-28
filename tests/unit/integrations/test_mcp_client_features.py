"""
What a connected MCP server may ask CarlEgid back (engine/integrations/mcp_client_features.py), against a real
server of the official SDK (tests/support/fake_mcp_asking_server.py) in both protocol eras: at the handshake revisions
the server sends its requests during the call, at 2026-07-28 it returns input_required and the call is sent again
with the answers. Sampling is answered by the call's chat model after the user's OK in the permission dialog (always
asked), elicitation by the dialog's form or address, roots by the connector's folders, logging into the connection's
log; a request outside any call is refused; every content type of a result is read.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_bridge, mcp_client_features as features
from engine.integrations.mcp_remote_tool import result_parts
from engine.tools.framework.registry import ToolRegistry

types = pytest.importorskip("mcp.types")
SERVER = Path(__file__).resolve().parents[2] / "support" / "fake_mcp_asking_server.py"


class Permissions:
    """The permission dialog, answered by the test: decision True / False, the form's values, answered or expired."""

    def __init__(self, allow=True, content=None, answered=True):
        self.allow, self.content, self.answered, self.asked = allow, content, answered, []

    async def request(self, conversation_id, tool, arguments, summary, emit, **options):
        self.asked.append({"chat": conversation_id, "tool": tool, "summary": summary, **options})
        report = options.get("report")
        if report is not None:
            report.update(answered=self.answered)
            if self.allow and self.content is not None:
                report["content"] = self.content
        return self.allow


class Model:
    def __init__(self):
        self.calls = []

    async def chat(self, model, messages, tools, think, options):
        self.calls.append({"model": model, "messages": messages, "options": options})
        return {"content": "hi there", "done_reason": "stop"}


def _context(tmp_path, permissions=None, model=None):
    async def emit(event):
        return None
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=20000)),
                               permissions=permissions or Permissions(), ollama=model or Model())
    return SimpleNamespace(services=services, conversation_id="chat-1", model_name="qwen3.5:9b", emit=emit,
                           workspace=tmp_path)


def _run(probe: bool, tmp_path: Path, scenario, **config):
    """Connects the asking server (probe = the 2026-07-28 era, else the handshake era) and runs scenario(registry)."""
    servers = {"asking": {"command": sys.executable, "args": [str(SERVER)], "permission": "auto", **config}}
    bridge = mcp_bridge.McpBridge(servers, options={"discover_probe": probe, "reconnect": False})
    registry = ToolRegistry([])

    async def main():
        await bridge.start(registry, SimpleNamespace(set_policy=lambda *args: None))
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_CONNECTED, connection.error
            return await scenario(registry, connection)
        finally:
            await bridge.stop()
    return asyncio.run(main())


ERAS = pytest.mark.parametrize("probe, era", [(True, "2026-07-28"), (False, "handshake")])


@ERAS
def test_sampling_is_answered_by_the_chat_model_after_the_users_ok(tmp_path, probe, era):
    permissions, model = Permissions(), Model()
    context = _context(tmp_path, permissions, model)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__ask_model").run({}, context)
    result = _run(probe, tmp_path, scenario)
    assert result.ok and result.output == "model said: hi there", result.output
    (asked,) = permissions.asked
    assert asked["tool"] == "mcp__asking__sampling" and asked["always_ask"] is True and asked["chat"] == "chat-1"
    assert "Say hi" in asked["summary"] and "asking" in asked["summary"]
    (call,) = model.calls
    assert call["model"] == "qwen3.5:9b" and call["messages"] == [{"role": "user", "content": "Say hi"}]
    assert call["options"]["num_predict"] == 50


@ERAS
def test_a_refused_sampling_never_reaches_the_model(tmp_path, probe, era):
    model = Model()
    context = _context(tmp_path, Permissions(allow=False), model)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__ask_model").run({}, context)
    result = _run(probe, tmp_path, scenario)
    assert not model.calls and ("declined" in result.output or not result.ok)


def test_sampling_auto_does_not_ask_and_off_is_not_declared(tmp_path):
    permissions, model = Permissions(), Model()
    context = _context(tmp_path, permissions, model)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__ask_model").run({}, context)
    result = _run(False, tmp_path, scenario, sampling="auto")
    assert result.output == "model said: hi there" and not permissions.asked and model.calls
    connection = SimpleNamespace(name="x", config={"sampling": "off", "elicitation": "off"}, options={})
    assert set(features.session_callbacks(connection)) == {"logging_callback"}
    assert features.policy(SimpleNamespace(config={"elicitation": "auto"}, options={}), "elicitation") == "ask"


@ERAS
def test_the_form_of_an_elicitation_goes_back_checked_against_the_schema(tmp_path, probe, era):
    permissions = Permissions(content={"name": "Ada", "age": "36", "color": "blue", "extra": "dropped"})
    context = _context(tmp_path, permissions)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__ask_user").run({}, context)
    result = _run(probe, tmp_path, scenario)
    assert result.output == 'user: accept {"age": 36, "color": "blue", "name": "Ada"}', result.output
    (asked,) = permissions.asked
    form = asked["extra"]["elicitation"]
    assert form["mode"] == "form" and form["message"] == "Who are you?" and form["server"] == "asking"
    assert [(f["name"], f["type"], f["required"], f["enum"]) for f in form["fields"]] == [
        ("name", "string", True, []), ("age", "integer", False, []), ("color", "string", False, ["red", "blue"])]
    assert form["fields"][0]["title"] == "Your name"


@ERAS
def test_a_denied_or_expired_form_is_declined_or_cancelled(tmp_path, probe, era):
    def ask(permissions):
        context = _context(tmp_path, permissions)

        async def scenario(registry, connection):
            return await registry.get("mcp__asking__ask_user").run({}, context)
        return scenario
    denied = _run(probe, tmp_path, ask(Permissions(allow=False)))
    expired = _run(probe, tmp_path, ask(Permissions(allow=False, answered=False)))
    missing = _run(probe, tmp_path, ask(Permissions(content={"age": "3"})))     # the required name
    assert denied.output.startswith("user: decline") and expired.output.startswith("user: cancel")
    assert missing.output.startswith("user: decline")


@ERAS
def test_an_address_to_open_is_shown_and_accepted_only_by_the_user(tmp_path, probe, era):
    permissions = Permissions()
    context = _context(tmp_path, permissions)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__open_page").run({}, context)
    result = _run(probe, tmp_path, scenario)
    assert result.output == "page: accept"
    (asked,) = permissions.asked
    assert asked["extra"]["elicitation"] == {"mode": "url", "url": "https://example.com/sign-in",
                                             "message": "Sign in to the store", "server": "asking"}
    assert "https://example.com/sign-in" in asked["summary"]


@ERAS
def test_roots_are_the_connectors_folders(tmp_path, probe, era):
    folder = tmp_path / "project"
    folder.mkdir()
    context = _context(tmp_path)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__roots").run({}, context)
    result = _run(probe, tmp_path, scenario, roots=[str(folder), str(tmp_path / "missing")])
    assert result.output == folder.resolve().as_uri()


def test_no_roots_no_capability_and_the_servers_log_is_kept(tmp_path):
    context = _context(tmp_path)

    async def scenario(registry, connection):
        said = await registry.get("mcp__asking__say").run({}, context)
        for _ in range(100):
            if getattr(connection, "server_log", None):
                break
            await asyncio.sleep(0.02)
        roots = await registry.get("mcp__asking__roots").run({}, context)
        return said, roots, list(connection.server_log)
    said, roots, log = _run(False, tmp_path, scenario)
    assert said.output == "said" and not roots.ok          # roots/list refused: the capability was never declared
    assert [(line["level"], line["logger"], line["text"]) for line in log] == [("warning", "store", "disk almost full")]


def test_a_request_outside_any_call_is_refused():
    connection = SimpleNamespace(name="x", config={}, options={})
    params = types.CreateMessageRequestParams(messages=[], max_tokens=10)
    refused = asyncio.run(features.sample(connection, params))
    assert isinstance(refused, types.ErrorData) and refused.code == features.USER_REJECTED
    form = types.ElicitRequestFormParams(message="?", requested_schema={"type": "object", "properties": {}})
    assert isinstance(asyncio.run(features.elicit(connection, form)), types.ErrorData)


def test_sampling_with_tools_is_refused_and_long_answers_are_capped(tmp_path):
    model = Model()
    connection = SimpleNamespace(name="x", config={"sampling": "auto"}, options={})
    tool = types.Tool(name="t", input_schema={"type": "object"})
    message = types.SamplingMessage(role="user", content=types.TextContent(type="text", text="go"))

    async def main():
        with features.calling(connection, _context(tmp_path, model=model)):
            with_tools = await features.sample(connection, types.CreateMessageRequestParams(
                messages=[message], max_tokens=10, tools=[tool]))
            long = await features.sample(connection, types.CreateMessageRequestParams(
                messages=[message], max_tokens=10 ** 6, system_prompt="Be brief", temperature=0.2))
        return with_tools, long
    with_tools, long = asyncio.run(main())
    assert isinstance(with_tools, types.ErrorData) and with_tools.code == -32602
    assert long.content.text == "hi there" and long.stop_reason == "endTurn"
    (call,) = model.calls
    assert call["options"] == {"num_predict": features.SAMPLING_MAX_TOKENS, "temperature": 0.2}
    assert call["messages"][0] == {"role": "system", "content": "Be brief"}


def test_a_call_waiting_for_the_user_never_times_out_for_silence(tmp_path):
    alive = {"at": 0.0}
    connection = SimpleNamespace(name="x")
    with features.calling(connection, _context(tmp_path), alive):
        with features.answering(connection):
            assert alive["at"] == float("inf")
        assert 0 < alive["at"] < float("inf")


def test_form_fields_accept_only_flat_schemas_and_values_are_converted():
    assert features.form_fields({"properties": {"nested": {"type": "object"}}}) == []
    fields = features.form_fields({"required": ["ok"], "properties": {
        "ok": {"type": "boolean"}, "score": {"type": "number"},
        "tags": {"type": "array", "items": {"anyOf": [{"const": "a"}, {"const": "b"}]}},
        "size": {"type": "string", "oneOf": [{"const": "S", "title": "Small"}, {"const": "L"}]}}})
    assert [f["name"] for f in fields] == ["ok", "score", "tags", "size"] and fields[2]["items"] == ["a", "b"]
    assert fields[3]["enum"] == ["S", "L"]
    assert features.checked_content(fields, {"ok": "true", "score": "2.5", "tags": ["a"], "size": "S"}) == {
        "ok": True, "score": 2.5, "tags": ["a"], "size": "S"}
    assert features.checked_content(fields, {"ok": True, "tags": ["z"]}) is None        # not one of the choices
    assert features.checked_content(fields, {"ok": True, "size": "XL"}) is None
    assert features.checked_content(fields, {"score": "1"}) is None                    # the required "ok"
    assert features.checked_content(fields, "not a form") is None


def test_every_content_type_of_a_result_is_read(tmp_path):
    context = _context(tmp_path)

    async def scenario(registry, connection):
        return await registry.get("mcp__asking__media").run({}, context)
    result = _run(False, tmp_path, scenario)
    assert result.ok
    audio, pdf = result.files
    assert audio.suffix == ".wav" and audio.read_bytes() == b"RIFF....WAVE"
    assert pdf.suffix == ".pdf" and pdf.read_bytes() == b"%PDF-1.7"
    lines = result.output.splitlines()
    assert lines[0] == f"[audio saved: {audio.name}]"
    assert lines[1] == f"[resource file:///report.pdf saved: {pdf.name}]"
    assert lines[2] == "[resource link file:///notes.md: notes.md - Meeting notes]"
    texts, files = result_parts(SimpleNamespace(content=[types.TextContent(type="text", text="plain")]), tmp_path)
    assert texts == ["plain"] and files == []


@pytest.mark.asyncio
async def test_the_forms_values_come_back_through_the_real_permission_manager():
    from engine.security.permissions.permission_manager import ALLOW_ALWAYS, ALLOW_ONCE, PermissionManager
    manager = PermissionManager({})
    shown = []

    async def user_fills(event):
        if event.type == "permission_request":
            shown.append(event.data)
            manager.resolve(event.data["request_id"], ALLOW_ONCE, content={"name": "Ada"})

    report: dict = {}
    extra = {"elicitation": {"mode": "form", "fields": []}}
    assert await manager.request("chat", "mcp__s__elicitation", {}, "?", user_fills, always_ask=True, extra=extra,
                                 report=report)
    assert report["content"] == {"name": "Ada"} and shown[0]["elicitation"] == extra["elicitation"]
    manager.set_full_access("chat", True)                 # never covers a question to the user
    manager._chat_grants.setdefault("chat", set()).add("mcp__s__elicitation")
    again: dict = {}

    async def user_allows_always(event):
        if event.type == "permission_request":
            manager.resolve(event.data["request_id"], ALLOW_ALWAYS)
    assert await manager.request("chat", "mcp__s__elicitation", {}, "?", user_allows_always, always_ask=True,
                                 report=again)
    assert again["by"] == "user" and "content" not in again
