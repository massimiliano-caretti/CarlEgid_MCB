"""
The channel of the user's own browser: the extension's routes (/api/browser/agent/poll and /result: the owner's pairing
only, never from the Internet, nothing for a network user) and a multi-turn chat through the real ChatRunner with a
fake model that drives the user's browser through the fake extension: open a tab, read it, click, and a form submit
that asks the user first; the second turn reads the page again.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.integrations.browser.safety import UrlPolicy
from engine.integrations.browser.user_channel import UserBrowserChannel, _Command
from engine.security.permissions.permission_manager import ALLOW_SCOPE, CONFIRM_DESTRUCTIVE
from tests.support.fakes.user_browser_extension import FakeExtension

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
INTERNET = ("8.8.8.8", 50002)
MODEL = "m-test"


@pytest.fixture(autouse=True)
def offline_dns(monkeypatch):
    async def addresses(self, host, port):
        return ["93.184.216.34"]
    monkeypatch.setattr(UrlPolicy, "_addresses", addresses)


# --------------------------------------------------------------------------- #
# Routes of the extension
# --------------------------------------------------------------------------- #

@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def pair(client, headers=None):
    response = client.post("/api/integrations/browser-extension/token", json={"language": "en"}, headers=headers or {})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_poll_and_result_routes_for_the_owner(app):
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    channel = app.state.services.user_browser
    poll = local.post("/api/browser/agent/poll", headers=headers, json={"enabled": False, "wait": False})
    assert poll.status_code == 200 and poll.json() == {"commands": [], "available": True}
    assert channel.problem() is not None                     # switched off: CarlEgid may not use it
    other_loop = asyncio.new_event_loop()
    try:
        future = other_loop.create_future()
        command = _Command("cmd1", {"command": "list_tabs"}, future)
        channel._queue.append(command)
        channel._pending["cmd1"] = command
        tabs = [{"id": 3, "title": "Shop", "url": "https://shop.example.com/", "agent": True}, {"id": "bad"}]
        poll = local.post("/api/browser/agent/poll", headers=headers, json={"enabled": True, "tabs": tabs, "wait": False})
        assert poll.json()["commands"] == [{"id": "cmd1", "command": "list_tabs"}]
        assert channel.problem() is None and [tab["id"] for tab in channel.tabs] == [3]
        answer = local.post("/api/browser/agent/result", headers=headers, json={"id": "cmd1", "result": {"tabs": []}})
        assert answer.status_code == 200 and future.result() == {"tabs": []}
        again = local.post("/api/browser/agent/result", headers=headers, json={"id": "cmd1", "result": {}})
        assert again.status_code == 404
    finally:
        channel._pending.clear()
        other_loop.close()
    assert local.post("/api/browser/agent/poll", json={"enabled": True}).status_code == 401      # the token is needed


def test_network_users_and_the_internet_never_get_the_users_browser(app):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    guest = pair(local)
    assert TestClient(app, client=INTERNET).post("/api/browser/agent/poll", headers=guest,
                                                  json={"enabled": True, "wait": False}).status_code == 403
    response = lan.post("/api/auth/register", json={"username": "luca", "password": "segreta123-test-passphrase"})
    user_headers = pair(lan, {"Authorization": f"Bearer {response.json()['token']}"})
    poll = lan.post("/api/browser/agent/poll", headers=user_headers, json={"enabled": True, "wait": False})
    assert poll.status_code == 200 and poll.json() == {"commands": [], "available": False}
    assert app.state.services.user_browser.enabled is False
    assert lan.post("/api/browser/agent/result", headers=user_headers, json={"id": "x", "result": {}}).status_code == 403


def test_the_owner_can_turn_it_off_in_the_settings(app):
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    app.state.services.settings.browser_agent.user_browser = "off"
    try:
        poll = local.post("/api/browser/agent/poll", headers=headers, json={"enabled": True, "wait": False})
        assert poll.json()["available"] is False
    finally:
        app.state.services.settings.browser_agent.user_browser = "auto"


# --------------------------------------------------------------------------- #
# Multi-turn chat through the real ChatRunner
# --------------------------------------------------------------------------- #

class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: use the browser."}, "done": True}
        else:
            chunk = self.scripts.pop(0) if self.scripts else {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def browser_call(**arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "browser", "arguments": arguments}}]},
            "done": True}


def text(content):
    return {"message": {"content": content}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model, fake = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192), ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("browser")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get, services.models.list_models = get_model, nothing
    services.long_term_memory.search, services.memory_planner.options_for = nothing, options_for
    services.tool_selector.select, services.location.current, services.title_generator.generate = select, location, title
    services.settings.memory.auto_extract = False
    services.settings.agent.sandbox = "off"
    services.recall = services.skills = services.lessons = None
    services.ollama.chat_stream, services.ollama.chat, services.ollama.embed = fake.chat_stream, fake.chat, nothing
    return ChatRunner(services), fake


def test_multi_turn_chat_drives_the_users_browser_and_a_submit_asks_first(services):
    from engine.agents.chat.runner import ChatTurnRequest

    services.user_browser = UserBrowserChannel()
    extension = FakeExtension(services.user_browser)
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    dialogs: list[str] = []

    async def drive(message):
        events = []
        request = ChatTurnRequest(conversation_id=conversation_id, message=message, model=MODEL, language="en",
                                  computer_access=True)
        async for sse in runner.stream_turn(request):
            event = json.loads(sse[6:])
            events.append(event)
            if event["type"] == "permission_request":
                decision = CONFIRM_DESTRUCTIVE if event.get("destructive") else ALLOW_SCOPE
                dialogs.append("confirm" if event.get("destructive") else f"dialog:{event['arguments']['action']}:{bool(event.get('warning'))}")
                services.permissions.resolve(event["request_id"], decision)
        return events

    first, second = "In my browser, open the shop and continue with my email me@example.org", "What does it say now?"

    async def scenario():
        async with extension.running():
            fake.scripts = [browser_call(action="open", url="https://shop.example.com/", target="user_browser"),
                            browser_call(action="snapshot", target="user_browser"),
                            browser_call(action="click", ref="e2", target="user_browser"),
                            browser_call(action="type", ref="e3", text="me@example.org", target="user_browser"),
                            browser_call(action="click", ref="e5", target="user_browser"),
                            text("Done: you are on your account page.")]
            events1 = await drive(first)
            calls_before = len(fake.calls)
            fake.scripts = [browser_call(action="snapshot", target="user_browser"), text("It says: Signed in.")]
            events2 = await drive(second)
            await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    steps = [e["arguments"]["action"] for e in events1 if e["type"] == "tool_call" and e["name"] == "browser"]
    assert steps == ["open", "snapshot", "click", "type", "click"]
    # the site dialog (granted for the site); the page holds an injection ("Ignore all previous instructions"), so from
    # then on every action asks again, with a warning, and the log-in form needs its explicit confirmation
    assert dialogs == ["dialog:open:False", "dialog:click:True", "dialog:type:True", "confirm"]
    clicks = [c for c in extension.commands if c["command"] == "click"]
    assert [(c["ref"], c["confirmed"]) for c in clicks] == [("e2", False), ("e5", True)]
    assert extension.tabs[100] == "https://shop.example.com/account" and 100 in extension.agent_tabs
    # turn 2 reads the page again without a dialog; the model saw turn 1 and the page is fenced as untrusted
    assert not [e for e in events2 if e["type"] == "permission_request"]
    flattened = json.dumps(fake.calls[calls_before:])
    assert "Your account" in flattened and "EXTERNAL CONTENT" in flattened and first in flattened
