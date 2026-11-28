"""
The browser action 'preview' (engine/tools/web/browser_preview.py, T41): a screenshot and the console errors of a LOCAL
development server, through the loop's permission step and the browser session manager.

  - localhost / 127.0.0.1 / [::1] only, never CarlEgid's own ports, never another host (refused before any dialog
    or browser); a network user never gets it
  - its own headless session (the chat's main browser untouched), closed with the chat; the dialog offers "always
    allow" for that dev server only
  - the page may reach this computer's servers but CarlEgid's, and the rest only as the address policy allows
  - with Playwright installed: a real local page, its console.error and its uncaught exception are reported
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import threading

import pytest

from engine.integrations.browser.backend import LaunchOptions, detect_backend
from engine.integrations.browser.safety import UrlPolicy
from engine.integrations.browser.sessions import BrowserSessionManager, preview_key
from engine.security.guards.url_guard import protected_ports
from engine.security.permissions.permission_manager import ALLOW_ONCE
from engine.tools.web.browser_preview import local_problem, preview_filters
from tests.unit.integrations.browser.test_browser_agent import FakePage, Harness

DEV = "http://localhost:5173/"
SITE = {DEV: {"title": "My app", "text": "Hello from the dev server", "elements": []}}


class ConsolePage(FakePage):
    async def goto(self, url):
        await super().goto(url)
        self.note_console("error: Uncaught TypeError: x is undefined (http://localhost:5173/src/main.js:3)")
        self.note_console("warning: React key missing")


@pytest.fixture()
def harness(services):
    FakePage.instances.clear()

    def build(**options):
        built = Harness(services, **options)

        async def launch(launch_options: LaunchOptions):
            launched.append(launch_options)
            return ConsolePage(launch_options, SITE)

        launched: list = []
        services.browsers = BrowserSessionManager(launcher=launch)
        built.launched = launched
        return built
    return build


def test_only_a_local_dev_server_may_be_previewed():
    own = sorted(protected_ports())
    assert local_problem("http://localhost:5173/") is None and local_problem("https://127.0.0.1:8443/x") is None
    assert local_problem("http://[::1]:3000") is None
    for url in ("https://example.com/", "http://192.168.1.20:5173/", "http://localhost.evil.com/",
                "http://user:pw@localhost:5173/", "file:///etc/passwd", f"http://127.0.0.1:{own[0]}/",
                f"http://localhost:{own[-1]}/api"):
        assert local_problem(url), url


def test_preview_reports_the_console_and_a_screenshot_in_its_own_session(harness, services):
    h = harness()
    result = h.call(action="preview", url="localhost:5173/")
    assert result.ok, result.output
    request = h.requests[0].data
    assert request["tool"] == "browser" and request["scope"] == {"key": "preview:localhost:5173",
                                                                 "label": "localhost:5173"}
    assert "Preview of http://localhost:5173/: My app" in result.output
    assert "Console errors and warnings (2):" in result.output and "x is undefined" in result.output
    assert "Hello from the dev server" in result.output
    assert len(result.files) == 1 and result.files[0].name.startswith("preview_") and result.files[0].exists()
    assert services.browsers.peek(h.conversation_id) is None                         # the main browser untouched
    assert services.browsers.peek(preview_key(h.conversation_id)) is not None
    assert h.launched[0].headless is True
    asyncio.run(services.browsers.close_conversation(h.conversation_id))             # the chat closes: preview too
    assert services.browsers.active() == []


def test_another_host_is_refused_before_any_dialog_or_browser(harness):
    h = harness()
    for url in ("https://example.com/", "http://192.168.1.20:5173/"):
        result = h.call(action="preview", url=url)
        assert not result.ok and "only for a local development server" in result.output
    assert h.requests == [] and h.launched == []


def test_a_network_user_never_gets_a_preview(harness):
    h = harness(restricted=True, answer=lambda event: ALLOW_ONCE)
    result = h.call(action="preview", url=DEV)
    assert not result.ok and h.launched == []


def test_the_page_reaches_local_servers_but_never_carlegid():
    request_filter, address_filter = preview_filters(UrlPolicy())
    own = sorted(protected_ports())[0]

    async def scenario():
        return (await request_filter("http://localhost:8000/api/items"), await request_filter(f"http://127.0.0.1:{own}/api"),
                await request_filter("http://192.168.1.20/"), await address_filter("127.0.0.1", 5173),
                await address_filter("::1", own))

    api, carlegid, lan, served, served_carlegid = asyncio.run(scenario())
    assert api is None and served is None
    assert "CarlEgid itself" in carlegid and "CarlEgid itself" in served_carlegid and lan


PAGE = """<!doctype html><html><head><title>Dev page</title></head><body><h1>Counter</h1>
<script>console.error("failed to load /api/count: 500"); setTimeout(() => { undefinedFunction(); }, 0);</script>
</body></html>"""


@pytest.mark.skipif(not detect_backend().ok, reason="Playwright or a browser is not installed")
def test_a_real_page_s_console_errors_are_read(services, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    h = Harness(services)
    services.browsers = BrowserSessionManager()
    services.permissions.set_full_access(h.conversation_id, True)
    call = {"id": "c1", "name": "browser", "arguments": {"action": "preview",
                                                         "url": f"http://127.0.0.1:{server.server_address[1]}/"}}

    async def scenario():                                  # one loop: the browser is closed where it was started
        try:
            return (await h.loop._run_tool_safely(call))[0]
        finally:
            await services.browsers.shutdown()

    try:
        result = asyncio.run(asyncio.wait_for(scenario(), timeout=90))
    finally:
        server.shutdown()
    assert result.ok, result.output
    assert "Dev page" in result.output and "failed to load /api/count: 500" in result.output
    assert "undefinedFunction" in result.output and result.files[0].stat().st_size > 1000
