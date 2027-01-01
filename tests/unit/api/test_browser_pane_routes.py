"""
UNS-26: the browser pane's routes (engine/api/routes/integrations/browser_pane.py) through the real engine under the
response-contract guard, with a fake browser: owner only (a network user gets 403 on every route), the chat must be
the owner's, the address bar, take over, input, the pictures of the steps, stop and close; the stream's events come
from the same feed (its generator read directly: a test client cannot end an endless stream cleanly).
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from engine.integrations.browser import detection, pane_actions, pane_feed
from engine.integrations.browser.sessions import BrowserSessionManager
from tests.support.fakes.pane_browser import JPEG, launcher

LOCAL, LAN = ("127.0.0.1", 50000), ("192.168.1.50", 50001)


async def _public(host, port):
    return ["93.184.216.34"]


@pytest.fixture()
def app(isolated_settings, monkeypatch):
    from engine.main import create_app

    pane_feed.reset()
    monkeypatch.setattr(pane_feed, "STEP_FRAME_S", 0.0)
    pane_actions._detected = (float("inf"), detection.Availability(True, "playwright", None, note="a note"))
    original = pane_actions.UrlPolicy.from_settings

    def resolving(cls, settings):
        policy = original(settings)
        policy._resolver = _public
        return policy
    monkeypatch.setattr(pane_actions.UrlPolicy, "from_settings", classmethod(resolving))
    application = create_app()
    pages: list = []
    with TestClient(application, client=LOCAL) as client:     # one event loop for the requests: tasks live on
        application.state.services.browsers = BrowserSessionManager(launcher=launcher(pages))
        application.state.pages = pages
        application.state.owner_client = client
        yield application
    pane_feed.reset()
    pane_actions._detected = None


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_the_owner_drives_the_pane_of_his_chat(app):
    api = app.state.owner_client
    chat = _ok(api.post("/api/conversations", json={"title": "Pane"}))["id"]
    base = f"/api/browser-pane/{chat}"
    view = _ok(api.get(base))
    assert not view["open"] and view["available"] and view["note"] == "a note" and view["steps"] == []
    refused = api.post(f"{base}/open", json={"url": "http://localhost:9/"})
    assert refused.status_code == 409 and refused.json()["detail_key"] == "Address refused: {problem}"
    opened = _ok(api.post(f"{base}/open", json={"url": "news.example.org/"}))
    assert opened["open"] and opened["url"] == "https://news.example.org/" and opened["steps"][-1]["by"] == "user"
    assert api.post(f"{base}/input", json={"kind": "click", "x": 0.2, "y": 0.3}).status_code == 409   # not held
    assert _ok(api.post(f"{base}/hold", json={"on": True}))["held"]
    _ok(api.post(f"{base}/input", json={"kind": "scroll", "dy": 300}))
    assert app.state.pages[0].inputs == [("scroll", {"dy": 300})]
    assert api.post(f"{base}/input", json={"kind": "boom"}).status_code == 400
    assert not _ok(api.post(f"{base}/hold", json={"on": False}))["held"]
    time.sleep(0.3)                                      # the pictures of the steps are taken just after them
    frame_id = next(step["frame"] for step in reversed(_ok(api.get(base))["steps"]) if step["frame"])
    picture = api.get(f"{base}/frames/{frame_id}")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"
    assert picture.content.startswith(JPEG) and picture.headers["cache-control"] == "no-store"
    assert api.get(f"{base}/frames/999999").status_code == 404
    stopped = _ok(api.post(f"{base}/stop"))
    assert stopped["stopped"] is False                   # no answer was running
    closed = _ok(api.post(f"{base}/close"))
    assert not closed["open"] and app.state.pages[0].closed and api.get(f"{base}/frames/{frame_id}").status_code == 404


def test_network_users_and_other_chats_are_refused(app):
    local = TestClient(app, client=LOCAL)
    chat = _ok(local.post("/api/conversations", json={}))["id"]
    lan = TestClient(app, client=LAN)
    for method, path in (("get", ""), ("get", "/stream"), ("get", "/frames/1"), ("post", "/open"), ("post", "/hold"),
                         ("post", "/input"), ("post", "/stop"), ("post", "/close")):
        response = getattr(lan, method)(f"/api/browser-pane/{chat}{path}", **({"json": {}} if method == "post" else {}))
        assert response.status_code in (401, 403), (path, response.status_code)
    assert local.get("/api/browser-pane/not-a-chat").status_code == 404


def test_the_stream_sends_the_state_then_steps_and_pictures(app):
    from engine.api.routes.integrations.browser_pane import updates

    services = app.state.services
    chat = _ok(TestClient(app, client=LOCAL).post("/api/conversations", json={}))["id"]

    async def run():
        session = await services.browsers.open(chat, pane_actions.LaunchOptions())
        await session.page.goto("https://news.example.org/")
        stream = updates(services, None, chat, keepalive_s=0.05)
        first = await stream.__anext__()
        assert first.startswith("event: state\n") and json.loads(first.split("data: ", 1)[1])["open"]
        session.record("open https://news.example.org/")
        seen = []
        while len(seen) < 3:
            seen.append(await asyncio.wait_for(stream.__anext__(), 2))
        kinds = [block.split("\n", 1)[0] for block in seen]
        assert "event: step" in kinds and "event: frame" in kinds
        frame = json.loads(next(block for block in seen if block.startswith("event: frame")).split("data: ", 1)[1])
        assert frame["image"] and frame["url"] == "https://news.example.org/"
        await stream.aclose()
        assert not pane_feed.feed_of(chat).listeners       # the pane left: nobody listens any more
        await services.browsers.close_conversation(chat)
    asyncio.run(run())
