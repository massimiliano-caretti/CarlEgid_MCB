"""
One conversation across channels, MULTI-TURN through the real ChatRunner (offline model):

  turn 1  written on Telegram (real polling loop against a fake Bot API): the chat is created, the user message
          carries a "channel" card (the PC shows "via Telegram"), the answer goes back to Telegram;
  turn 2  written on the PC in the same chat: the history with the file-less channel card works, nothing is mirrored;
  turn 3  on the PC with mirroring on: question and answer are also sent to Telegram;
  turn 4  a location shared on Telegram: a location card, described to the model as text;
  turn 5  a location sent by the PC (PWA geolocation): validated card, the model sees it; channel turns are never
          mirrored back to their channel.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

MODEL = "channels-test"
MAIN_SYSTEM_START = "You are MainProfile, a personal assistant"
TOKEN = "123456789:AAEfakeTokenForTestsOnly_abcdefghijk"
OWNER_TG = 1001


class FakeModel:
    def __init__(self):
        self.script: list[str] = []
        self.requests: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        main = str(messages[0].get("content") or "").startswith(MAIN_SYSTEM_START)
        if main:
            self.requests.append(json.loads(json.dumps(messages)))
        text = self.script.pop(0) if main and self.script else "Ok."

        async def stream():
            yield {"message": {"content": text}, "done": True}
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    fake = FakeModel()

    async def get_model(name):
        return model

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [services.tools.get("recall")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    return ChatRunner(services), fake


class FakeTelegram:
    def __init__(self):
        self.sent: list[dict] = []
        self.updates: list[dict] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}") if request.headers.get("content-type", "").startswith("application/json") else {}
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 42, "username": "carlegid_test_bot"}})
        if method == "getUpdates":
            pending = [u for u in self.updates if u["update_id"] >= body.get("offset", 0)]
            self.updates = []
            if not pending:
                await asyncio.sleep(0.02)
            return httpx.Response(200, json={"ok": True, "result": pending})
        if method in ("sendMessage", "sendChatAction"):
            if method == "sendMessage":
                self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        return httpx.Response(404, json={"ok": False, "description": "Not Found"})


def _message(update_id, text=None, **extra):
    message = {"message_id": update_id, "from": {"id": OWNER_TG, "is_bot": False, "first_name": "Max", "language_code": "it"},
               "chat": {"id": OWNER_TG, "type": "private"}, **extra}
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


async def _until(condition, timeout=20.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.02)


async def _drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def _texts(fake):
    return [m["text"] for m in fake.sent]


def test_one_conversation_across_telegram_and_the_pc(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.integrations.channels.manager import ChannelManager
    from engine.integrations.telegram_bridge import TelegramApi, TelegramBridge

    runner, model = offline_runner(services)
    telegram = FakeTelegram()
    bridge = TelegramBridge(services, runner, api_factory=lambda token: TelegramApi(
        token, api_base="https://fake.telegram", transport=httpx.MockTransport(telegram.handler)))
    bridge.config = {**bridge.config, "max_messages_per_minute": 100, "model": MODEL}
    services.channels = ChannelManager(services, runner, adapters=[bridge])

    async def scenario():
        bridge.tokens.save(TOKEN)
        code = await bridge.begin_pairing(None)                          # starts the real polling loop
        telegram.updates.append(_message(1, f"/start {code}"))
        await _until(lambda: bridge.load_state().paired and telegram.sent)
        bridge.set_follow(False)          # the classic mirroring (the live replica: tests/unit/integrations/channels/test_remote_control_telegram.py)
        # Turn 1, from Telegram
        model.script = ["Ciao dal telefono!"]
        telegram.updates.append(_message(2, "ciao, sono in giro"))
        await _until(lambda: any("Ciao dal telefono" in t for t in _texts(telegram)))
        cid = bridge.load_state().conversation_id
        assert cid and services.conversations.get_conversation(cid)["title"] in ("Telegram", "Title")
        # Turn 2, on the PC in the same chat (mirroring off)
        model.script = ["Risposta sul PC."]
        second = await _drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="continuo dal PC", model=MODEL)))
        await asyncio.sleep(0.1)
        assert not any("Risposta sul PC" in t for t in _texts(telegram))
        # Turn 3, on the PC with mirroring on
        bridge.bind_conversation(cid, mirror=True)
        assert services.channels.bindings(cid) == [{"name": "telegram", "label": "Telegram", "mirror": True, "running": True}]
        model.script = ["Risposta speculare."]
        third = await _drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="e adesso?", model=MODEL)))
        await _until(lambda: any("Risposta speculare" in t for t in _texts(telegram)))
        # Turn 4, a location shared on Telegram
        model.script = ["Sei a Milano."]
        telegram.updates.append(_message(3, location={"latitude": 45.4642, "longitude": 9.19, "horizontal_accuracy": 20}))
        await _until(lambda: any("Sei a Milano" in t for t in _texts(telegram)))
        # Turn 5, a location sent by the PC / PWA (validated), plus an invalid card that is dropped
        model.script = ["Vicino al Duomo."]
        fifth = await _drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=cid, message="cosa c'è qui vicino?", model=MODEL,
            cards=[{"kind": "location", "lat": 45.4641, "lon": 9.1919, "accuracy_m": 8}, {"kind": "image", "path": "/etc/passwd"}])))
        await _until(lambda: any("Vicino al Duomo" in t for t in _texts(telegram)))
        await services.channels.stop_all()
        return cid, second, third, fifth

    cid, *pc_turns = asyncio.run(scenario())
    for events in pc_turns:
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"

    messages = services.conversations.list_messages(cid)
    users = [m for m in messages if m["role"] == "user"]
    assert [m["content"].split("\n\n")[-1] for m in users] == [
        "ciao, sono in giro", "continuo dal PC", "e adesso?", "I am sharing my location.", "cosa c'è qui vicino?"]
    channel_cards = [[a for a in m.get("attachments") or [] if a.get("kind") == "channel"] for m in users]
    assert [len(c) for c in channel_cards] == [1, 0, 0, 1, 0]
    assert channel_cards[0][0]["channel"] == "telegram" and channel_cards[0][0]["label"] == "Telegram"
    locations = [a for m in users for a in m.get("attachments") or [] if a.get("kind") == "location"]
    assert [(loc["lat"], loc["lon"]) for loc in locations] == [(45.4642, 9.19), (45.4641, 9.1919)]
    assert not any(a.get("path") == "/etc/passwd" for m in users for a in m.get("attachments") or [])

    # the model saw the whole shared conversation and the locations as text
    last_request = "\n".join(str(m.get("content")) for m in model.requests[-1])
    assert "ciao, sono in giro" in last_request and "continuo dal PC" in last_request
    assert "[Location shared by the user: latitude 45.4642, longitude 9.19, accuracy about 20 m]" in last_request
    assert "[Location shared by the user: latitude 45.4641, longitude 9.1919, accuracy about 8 m]" in last_request
    # channel turns are never mirrored back; PC turns only with mirroring on
    # the bridge's own text in the app's language (language_code "it", G:001.0186)
    mirrored = [t for t in _texts(telegram) if t.startswith("Sul PC hai chiesto")]
    assert mirrored == ["Sul PC hai chiesto: e adesso?", "Sul PC hai chiesto: cosa c'è qui vicino?"]


def test_mirroring_only_for_pc_turns_of_the_bound_chat(services):
    from engine.integrations.channels.manager import ChannelManager

    calls = []

    class Adapter:
        name, label, running = "fake", "Fake", True

        def __init__(self, conversation_id, mirror=True, paired=True):
            self.state = SimpleNamespace(paired=paired, mirror=mirror, conversation_id=conversation_id)

        def load_state(self):
            return self.state

        async def mirror_turn(self, conversation_id):
            calls.append(conversation_id)
            return True

        async def stop(self):
            pass

    async def scenario():
        manager = ChannelManager(services, None, adapters=[Adapter("c1")])
        manager.turn_finished("c1", SimpleNamespace(channel="fake", temporary=False))      # came from the channel
        manager.turn_finished("c2", SimpleNamespace(channel=None, temporary=False))        # another chat
        manager.turn_finished("c1", SimpleNamespace(channel=None, temporary=True))         # temporary chat
        manager.turn_finished("c1", SimpleNamespace(channel=None, temporary=False))        # mirrored
        await asyncio.sleep(0.05)
        manager.replace(Adapter("c1", mirror=False))
        manager.turn_finished("c1", SimpleNamespace(channel=None, temporary=False))
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert calls == ["c1"]
