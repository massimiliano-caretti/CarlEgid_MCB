"""
MCPP-C4 in headless Chromium on the real index.html markup and stylesheets (skipped without a browser), with the real
interface/js/components/mcp_approval.js and a fake engine client:
  - ?mcp_approve=<id> opens the approval dialog: the client's own name shown as text (never markup), a warning when
    the browser would go to another computer, only the scopes the client may get, the offered durations; Approve sends
    the owner's choice and the browser follows the engine's answer; the request id leaves the address bar;
  - closing the dialog denies; an expired request says so; a signed-out visitor keeps the link;
  - Settings lists the signed-in clients and Revoke asks first, then DELETEs; nothing is shown while OAuth is off and
    no grant is left.
"""

from __future__ import annotations

import json
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_app_shell import INTERFACE, _body_and_links, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

VIEW = {"request_id": "req1", "client_id": "gcl_1", "client_name": "<b>Evil</b> Editor",
        "redirect_uri": "https://elsewhere.example/cb", "redirect_host": "elsewhere.example", "local": False,
        "scopes_requested": ["mcp:read", "mcp:full"], "scopes_allowed": ["mcp:read", "mcp:full"],
        "resource": "http://127.0.0.1:8789/mcp", "expires_in": 500, "grant_days": [1, 7, 30, 90, 365],
        "default_days": 30}

SETUP = r"""
async ([body, links, view, mode]) => {
  for (const href of links) {
    const link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/" + href });
    document.head.append(link);
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; });
  }
  document.body.innerHTML = body;
  const log = (entry) => {
    const calls = JSON.parse(sessionStorage.getItem("calls") || "[]");
    calls.push(entry);
    sessionStorage.setItem("calls", JSON.stringify(calls));
  };
  const client = { request: async (path, options = {}) => {
    log([path, options.method || "GET", options.body ?? null]);
    if (mode === "expired") throw Object.assign(new Error("gone"), { status: 404 });
    if (mode === "signed-out") throw Object.assign(new Error("owner only"), { status: 403 });
    if (path.endsWith("/grants") && (options.method || "GET") === "GET") return mode === "off"
      ? { enabled: false, grants: [] }
      : { enabled: true, grants: [{ id: "gr_1", client_name: "Editor", scope: "mcp:read", created: 1, expires: 2e9, last_used: null }] };
    if (path.includes("/grants/")) return { enabled: true, grants: [] };
    if ((options.method || "GET") === "GET") return view;
    return { redirect: "/js/state/app_state.js?code=granted&state=s" };
  } };
  window.__client = client;
  window.__m = await import("/js/components/mcp_approval.js");
  return true;
}
"""


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            yield browser, f"http://127.0.0.1:{server.server_address[1]}"
            browser.close()
    finally:
        server.shutdown()


def _page(site, mode="", query="?mcp_approve=req1"):
    browser, base = site
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(f"{base}/js/state/app_state.js{query}", wait_until="domcontentloaded")
    page.evaluate("() => sessionStorage.clear()")
    page.evaluate(SETUP, [*_body_and_links(), VIEW, mode])
    return page


def _calls(page):
    return json.loads(page.evaluate("() => sessionStorage.getItem('calls') || '[]'"))


def test_the_owner_approves_with_a_narrower_choice(site):
    page = _page(site)
    page.evaluate("() => window.__m.showMcpApproval(window.__client)")
    dialog = page.locator(".dialog")
    dialog.wait_for()
    assert "<b>Evil</b> Editor" in dialog.inner_text() and dialog.locator("b").count() == 0     # text, not markup
    assert "elsewhere.example" in dialog.inner_text() and dialog.locator(".error-box").count() == 1
    assert "mcp_approve" not in page.evaluate("() => location.search")
    assert dialog.locator("input[type=radio]").count() == 2
    assert dialog.locator("select").input_value() == "30"
    dialog.locator("input[value='mcp:full']").check()
    dialog.locator("select").select_option("7")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Approve").click()
    assert "code=granted" in page.url
    assert _calls(page)[-1] == ["/api/mcp-serve/oauth/requests/req1", "POST",
                                {"approve": True, "scope": "mcp:full", "days": 7}]
    page.close()


def test_closing_the_dialog_denies(site):
    page = _page(site)
    page.evaluate("() => window.__m.showMcpApproval(window.__client)")
    page.locator(".dialog").wait_for()
    with page.expect_navigation():
        page.keyboard.press("Escape")
    assert _calls(page)[-1][1:] == ["POST", {"approve": False, "scope": "mcp:read", "days": 30}]
    page.close()


def test_an_expired_request_and_a_signed_out_visitor(site):
    page = _page(site, "expired")
    page.evaluate("() => window.__m.showMcpApproval(window.__client)")
    page.wait_for_function("() => document.body.innerText.includes('expired or was already answered')")
    assert page.locator(".dialog").count() == 0 and "mcp_approve" not in page.evaluate("() => location.search")
    page.close()
    page = _page(site, "signed-out")
    page.evaluate("() => window.__m.showMcpApproval(window.__client)")
    page.wait_for_function("() => document.body.innerText.includes('Sign in as the owner')")
    assert "mcp_approve=req1" in page.evaluate("() => location.search")          # the link still works later
    page.close()


def test_settings_lists_and_revokes_and_hides_when_off(site):
    page = _page(site, query="")
    page.evaluate("async () => { const place = document.createElement('div'); place.id = 'grants'; "
                  "document.body.append(place); await window.__m.renderMcpGrants(place, window.__client); }")
    assert "Editor" in page.locator("#grants").inner_text()
    page.locator("#grants").get_by_role("button", name="Revoke").click()
    page.locator(".dialog").last.get_by_role("button", name="Revoke").click()             # asked first
    page.wait_for_function("() => document.querySelector('#grants').innerText.includes('No client is signed in')")
    assert ["/api/mcp-serve/oauth/grants/gr_1", "DELETE", None] in _calls(page)
    page.close()
    page = _page(site, "off", query="")
    page.evaluate("async () => { const place = document.createElement('div'); place.id = 'grants'; "
                  "document.body.append(place); await window.__m.renderMcpGrants(place, window.__client); }")
    assert page.locator("#grants").count() == 0
    page.close()
