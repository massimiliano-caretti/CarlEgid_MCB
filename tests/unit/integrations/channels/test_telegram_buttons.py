"""
Approval buttons on Telegram (integrations.telegram.approval_buttons, engine/integrations/channels/telegram_buttons.py)
and the risk tiers behind them (approval_risk.py): one tap for low risk, a second Confirm for medium, no Approve for
high; the one-time token (double taps, expiry, an answer on the PC), only the paired user in the paired private chat,
every accepted tap answered, the buttons disabled with the outcome, the typed codes still working, and the switch off
identical to today. Everything against a fake Bot API (httpx.MockTransport): nothing reaches Telegram.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from engine.integrations.channels import approval_risk
from engine.integrations.channels.common import Inbound
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, FakeTelegram, _paired, _update

SHELL = {"type": "permission_request", "request_id": "r1", "tool": "run_shell", "summary": "Run: make deploy",
         "arguments": {"command": "make deploy"}}
SETTINGS = SimpleNamespace(approval_channel="", approval_timeout_s=60)


class ButtonTelegram(FakeTelegram):
    """Records every call; editMessageText with a disabled button can be refused (an older server)."""

    def __init__(self, refuse_disabled: bool = False, refuse_buttons: bool = False):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self.refuse_disabled, self.refuse_buttons = refuse_disabled, refuse_buttons

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}") if request.headers.get("content-type", "").startswith("application/json") else {}
        self.calls.append((method, body))
        if method in ("answerCallbackQuery", "editMessageText"):
            markup = json.dumps(body.get("reply_markup") or {})
            if method == "editMessageText" and self.refuse_disabled and '"disabled"' in markup:
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse reply keyboard"})
            return httpx.Response(200, json={"ok": True, "result": True})
        if method == "sendMessage" and self.refuse_buttons and body.get("reply_markup"):
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: button style is invalid"})
        return super().handler(request)

    def of(self, method: str) -> list[dict]:
        return [body for name, body in self.calls if name == method]


class Decisions:
    def __init__(self, services):
        self.made: list[tuple[str, str]] = []
        services.permissions.resolve = self.resolve

    def resolve(self, request_id, decision):
        if any(made[0] == request_id for made in self.made):
            return False
        self.made.append((request_id, decision))
        return True


async def _asking(services, fake, event=SHELL, on=True, folder=None, settings=SETTINGS):
    bridge, code = await _paired(services, fake)
    await bridge.process_update(_update(1, OWNER_TG, code))
    bridge.config = {**bridge.config, "approval_buttons": on}
    bridge._poller = asyncio.get_running_loop().create_future()            # "running" without polling
    bridge.task_folder = lambda conversation_id: folder
    relay = bridge.approval_relay()
    await relay.ask(bridge, OWNER_CHAT, "c1", event, "Max", settings)
    return bridge, relay


def _tap(data: str, message_id: int, sender: int = OWNER_TG, chat: int = OWNER_CHAT, kind: str = "private",
         update_id: int = 50) -> dict:
    return {"update_id": update_id, "callback_query": {
        "id": f"q{update_id}", "from": {"id": sender, "is_bot": False, "first_name": "Max"}, "chat_instance": "1",
        "data": data, "message": {"message_id": message_id, "chat": {"id": chat, "type": kind}}}}


def _buttons(body: dict) -> list[dict]:
    return [button for row in body["reply_markup"]["inline_keyboard"] for button in row]


def _request(fake) -> dict:
    return next(body for body in fake.of("sendMessage") if body.get("reply_markup"))


# --------------------------------------------------------------------------- #
# The risk tiers (the permission guardian's own)
# --------------------------------------------------------------------------- #

def test_risk_tiers_follow_the_permission_system(tmp_path):
    read = {"tool": "read_file", "arguments": {"path": "src/app.py"}}
    assert approval_risk.risk_of(read, tmp_path) == "low"
    assert approval_risk.risk_of(read, None) == "medium"                                  # no folder: not known inside
    assert approval_risk.risk_of({"tool": "read_file", "arguments": {"path": "/etc/passwd"}}, tmp_path) == "medium"
    assert approval_risk.risk_of(dict(read, warning="after web content"), tmp_path) == "medium"
    assert approval_risk.risk_of(dict(read, impact={"ask": ["file_read_outside"]}), tmp_path) == "medium"
    assert approval_risk.risk_of(SHELL, tmp_path) == "medium"                              # a command
    assert approval_risk.risk_of(dict(SHELL, impact={"ask": ["network"], "hosts": ["x.org"]}), tmp_path) == "medium"
    assert approval_risk.risk_of({"tool": "git_push", "arguments": {}}, tmp_path) == "high"   # outward
    assert approval_risk.risk_of(dict(SHELL, impact={"ask": ["git_remote"]}), tmp_path) == "high"
    assert approval_risk.risk_of(dict(read, destructive={"paths": ["a"]}), tmp_path) == "high"
    assert approval_risk.risk_of(dict(read, guardian={"risk": "high"}), tmp_path) == "high"  # the higher one wins
    assert approval_risk.risk_of({"tool": "some_mcp_tool"}, tmp_path) == "medium"           # unknown: never low
    assert approval_risk.detail_of(SHELL) == "$ make deploy"
    edit = {"tool": "edit_file", "arguments": {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}}
    assert approval_risk.detail_of(edit) == "a.py\n- x = 1\n+ x = 2"


# --------------------------------------------------------------------------- #
# Low, medium, high
# --------------------------------------------------------------------------- #

def test_low_risk_is_one_tap_and_a_second_tap_finds_nothing(services, tmp_path):
    fake, decisions = ButtonTelegram(), Decisions(services)
    low = dict(SHELL, tool="read_file", arguments={"path": "README.md"}, summary="Read README.md")

    async def scenario():
        bridge, relay = await _asking(services, fake, low, folder=tmp_path)
        body = _request(fake)
        approve, deny, on_pc = _buttons(body)
        assert (approve["style"], deny["style"], "style" in on_pc) == ("success", "danger", False)
        assert approve["text"] == "Approve" and on_pc["text"] == "Open on the PC"
        token = approve["callback_data"].split(":", 1)[1]
        assert len(approve["callback_data"].encode()) <= 64 and len(token) >= 20
        assert deny["callback_data"] == f"d:{token}" and on_pc["callback_data"] == f"p:{token}"
        message_id = len(fake.sent)
        await bridge.process_update(_tap(on_pc["callback_data"], message_id, update_id=51))
        assert decisions.made == [] and "waiting there" in fake.of("answerCallbackQuery")[-1]["text"]
        await bridge.process_update(_tap(approve["callback_data"], message_id, update_id=52))
        await bridge.process_update(_tap(approve["callback_data"], message_id, update_id=53))   # double tap
        return relay

    relay = asyncio.run(scenario())
    assert decisions.made == [("r1", "allow_once")] and relay.waiting() == []
    answers = fake.of("answerCallbackQuery")
    assert [a["callback_query_id"] for a in answers] == ["q51", "q52", "q53"]               # every tap answered
    assert answers[1]["text"] == "✔ Approved" and answers[2]["text"] == "That request is no longer waiting."
    closed = fake.of("editMessageText")[-1]
    assert closed["reply_markup"] == {"inline_keyboard": [[{"text": "✔ Approved", "disabled": {}}]]}
    assert any(body["text"].startswith("✔ Approved: Read README.md") for body in fake.sent)


def test_medium_risk_shows_the_command_and_needs_confirm(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake)
        approve, _, _ = _buttons(_request(fake))
        message_id = len(fake.sent)
        await bridge.process_update(_tap(approve["callback_data"], message_id, update_id=51))
        assert decisions.made == []                                                       # the first tap approves nothing
        step = fake.of("editMessageText")[-1]
        assert "$ make deploy" in step["text"] and "then confirm" in step["text"]
        confirm, deny, _ = _buttons(step)
        assert confirm["text"] == "Confirm" and confirm["style"] == "primary" and deny["style"] == "danger"
        assert confirm["callback_data"].split(":")[1] != approve["callback_data"].split(":")[1]   # a fresh token
        await bridge.process_update(_tap(approve["callback_data"], message_id, update_id=52))    # the spent token
        assert decisions.made == [] and relay.waiting()
        await bridge.process_update(_tap("c:" + approve["callback_data"].split(":")[1], message_id, update_id=53))
        assert decisions.made == []
        await bridge.process_update(_tap(confirm["callback_data"], message_id, update_id=54))

    asyncio.run(scenario())
    assert decisions.made == [("r1", "allow_once")]
    assert len(fake.of("answerCallbackQuery")) == 4


def test_high_risk_has_no_approve_and_only_the_pc_can_approve(services):
    fake, decisions = ButtonTelegram(), Decisions(services)
    push = dict(SHELL, tool="git_push", arguments={"remote": "origin"}, summary="Push to origin")

    async def scenario():
        bridge, relay = await _asking(services, fake, push)
        body = _request(fake)
        labels = [b["text"] for b in _buttons(body)]
        assert labels == ["Deny", "Open on the PC"] and "approved only in CarlEgid" in body["text"]
        token = _buttons(body)[0]["callback_data"].split(":")[1]
        message_id = len(fake.sent)
        await bridge.process_update(_tap(f"a:{token}", message_id, update_id=51))          # a forged Approve
        await bridge.process_update(_tap(f"c:{token}", message_id, update_id=52))
        code = relay.waiting()[0].code
        await bridge.process_update(_update(60, OWNER_TG, f"approve {code}"))                # typed: refused too
        assert decisions.made == [] and "approved only in CarlEgid" in fake.sent[-1]["text"]
        await bridge.process_update(_tap(f"d:{token}", message_id, update_id=53))

    asyncio.run(scenario())
    assert decisions.made == [("r1", "deny")]
    assert "only in CarlEgid" in fake.of("answerCallbackQuery")[0]["text"]
    assert fake.of("editMessageText")[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "✖ Denied"


# --------------------------------------------------------------------------- #
# Who may tap, and when
# --------------------------------------------------------------------------- #

def test_taps_from_anybody_else_get_no_answer_at_all(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake, dict(SHELL, tool="read_file", arguments={"path": "a"}))
        deny = _buttons(_request(fake))[1]["callback_data"]
        message_id = len(fake.sent)
        await bridge.process_update(_tap(deny, message_id, sender=STRANGER_TG, update_id=51))       # another user
        await bridge.process_update(_tap(deny, message_id, chat=-100, kind="group", update_id=52))  # a group
        inline = _tap(deny, message_id, update_id=53)
        del inline["callback_query"]["message"]
        inline["callback_query"]["inline_message_id"] = "abc"                                  # no chat to check
        await bridge.process_update(inline)
        await bridge.process_update(_tap(deny, message_id + 99, update_id=54))                 # another message
        await bridge.process_update(_tap("d:not-a-token", message_id, update_id=55))
        assert relay.waiting()

    asyncio.run(scenario())
    assert decisions.made == []
    assert [a["callback_query_id"] for a in fake.of("answerCallbackQuery")] == ["q54", "q55"]   # the owner's only


def test_an_expired_request_disables_its_buttons_and_its_token(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        settings = SimpleNamespace(approval_channel="", approval_timeout_s=0.05)
        bridge, relay = await _asking(services, fake, settings=settings)
        approve = _buttons(_request(fake))[0]["callback_data"]
        message_id = len(fake.sent)
        await asyncio.sleep(0.2)
        await bridge.process_update(_tap(approve, message_id, update_id=51))

    asyncio.run(scenario())
    assert decisions.made == [("r1", "deny")]                                                 # the expiry, never the tap
    assert fake.of("editMessageText")[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "⌛ Expired"
    assert fake.of("answerCallbackQuery")[-1]["text"] == "That request is no longer waiting."


def test_an_answer_on_the_pc_greys_the_buttons(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake)
        relay.resolved("r1")
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert decisions.made == []
    assert fake.of("editMessageText")[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "💻 Answered in CarlEgid"


def test_typed_codes_still_work_beside_the_buttons(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake)
        code = relay.waiting()[0].code
        await bridge.process_update(_update(60, OWNER_TG, f"approve {code}"))

    asyncio.run(scenario())
    assert decisions.made == [("r1", "allow_once")]
    assert fake.of("editMessageText")[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "✔ Approved"


# --------------------------------------------------------------------------- #
# Fallbacks and the switch off
# --------------------------------------------------------------------------- #

def test_an_older_server_gets_the_outcome_in_the_text_or_the_plain_request(services):
    fake, decisions = ButtonTelegram(refuse_disabled=True), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake)
        deny = _buttons(_request(fake))[1]["callback_data"]
        await bridge.process_update(_tap(deny, len(fake.sent), update_id=51))

    asyncio.run(scenario())
    assert decisions.made == [("r1", "deny")]
    last = fake.of("editMessageText")[-1]
    assert "reply_markup" not in last and last["text"].endswith("✖ Denied")

    plain, decisions = ButtonTelegram(refuse_buttons=True), Decisions(services)
    asyncio.run(_asking(services, plain))
    assert 'Reply "approve' in plain.sent[-1]["text"] and "reply_markup" not in plain.sent[-1]


def test_switch_off_sends_today_s_text_and_ignores_taps(services):
    fake, decisions = ButtonTelegram(), Decisions(services)

    async def scenario():
        bridge, relay = await _asking(services, fake, dict(SHELL, tool="git_push"), on=False)
        assert bridge.update_kinds() == ["message"]
        pending = relay.waiting()[0]
        await bridge.process_update(_tap(f"a:{pending.token}", len(fake.sent), update_id=51))
        assert not pending.pc_only and pending.handle is None
        await bridge.process_update(_update(60, OWNER_TG, f"approve {pending.code}"))      # typed approve, as today

    asyncio.run(scenario())
    request = next(body for body in fake.sent if "asks: git_push" in body["text"])
    assert set(request) == {"chat_id", "text", "link_preview_options"}                         # no buttons
    assert fake.of("answerCallbackQuery") == [] and fake.of("editMessageText") == []
    assert decisions.made == [("r1", "allow_once")]


def test_the_relay_without_buttons_is_unchanged_for_other_channels(services):
    from tests.support.channel_tasks import TaskChannel, pair

    channel = TaskChannel(services, None)
    pair(channel)
    decisions = Decisions(services)

    async def scenario():
        relay = channel.approval_relay()
        await relay.ask(channel, "max", "c1", dict(SHELL, tool="git_push"), "Max", SETTINGS)
        code = relay.waiting()[0].code
        assert await relay.answer(channel, Inbound(sender_id="max", address="max", text=f"approve {code}",
                                                   direct=True), channel.load_state())

    asyncio.run(scenario())
    assert decisions.made == [("r1", "allow_once")]                                             # no tier without buttons
