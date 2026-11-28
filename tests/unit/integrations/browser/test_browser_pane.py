"""
The browser pane (UNS-26): the browser's detection (the build Playwright expects, else the installed Chrome, with the
note), the feed of a chat's browser (steps, throttled pictures, live pictures only while a pane watches, everything
forgotten when the browser closes), the user's own address bar, take over and input (pane_actions), the WEB button for
the browser's own requests and the browser tool waiting while the user holds the page. Fake pages only; one real
headless check runs when a browser launches on this computer (skipped otherwise).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.core.platform import net_block
from engine.integrations.browser import detection, pane_actions, pane_feed
from engine.integrations.browser.backend import LaunchOptions
from engine.integrations.browser.safety import WEB_BUTTON_REFUSAL, with_web_button
from engine.integrations.browser.sessions import BrowserSessionManager
from tests.support.fakes.pane_browser import JPEG, PanePage, launcher

CHAT = "chat-pane"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    pane_feed.reset()
    monkeypatch.setattr(pane_feed, "STEP_FRAME_S", 0.0)
    monkeypatch.setattr(pane_feed, "LIVE_FRAME_S", 0.05)
    pane_actions._detected = (float("inf"), detection.Availability(True, "playwright", None))
    yield
    pane_feed.reset()
    pane_actions._detected = None


@pytest.fixture()
def web_button(tmp_path):
    net_block.configure(tmp_path, owner_id="owner-1")
    yield net_block
    net_block.configure(None)


def _settings(tmp_path, **browser):
    from engine.core.settings import BrowserAgentSettings
    config = BrowserAgentSettings(**browser)
    agent = SimpleNamespace(research_allowed_sites=[], research_blocked_sites=["spam.example.org"])
    return SimpleNamespace(browser_agent=config, agent=agent, server=SimpleNamespace(rebinding_guard=False),
                           paths=SimpleNamespace(data_dir=str(tmp_path)), data_dir=str(tmp_path))


async def _public(host, port):
    return ["93.184.216.34"]


@pytest.fixture()
def pane(tmp_path, monkeypatch):
    pages: list[PanePage] = []
    services = SimpleNamespace(browsers=BrowserSessionManager(launcher=launcher(pages)), settings=_settings(tmp_path))
    original = pane_actions.UrlPolicy.from_settings
    monkeypatch.setattr(pane_actions.UrlPolicy, "from_settings", classmethod(
        lambda cls, settings: _resolving(original(settings))))
    monkeypatch.setattr("engine.agents.specialists.research_plan.saved_sites", lambda settings, user_id: None)
    return SimpleNamespace(services=services, pages=pages)


def _resolving(policy):
    policy._resolver = _public
    return policy


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def _playwright(tmp_path, monkeypatch, revision="1243"):
    package = tmp_path / "site" / "playwright"
    (package / "driver" / "package").mkdir(parents=True)
    (package / "driver" / "package" / "browsers.json").write_text(json.dumps(
        {"browsers": [{"name": "chromium", "revision": revision}, {"name": "firefox", "revision": "1"}]}))
    spec = SimpleNamespace(submodule_search_locations=[str(package)])
    monkeypatch.setattr(detection.importlib.util, "find_spec", lambda name: spec if name == "playwright" else None)
    cache = tmp_path / "ms-playwright"
    cache.mkdir()
    monkeypatch.setattr(detection, "browser_roots", lambda: [str(cache)])
    return cache


def _build(cache, name, program=None):
    folder = cache / name
    folder.mkdir()
    (folder / "INSTALLATION_COMPLETE").write_text("")
    if program:
        (folder / "chrome-linux64").mkdir()
        binary = folder / "chrome-linux64" / program
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)


def test_the_build_playwright_expects_is_used_when_it_is_there(tmp_path, monkeypatch):
    cache = _playwright(tmp_path, monkeypatch)
    _build(cache, "chromium-1243")
    _build(cache, "chromium_headless_shell-1243")
    found = detection.detect_backend()
    assert found.ok and found.executable is None and found.note == ""
    assert detection.expected_revision() == "1243"


def test_another_build_is_not_counted_and_the_installed_chrome_is_used(tmp_path, monkeypatch):
    cache = _playwright(tmp_path, monkeypatch)
    _build(cache, "chromium-1248")                       # left by another project's Playwright
    monkeypatch.setattr("engine.tools.web.headless_browser.find_browser", lambda: "/usr/bin/google-chrome")
    found = detection.detect_backend()
    assert found.ok and found.executable == "/usr/bin/google-chrome"
    assert "1243 is not installed" in found.note and "chromium-1248" in found.note and "owner's OK" in found.note
    monkeypatch.setattr("engine.tools.web.headless_browser.find_browser", lambda: None)
    missing = detection.detect_backend()
    assert not missing.ok and "1243" in missing.reason and "no Google Chrome" in missing.reason


def test_only_the_full_build_is_driven_by_its_own_program(tmp_path, monkeypatch):
    cache = _playwright(tmp_path, monkeypatch)
    _build(cache, "chromium-1243", program="chrome")
    found = detection.detect_backend()
    assert found.ok and found.executable.endswith("chrome-linux64/chrome") and "headless build 1243" in found.note


def test_backend_still_exports_detection():
    from engine.integrations.browser import backend
    assert backend.detect_backend is detection.detect_backend and backend.Availability is detection.Availability


# --------------------------------------------------------------------------- #
# The feed
# --------------------------------------------------------------------------- #

async def _open(manager, conversation=CHAT, headless=True):
    return await manager.open(conversation, LaunchOptions(headless=headless))


def test_steps_get_their_picture_and_reach_a_watching_pane():
    async def run():
        pages = []
        manager = BrowserSessionManager(launcher=launcher(pages))
        session = await _open(manager)
        feed = pane_feed.feed_of(CHAT, create=True)
        feed.session = session
        listener = await feed.subscribe()
        assert pages[0].on_frame is not None                 # live pictures only now that a pane watches
        await session.page.goto("https://news.example.org/")
        session.snapshot = await session.page.snapshot()
        session.record("open https://news.example.org/")
        await asyncio.sleep(0.1)
        events, frame = listener.take()
        assert [kind for kind, _ in events] == ["step"] and events[0][1]["text"] == "open https://news.example.org/"
        assert frame["step"] == 1 and frame["url"] == "https://news.example.org/" and frame["title"] == "News"
        assert feed.frames[frame["id"]].startswith(JPEG) and feed.steps[0].frame == frame["id"]
        feed.leave(listener)
        await asyncio.sleep(0)
        assert pages[0].live_stopped == 1                    # the last pane gone: no more live pictures
        await manager.close_conversation(CHAT)
        assert pane_feed.feed_of(CHAT) is None              # its steps and pictures went with the browser
    asyncio.run(run())


def test_steps_close_together_share_one_picture(monkeypatch):
    monkeypatch.setattr(pane_feed, "STEP_FRAME_S", 0.2)

    async def run():
        pages = []
        manager = BrowserSessionManager(launcher=launcher(pages))
        session = await _open(manager)
        for index in range(5):
            session.record(f"type e{index}")
        await asyncio.sleep(0.4)
        feed = pane_feed.feed_of(CHAT)
        assert len(feed.steps) == 5 and pages[0].frames_taken == 1
        assert [step.frame is not None for step in feed.steps] == [False] * 4 + [True]
    asyncio.run(run())


def test_live_pictures_are_throttled_and_the_last_one_always_arrives():
    async def run():
        pages = []
        manager = BrowserSessionManager(launcher=launcher(pages))
        session = await _open(manager)
        feed = pane_feed.feed_of(CHAT, create=True)
        feed.session = session
        listener = await feed.subscribe()
        for index in range(10):
            pages[0].on_frame(JPEG + bytes([index]))
        first = listener.take()[1]
        assert first["image"]                                # the first at once
        await asyncio.sleep(0.15)
        last = listener.take()[1]
        import base64
        assert base64.b64decode(last["image"]).endswith(bytes([9]))   # the newest, after the throttle
        assert len([key for key in feed.frames]) == 1        # only the newest live picture is kept
    asyncio.run(run())


def test_pictures_stay_within_the_memory_bound(monkeypatch):
    monkeypatch.setattr(pane_feed, "MAX_FRAME_BYTES", 60)

    async def run():
        manager = BrowserSessionManager(launcher=launcher([]))
        session = await _open(manager)
        for index in range(6):
            session.record(f"scroll {index}")
            await asyncio.sleep(0.08)
        feed = pane_feed.feed_of(CHAT)
        assert sum(len(image) for image in feed.frames.values()) <= 60 or len(feed.frames) == 1
        assert feed.steps[-1].frame is not None and feed.steps[0].frame is None
    asyncio.run(run())


def test_preview_sessions_and_the_users_own_browser():
    async def run():
        manager = BrowserSessionManager(launcher=launcher([]))
        preview = await _open(manager, f"{CHAT}#preview")
        preview.record("preview http://localhost:5173/")
        assert pane_feed.feed_of(CHAT) is None and pane_feed.feed_of(f"{CHAT}#preview") is None
        users = BrowserSessionManager(launcher=launcher([]), kind="user_browser")
        theirs = await _open(users)
        theirs.record("open https://news.example.org/")
        assert pane_feed.feed_of(CHAT).steps[0].by == "user_browser"
        await users.close_conversation(CHAT)                 # their browser's session ending changes nothing
        assert pane_feed.feed_of(CHAT) is not None
    asyncio.run(run())


def test_the_users_browser_never_becomes_the_pictures_source():
    async def run():
        users = BrowserSessionManager(launcher=launcher([]), kind="user_browser")
        theirs = await _open(users)
        theirs.record("use tab 2")                           # before CarlEgid's own browser exists
        agents = BrowserSessionManager(launcher=launcher([]))
        ours = await _open(agents)
        ours.record("open https://news.example.org/")
        feed = pane_feed.feed_of(CHAT)
        assert feed.session is ours
        await agents.close_conversation(CHAT)
        assert pane_feed.feed_of(CHAT) is None              # forgotten with CarlEgid's browser
    asyncio.run(run())


def test_a_held_page_goes_back_when_no_pane_returns(monkeypatch):
    monkeypatch.setattr(pane_feed, "HOLD_GRACE_S", 0.05)

    async def run():
        manager = BrowserSessionManager(launcher=launcher([]))
        session = await _open(manager)
        feed = pane_feed.feed_of(CHAT, create=True)
        feed.session = session
        first = await feed.subscribe()
        session.held = True
        feed.leave(first)
        back = await feed.subscribe()                       # the tab came back in time: still held
        await asyncio.sleep(0.1)
        assert session.held
        feed.leave(back)
        await asyncio.sleep(0.1)
        assert not session.held and "went back to CarlEgid" in session.log[-1]
    asyncio.run(run())


def test_the_feeds_are_bounded(monkeypatch):
    monkeypatch.setattr(pane_feed, "MAX_FEEDS", 3)
    for index in range(5):
        pane_feed.feed_of(f"chat-{index}", create=True)
    assert len(pane_feed._FEEDS) == 3 and pane_feed.feed_of("chat-0") is None


# --------------------------------------------------------------------------- #
# The WEB button for the browser
# --------------------------------------------------------------------------- #

def test_a_red_web_button_refuses_the_browsers_internet_requests(web_button):
    async def allowed(url):
        return None

    check = with_web_button(allowed, "u1")
    assert asyncio.run(check("https://news.example.org/")) is None
    web_button.set_blocked("u1", True)
    refused = asyncio.run(check("https://news.example.org/a"))
    assert refused == WEB_BUTTON_REFUSAL.format(host="news.example.org")
    assert asyncio.run(check("http://192.168.1.20/")) is None          # the home network stays as the rules say
    assert asyncio.run(with_web_button(allowed, "u2")("https://news.example.org/")) is None   # only his button


def test_the_browser_tool_launches_with_the_web_button(web_button, monkeypatch):
    from engine.tools.web.browser import BrowserTool

    services = SimpleNamespace(settings=SimpleNamespace(server=SimpleNamespace(rebinding_guard=False)))
    context = SimpleNamespace(services=services, user_id="u1")
    options = BrowserTool._launch_options(context, _settings(".").browser_agent, "agent", False,
                                          _resolving(pane_actions.UrlPolicy()))
    web_button.set_blocked("u1", True)
    assert "WEB button" in asyncio.run(options.request_filter("https://news.example.org/"))


def test_the_browser_tool_only_looks_while_the_user_holds_the_page():
    from engine.tools.web.browser import HELD_BY_USER, BrowserTool

    async def run():
        manager = BrowserSessionManager(launcher=launcher([]))
        session = await _open(manager)
        await session.page.goto("https://news.example.org/")
        session.held = True
        settings = SimpleNamespace(browser_agent=_settings(".").browser_agent,
                                   server=SimpleNamespace(rebinding_guard=False),
                                   agent=SimpleNamespace(max_tool_output_chars=12000))
        context = SimpleNamespace(restricted=False, computer_access=True, conversation_id=CHAT, user_id=None,
                                  services=SimpleNamespace(settings=settings, browsers=manager), arguments={})
        tool = BrowserTool()
        refused = await tool.run({"action": "click", "ref": "e1"}, context)
        assert not refused.ok and refused.output.endswith(HELD_BY_USER)
        assert not (await tool.run({"action": "close"}, context)).ok
        looked = await tool.run({"action": "snapshot"}, context)
        assert looked.ok and "News" in looked.output
    asyncio.run(run())


# --------------------------------------------------------------------------- #
# The user's own actions (pane_actions)
# --------------------------------------------------------------------------- #

def test_the_address_bar_opens_the_chats_browser_under_the_rules(pane, web_button):
    services = pane.services

    async def run():
        view = await pane_actions.open_url(services, "u1", CHAT, "news.example.org/")
        assert view["open"] and len(pane.pages) == 1 and pane.pages[0].current == "https://news.example.org/"
        assert pane_feed.feed_of(CHAT).steps[-1].by == "user"
        assert "the user opened https://news.example.org/" in services.browsers.peek(CHAT).log[-1]
        for address, reason in (("spam.example.org", "blocked: spam.example.org"), ("http://localhost:8000/", "local"),
                                ("ftp://news.example.org/", "http(s)")):
            with pytest.raises(pane_actions.PaneRefused) as refused:
                await pane_actions.open_url(services, "u1", CHAT, address)
            assert reason in str(refused.value) and refused.value.message.key == "Address refused: {problem}"
        web_button.set_blocked("u1", True)
        with pytest.raises(pane_actions.PaneRefused) as refused:
            await pane_actions.open_url(services, "u1", CHAT, "https://news.example.org/a")
        assert "WEB button" in str(refused.value)
        assert len(pane.pages) == 1                             # the same browser all along, never restarted
    asyncio.run(run())


def test_a_redirect_to_a_refused_site_is_not_kept(tmp_path, monkeypatch):
    pages = []
    services = SimpleNamespace(browsers=BrowserSessionManager(launcher=launcher(
        pages, {"https://news.example.org/go": "https://spam.example.org/"})), settings=_settings(tmp_path))
    monkeypatch.setattr("engine.agents.specialists.research_plan.saved_sites", lambda settings, user_id: None)

    async def run():
        session = await services.browsers.open(CHAT, LaunchOptions(request_filter=None))
        with pytest.raises(pane_actions.PaneRefused) as refused:
            await pane_actions.open_url(services, None, CHAT, "https://news.example.org/go")
        assert "spam.example.org" in str(refused.value) and session.page.current == "about:blank"
    monkeypatch.setattr(pane_actions, "rules_problem", _sites_only)
    asyncio.run(run())


async def _sites_only(settings, user_id, url, policy=None):
    from engine.agents.specialists import research_plan
    verdict = research_plan.effective_rules(settings, user_id).verdict(url)
    return verdict


def test_take_over_input_and_hand_back(pane):
    services = pane.services

    async def run():
        await pane_actions.open_url(services, None, CHAT, "https://news.example.org/")
        with pytest.raises(pane_actions.PaneRefused):
            await pane_actions.user_input(services, None, CHAT, "click", {"x": 0.5, "y": 0.5})
        held = await pane_actions.hold(services, None, CHAT, True)
        assert held["held"] and services.browsers.peek(CHAT).held
        await pane_actions.user_input(services, None, CHAT, "click", {"x": 0.5, "y": 0.5})
        await pane_actions.user_input(services, None, CHAT, "text", {"text": "secret words"})
        assert pane.pages[0].inputs == [("click", {"x": 0.5, "y": 0.5}), ("text", {"text": "secret words"})]
        log = services.browsers.peek(CHAT).log
        assert "typed 12 characters" in log[-1] and "secret" not in " ".join(log)   # only the length is kept
        with pytest.raises(pane_actions.PaneRefused) as refused:
            await pane_actions.user_input(services, None, CHAT, "boom", {})
        assert refused.value.status == 400
        released = await pane_actions.hold(services, None, CHAT, False)
        assert not released["held"] and services.browsers.peek(CHAT).snapshot.title == "News"
        closed = await pane_actions.close(services, None, CHAT)
        assert not closed["open"] and pane.pages[0].closed
    asyncio.run(run())


def test_a_temporary_chats_browser_starts_inside_its_folder(pane, monkeypatch, tmp_path):
    from engine.core import temporary_scope
    from engine.storage.temporary_chat import layout

    seen = []

    async def launch(options):
        seen.append(temporary_scope.current())
        return PanePage(options)
    pane.services.browsers = BrowserSessionManager(launcher=launch)
    monkeypatch.setattr(pane_actions, "_temporary_layout", lambda conversation_id: layout.of(tmp_path, conversation_id))
    monkeypatch.setattr("engine.storage.temporary_chat.layout_of", lambda conversation_id: layout.of(tmp_path, conversation_id))
    view = asyncio.run(pane_actions.open_url(pane.services, None, CHAT, "https://news.example.org/"))
    assert view["temporary"] and seen[0] is not None and str(seen[0].root).startswith(str(tmp_path))
    assert temporary_scope.current() is None                  # nothing of the scope outside the launch


def test_nothing_runs_when_the_agents_browser_is_off_or_missing(pane):
    pane.services.settings.browser_agent.enabled = "off"
    with pytest.raises(pane_actions.PaneRefused) as refused:
        asyncio.run(pane_actions.open_url(pane.services, None, CHAT, "https://news.example.org/"))
    assert "turned off" in str(refused.value)
    pane.services.settings.browser_agent.enabled = "auto"
    pane_actions._detected = (float("inf"), detection.Availability(False, reason="no browser here"))
    with pytest.raises(pane_actions.PaneRefused) as refused:
        asyncio.run(pane_actions.open_url(pane.services, None, CHAT, "https://news.example.org/"))
    assert "no browser here" in str(refused.value) and not pane.pages


# --------------------------------------------------------------------------- #
# A real browser, when one launches here
# --------------------------------------------------------------------------- #

def _real_browser_launches() -> bool:
    found = detection.detect_backend()
    if not found.ok:
        return False
    from engine.integrations.browser.backend import launch_playwright

    async def probe():
        page = await launch_playwright(LaunchOptions())
        await page.close()
    try:
        asyncio.run(asyncio.wait_for(probe(), 60))
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _real_browser_launches(), reason="no browser launches on this computer")
def test_real_browser_gives_pictures_and_takes_the_users_input(tmp_path):
    from engine.integrations.browser.backend import launch_playwright

    (tmp_path / "index.html").write_text("<title>Pane</title><body><h1>Hello</h1><input id=q autofocus></body>")
    url = (tmp_path / "index.html").as_uri()

    async def run():
        page = await launch_playwright(LaunchOptions())
        try:
            await page.goto(url)
            image = await page.frame(60, 640)
            assert image[:3] == b"\xff\xd8\xff"
            stop = await page.live(lambda picture: None)
            await page.user_input("click", {"x": 0.05, "y": 0.2})
            await page.user_input("text", {"text": "abc"})
            if stop is not None:
                await stop()
            assert (await page.snapshot()).title == "Pane"
        finally:
            await page.close()
    asyncio.run(run())
