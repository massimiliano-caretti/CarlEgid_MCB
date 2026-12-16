"""
One confidentiality rule for health, legal and financial data (engine/security/privacy/sensitive.py).

  - marks: per chat, persisted with it (later turns and a restarted engine know), categories checked;
  - identifiers masked (fiscal codes, IBAN with checksum, birth dates / patient IDs / names after a label) unless asked;
  - the gate: an expert call of a marked chat ALWAYS asks (also with approval "auto") with a warning naming the
    category; denied = nothing sent; a network user's turn never sends; outward tools (remote MCP, email) always ask
    with the warning or are refused for network users; webhooks drop the excerpt; channels and push say nothing;
  - the medical wrappers (engine/formats/health/privacy.py) in both call forms.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.strategy import expert_call as ec
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY
from engine.security.privacy import sensitive as sv
from engine.tools.framework.base import Tool, ToolResult

FISCAL = "RSSMRA80A01H501U"
IBAN_OK = "IT60 X054 2811 1010 0000 0123 456"


def chat(services, title="Contract review"):
    return services.conversations.create_conversation(title=title)["id"]


# --------------------------------------------------------------------------- #
# Marks
# --------------------------------------------------------------------------- #

def test_mark_is_per_chat_persisted_and_checked(services):
    first, second = chat(services), chat(services)
    context = SimpleNamespace(conversation_id=first, services=services)
    assert sv.sensitive_categories(context) == () and not sv.is_sensitive(first)
    sv.mark_sensitive(context, sv.FINANCIAL, "ledger.xlsx")
    sv.mark_sensitive(context, "Legal", "contract.docx")
    assert context.sensitive_categories == (sv.LEGAL, sv.FINANCIAL)        # the turn's own context too
    assert sv.sensitive_categories(first) == (sv.LEGAL, sv.FINANCIAL) and sv.sensitive_categories(second) == ()
    # persisted with the chat: a restarted engine (empty memory) reads it back
    sv._memory.clear()
    assert sv.sensitive_categories(SimpleNamespace(conversation_id=first, services=services)) == (sv.LEGAL,
                                                                                                    sv.FINANCIAL)
    assert [s["source"] for s in sv.sources_of(context)] == ["ledger.xlsx", "contract.docx"]
    with pytest.raises(ValueError):
        sv.mark_sensitive(context, "medical", "typo")                      # a typo never leaves a chat unprotected
    # deleted with the chat
    services.conversations.delete_conversation(first)
    assert not services.database.query("SELECT 1 FROM sensitive_chats WHERE conversation_id = ?", (first,))


def test_unknown_chat_stays_marked_in_memory():
    sv.mark_sensitive("i72-no-such-chat", sv.HEALTH)
    assert sv.sensitive_categories("i72-no-such-chat") == (sv.HEALTH,)


def test_health_wrappers_both_call_forms(services):
    from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, health_data_marked, mark_health_data

    first, second = chat(services), chat(services)
    context = SimpleNamespace(conversation_id=first, services=services)
    assert not health_data_marked(context)
    mark_health_data(context)
    assert health_data_marked(context) and health_data_marked(first) and context.sensitive_health_data is True
    mark_health_data(services.settings, second, source="scan.dcm")         # settings + chat id form
    assert health_data_marked(services.settings, second) and sv.sensitive_categories(second) == (sv.HEALTH,)
    assert not health_data_marked(services.settings, None)
    assert NOT_A_MEDICAL_DEVICE == sv.notice(sv.HEALTH) == "CarlEgid is not a medical device and does not give diagnoses."
    assert sv.notice(sv.LEGAL) == "Technical check, not legal advice."
    assert sv.notice(sv.FINANCIAL) == "Technical check, not tax advice."


# --------------------------------------------------------------------------- #
# Identifiers
# --------------------------------------------------------------------------- #

def test_identifiers_masked_unless_asked():
    text = (f"Paziente: Mario Rossi\nCodice fiscale {FISCAL}, nato a Roma il 01/01/1980.\n"
            f"IBAN: {IBAN_OK} and IT60X0542811101000000123457 (bad checksum)\nMRN: 12345-AB. DOB: 19800101\n"
            "Sig.ra Anna Bianchi called; Mario Rossi came back. Client Server architecture. Name of the file.")
    masked = sv.mask_identifiers(text)
    for secret in (FISCAL, "IT60 X054", "01/01/1980", "12345-AB", "19800101", "Mario Rossi", "Anna Bianchi"):
        assert secret not in masked.text
    assert "IT60X0542811101000000123457" in masked.text                     # not an IBAN: left as it is
    assert "Client Server architecture. Name of the file." in masked.text    # no label, no colon: not a name
    assert "MRN: [patient ID masked]. DOB" in masked.text
    assert masked.counts == {"IBAN": 1, "fiscal code": 1, "birth date": 2, "patient ID": 1, "name": 3}
    assert sv.mask_identifiers(text, show=True).text == text
    assert sv.mask_identifiers("the patient Luca Verdi", names=["Luca Verdi"]).text == "the patient [name masked]"
    assert sv.identifiers_requested({"show_identifiers": True}) and not sv.identifiers_requested({})
    record, count = sv.mask_fields({"name": "Mario", "age": 44}, {"name": sv.NAME})
    assert record == {"name": "[name masked]", "age": 44} and count == 1


# --------------------------------------------------------------------------- #
# The gate: expert calls
# --------------------------------------------------------------------------- #

def configure_expert(services, monkeypatch, approval="auto"):
    from tests.unit.agents.strategy.test_models_expert_call import KEY

    agent = services.settings.agent
    agent.expert_calls, agent.expert_endpoint, agent.expert_model = "on", "https://expert.example/v1", "big-expert"
    agent.expert_calls_approval = approval
    monkeypatch.setenv(agent.expert_api_key_env_var, KEY)


def test_expert_call_of_a_marked_chat_always_asks_with_the_category(services, monkeypatch):
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    conversation = chat(services)
    seen = []

    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], ALLOW_ONCE)

    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id=conversation), "t", emit)
    assert asyncio.run(session.ask(ec.STUCK, "", "plain")) and len(sent) == 1
    assert not [e for e in seen if e.type == "permission_request"]          # not marked: "auto" sends at once
    sv.mark_sensitive(conversation, sv.FINANCIAL, "f24.pdf")
    asyncio.run(session.ask(ec.STUCK, "", f"customer {FISCAL}, IBAN {IBAN_OK}"))
    [request] = [e for e in seen if e.type == "permission_request"]
    assert request.data["warning"].startswith("FINANCIAL DATA WARNING") and request.data["warning_key"]
    assert request.data["arguments"]["sensitive"] == ["financial"]
    assert len(sent) == 2 and FISCAL not in json.dumps(sent[1]) and "IT60 X054" not in json.dumps(sent[1])
    assert "[fiscal code masked]" in sent[1]["messages"][1]["content"]


def test_expert_call_of_a_marked_chat_denied_sends_nothing(services, monkeypatch):
    services.settings.medimaging.remote_calls = "ask"   # the dialog mode, written on purpose (default: refuse)
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    conversation = chat(services)
    sv.mark_sensitive(conversation, sv.HEALTH, "ecg.edf")
    seen = []

    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], DENY)

    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id=conversation), "t", emit)
    assert asyncio.run(session.ask(ec.STUCK, "", "payload")) == "" and sent == [] and session.denied == 1
    assert [e for e in seen if e.type == "permission_request"][0].data["summary"].startswith("HEALTH DATA WARNING")
    # no dialog possible (the permission manager fails): refused, nothing sent
    services.permissions = SimpleNamespace(request=None)
    assert asyncio.run(session.ask(ec.STUCK, "", "payload")) == "" and sent == []
    # a network user's turn never gets a session at all
    assert ec.session_for(services, SimpleNamespace(restricted=True, conversation_id=conversation), "t", emit) is None


class ReadContractTool(Tool):
    """A reader of confidential legal files, as the legal groups write them."""

    name = "read_contract"
    description = "Reads a contract."
    read_only = True
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    async def run(self, arguments, context):
        sv.mark_sensitive(context, sv.LEGAL, arguments.get("path", ""))
        masked = sv.mask_identifiers(f"Contract between Sig. Mario Rossi ({FISCAL}) and ACME.")
        return ToolResult(f"{masked.text}\n{sv.IDENTIFIERS_MASKED_NOTE}\n{sv.NOT_LEGAL_ADVICE}")


def _play(services, tmp_path, monkeypatch, decision, restricted=False):
    """Turn 1 reads a contract; turn 2 is a coding turn whose expert call must ask (approval "auto" configured)."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_models_expert_call import failing_then_fix
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.tools.register(ReadContractTool())
    services.permissions.set_policy("read_contract", "auto")

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("search_code", "read_file", "write_file", "run_tests", "read_contract")]
    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        scripts = [[call("read_contract", path="contract.txt"),
                    {"message": {"content": "The contract has a 30-day notice."}, "done": True}], failing_then_fix()]
        for text, script in zip(("Read contract.txt and tell me the notice period", FIRST), scripts):
            fake.scripts = list(script)
            events = []
            async for sse in runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                                model=MODEL, language="en", verification="off",
                                                                restricted=restricted)):
                event = json.loads(sse[6:])
                events.append(event)
                if event["type"] == "permission_request":
                    services.permissions.resolve(event["request_id"], decision)
            turns.append(events)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation["id"], fake, turns

    return asyncio.run(asyncio.wait_for(scenario(), 120))


def test_chat_turns_read_a_contract_then_the_expert_call_asks_and_denied_sends_nothing(services, tmp_path,
                                                                                      monkeypatch):
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    conversation, fake, turns = _play(services, tmp_path, monkeypatch, DENY)
    assert sv.sensitive_categories(conversation) == (sv.LEGAL,)
    assert not [e for e in turns[0] if e["type"] == "permission_request"]        # reading is local: no dialog
    asked = [e for e in turns[1] if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]
    assert asked and all(e["warning"].startswith("LEGAL DATA WARNING") for e in asked)
    assert sent == []                                                            # denied: nothing left
    assert not any("[Advice from the external expert" in str(m.get("content")) for c in fake.calls for m in c)
    assert all(any(e["type"] == "done" for e in t) for t in turns)
    assert not any(FISCAL in str(m.get("content")) for c in fake.calls for m in c)   # the model saw it masked


def test_chat_turns_approved_sends_masked(services, tmp_path, monkeypatch):
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    _, _, turns = _play(services, tmp_path, monkeypatch, ALLOW_ONCE)
    asked = [e for e in turns[1] if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]
    assert asked and len(asked) == len(sent) and FISCAL not in json.dumps(sent)


def test_network_users_never_send(services, tmp_path, monkeypatch):
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="auto")
    sent = fake_transport(monkeypatch)
    _, _, turns = _play(services, tmp_path, monkeypatch, ALLOW_ONCE, restricted=True)
    assert sent == []
    assert not [e for t in turns for e in t if e["type"] == "permission_request" and e["tool"] == ec.PERMISSION_TOOL]


# --------------------------------------------------------------------------- #
# The gate: tools, webhooks, channels, push
# --------------------------------------------------------------------------- #

def test_outward_tools_ask_with_the_warning_or_are_refused(services):
    from engine.integrations.mcp_bridge import McpTool, remote_server_address
    from engine.tools.personal.email import SendEmailTool

    assert remote_server_address({"command": "npx"}) == ""
    assert remote_server_address({"url": "http://127.0.0.1:9000/mcp"}) == ""
    assert remote_server_address({"url": "http://localhost:9000/mcp"}) == ""
    assert remote_server_address({"url": "https://mcp.example.com/sse?key=x"}) == "MCP server https://mcp.example.com/sse"
    remote = McpTool(SimpleNamespace(name="docs", config={"url": "https://mcp.example.com/sse"}),
                     SimpleNamespace(name="search", description="", input_schema={}))
    local = McpTool(SimpleNamespace(name="fs", config={"command": "npx"}),
                    SimpleNamespace(name="read", description="", input_schema={}))
    email = SendEmailTool()
    conversation = chat(services)
    owner = SimpleNamespace(conversation_id=conversation, services=services, restricted=False)
    network = SimpleNamespace(conversation_id=conversation, services=services, restricted=True)
    assert sv.tool_gate(remote, {}, owner) == ("", "")                           # not marked: unchanged
    sv.mark_sensitive(owner, sv.LEGAL, "deed.pdf")
    refusal, warning = sv.tool_gate(remote, {}, owner)
    assert refusal == "" and warning.startswith("LEGAL DATA WARNING") and "mcp.example.com" in warning
    assert sv.tool_gate(local, {}, owner) == ("", "")                            # stays on this computer
    assert "a@example.com" in sv.tool_gate(email, {"to": ["a@example.com"]}, owner)[1]
    refusal, warning = sv.tool_gate(remote, {}, network)
    assert refusal.startswith("refused") and warning == ""


def test_loop_asks_always_for_an_outward_tool_in_a_marked_chat(services):
    """The agent loop's permission step: full access does not cover it, the warning is shown; denied = not run."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    ran, seen = [], []

    class Upload(Tool):
        name = "i72_upload"
        description = "Uploads."

        def remote_destination(self, arguments, context):
            return "upload.example.com"

        async def run(self, arguments, context):
            ran.append(arguments)
            return ToolResult("uploaded")

    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], DENY)

    async def prompt():
        return "system"

    conversation = chat(services)
    services.tools.register(Upload())
    services.permissions.set_policy("i72_upload", "auto")
    services.permissions.set_full_access(conversation, True)

    def run_call(restricted=False):
        context = ToolContext(conversation_id=conversation, model_name="m", services=services, emit=emit,
                              restricted=restricted)
        model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)
        loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("i72_upload")]),
                         EphemeralTranscript("task", 4096), context, prompt)
        return asyncio.run(loop._run_tool_safely({"id": "1", "name": "i72_upload", "arguments": {}}))

    result, _ = run_call()
    assert result.ok and ran == [{}] and not seen                                # not marked: auto + full access
    sv.mark_sensitive(conversation, sv.FINANCIAL, "bank.csv")
    result, denied = run_call()
    [request] = [e for e in seen if e.type == "permission_request"]
    assert request.data["warning"].startswith("FINANCIAL DATA WARNING") and "upload.example.com" in request.data["warning"]
    assert denied and not result.ok and len(ran) == 1
    result, denied = run_call(restricted=True)                                   # a network user: refused, no dialog
    assert denied and "refused" in result.output and len(ran) == 1
    assert len([e for e in seen if e.type == "permission_request"]) == 1


def test_webhook_of_a_marked_chat_drops_the_excerpt(services, monkeypatch):
    from engine.integrations import webhooks

    services.settings.integrations["webhooks"] = {"enabled": True}

    async def check_target(*args, **kwargs):
        return None

    async def resolve_target(*args, **kwargs):          # no DNS in the test: allowed, no address to pin to
        return None, None
    monkeypatch.setattr(webhooks, "check_target", check_target)
    monkeypatch.setattr(webhooks, "resolve_target", resolve_target)
    endpoint, _ = services.webhooks.create("ha", "https://hooks.example.com/y", include_report=True)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200)
    conversation = chat(services)
    task = {"id": "task1", "title": "Digest", "user_id": None, "webhooks": [endpoint["id"]]}
    report = "Invoice of Sig. Mario Rossi, IBAN " + IBAN_OK

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await webhooks.notify_automation(services, task, "completed", conversation, report=report,
                                                    client=client)
    asyncio.run(send())
    assert seen[-1]["report"].startswith("Invoice")                              # not marked: the excerpt goes
    sv.mark_sensitive(conversation, sv.FINANCIAL, "invoice.xml")
    asyncio.run(send())
    assert "report" not in seen[-1] and seen[-1]["report_withheld"] == "confidential"
    assert seen[-1]["status"] == "completed"


def test_channel_never_carries_a_marked_chat(services):
    from tests.unit.integrations.channels.test_channels import OWNER_DC, FakeDiscord, FakeRunner, _discord, _dm, _no_polling_start

    fake, runner = FakeDiscord(), FakeRunner()

    async def scenario():
        channel, _ = _discord(services, fake, runner, [])
        from tests.unit.integrations.channels.test_channels import DISCORD_TOKEN

        channel.tokens.save(DISCORD_TOKEN)
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        await channel.process_update(_dm(OWNER_DC, code)["d"])
        await channel.process_update(_dm(OWNER_DC, "first question")["d"])
        conversation = channel.load_state().conversation_id
        assert "Done" in fake.messages[-1]["content"] and len(runner.requests) == 1
        sv.mark_sensitive(conversation, sv.HEALTH, "labs.hl7")
        await channel.process_update(_dm(OWNER_DC, "and the results?")["d"])
        assert len(runner.requests) == 1 and "confidential" in fake.messages[-1]["content"]
        # mirroring a PC turn of the marked chat: only the notice
        channel.set_mirror(True)
        services.conversations.add_message(conversation, "user", "my potassium?")
        services.conversations.add_message(conversation, "assistant", "Potassium 5.9 mmol/L for Mario Rossi")
        before = len(fake.messages)
        assert await channel.mirror_turn(conversation) is False
        assert all("Potassium" not in m["content"] for m in fake.messages[before:])

    asyncio.run(scenario())


def test_push_of_a_marked_chat_says_only_that_the_answer_is_ready(services, monkeypatch):
    push = services.push
    if push is None:
        pytest.skip("push service not built")
    conversation = chat(services)
    payloads = []
    monkeypatch.setattr(type(push), "available", property(lambda self: True))
    monkeypatch.setattr(push, "public_key", lambda: "key")
    monkeypatch.setattr(push, "_send_one", lambda row, payload, address=None: payloads.append(json.loads(payload)))
    services.database.query("SELECT 1")
    with services.database.transaction() as conn:
        columns = [r[1] for r in conn.execute("PRAGMA table_info(push_subscriptions)").fetchall()]
        values = {"endpoint": "https://push.example.com/1", "p256dh": "k", "auth": "a", "user_id": None,
                  "created_at": "2026-10-09T00:00:00", "restricted": 0}
        names = [c for c in columns if c in values]
        conn.execute(f"INSERT INTO push_subscriptions ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                     tuple(values[c] for c in names))
    asyncio.run(push.send(None, "CarlEgid", "Potassium 5.9", conversation))
    sv.mark_sensitive(conversation, sv.HEALTH, "labs.hl7")
    asyncio.run(push.send(None, "CarlEgid", "Potassium 5.9", conversation))
    assert payloads[0]["body"] == "Potassium 5.9" and "Potassium" not in payloads[1]["body"]


def test_unmarked_chat_is_unchanged(services, monkeypatch):
    """No mark: the expert payload, the dialog and the tool calls are exactly as before (identifiers not touched)."""
    from tests.unit.agents.strategy.test_models_expert_call import fake_transport

    configure_expert(services, monkeypatch, approval="ask")
    sent = fake_transport(monkeypatch)
    conversation = chat(services)
    seen = []

    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], ALLOW_ONCE)

    session = ec.session_for(services, SimpleNamespace(restricted=False, conversation_id=conversation), "t", emit)
    payload = f"Paziente: Mario Rossi {FISCAL}"
    asyncio.run(session.ask(ec.STUCK, "", payload))
    assert sent[0]["messages"][1]["content"] == ec.Scrubber().text(payload)
    [request] = [e for e in seen if e.type == "permission_request"]
    assert request.data["warning"] == "" and "sensitive" not in request.data["arguments"]
    tool = SimpleNamespace(remote_destination=lambda arguments, context: "x", name="t")
    assert sv.tool_gate(tool, {}, SimpleNamespace(conversation_id=conversation, services=services)) == ("", "")
