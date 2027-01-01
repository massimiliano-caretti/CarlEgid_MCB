"""
UNS-19 in headless Chromium on the real index.html markup and stylesheets (skipped without a browser), with the real
Sidebar and app_shell.js and a fake engine client:
  - Ctrl+P opens the palette (the key is taken from the browser's print), typing finds a chat, Enter opens it;
  - at phone width the palette fits the screen (no sideways scroll) and opens from More > Command palette;
  - a pinned chat dragged above another one and an unpinned chat dropped among the pinned are saved with
    PUT /api/conversations/order, and Alt+↓ on a pinned chat moves it one place.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_app_shell import INTERFACE, _body_and_links, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

SETUP = r"""
async ([body, links]) => {
  for (const href of links) {
    const link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/" + href });
    document.head.append(link);
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; });
  }
  document.body.innerHTML = body;
  const { appState } = await import("/js/state/app_state.js");
  const kb = await import("/js/state/keybindings.js");
  const { Sidebar } = await import("/js/components/sidebar.js");
  const calls = { requests: [], selected: [], ran: [] };
  const client = { request: async (path, options = {}) => { calls.requests.push([path, options.method || "GET", options.body ?? null]); return {}; },
    conversations: async () => appState.get("conversations"), url: (p) => p, authHeaders: () => ({}) };
  appState.set({ config: { access: { owner: true } }, showArchived: false, search: "" });
  const sidebar = new Sidebar(client, { onSelect: (id) => calls.selected.push(id), onNewChat() {}, onDeleted() {}, onShare() {},
    commands: () => [{ id: "memory", label: "Memory", description: "Memory panel", run: () => calls.ran.push("memory") }] });
  // main.js's shortcut loop, for the palette's action only
  document.addEventListener("keydown", (event) => {
    if (kb.eventMatches(event, kb.effectiveBindings({}).palette) && kb.lazyAction("palette")()) event.preventDefault();
  });
  const day = (n) => new Date(Date.now() - n * 3600e3).toISOString();
  appState.set({ conversations: [
    { id: "p1", title: "Budget 2027", pinned: true, updated_at: day(1) }, { id: "p2", title: "Trip to Rome", pinned: true, updated_at: day(2) },
    { id: "p3", title: "Garden plan", pinned: true, updated_at: day(3) }, { id: "u1", title: "Bread recipe", pinned: false, updated_at: day(4) },
    { id: "u2", title: "Tax notes", pinned: false, updated_at: day(5) }] });
  await new Promise((resolve) => setTimeout(resolve, 200));          // app_shell.js loads on demand
  window.__s = { appState, calls, sidebar };
  return true;
}
"""

ORDER = "() => window.__s.appState.get('conversations').map((c) => c.id + (c.pinned ? '*' : ''))"


DRAG = r"""
async ([source, target, y]) => {
  // The browser's drag events on the real sidebar: a press (the module is fetched then), dragstart on the chat,
  // dragover / drop on the target at `y` pixels from its top, dragend (a DataTransfer like the browser's own)
  const from = document.querySelector(source);
  const to = document.querySelector(target);
  const data = new DataTransfer();
  const at = (node, dy) => { const r = node.getBoundingClientRect(); return { clientX: r.left + 20, clientY: r.top + dy }; };
  from.querySelector(".conversation-title").dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, ...at(from, 5) }));
  await new Promise((resolve) => setTimeout(resolve, 120));
  from.dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true, dataTransfer: data, ...at(from, 5) }));
  const over = new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: data, ...at(to, y) });
  to.querySelector(".conversation-title").dispatchEvent(over);
  if (over.defaultPrevented) {                       // the browser drops only where dragover allowed it
    to.querySelector(".conversation-title").dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: data, ...at(to, y) }));
  }
  from.dispatchEvent(new DragEvent("dragend", { bubbles: true, dataTransfer: data }));
  return over.defaultPrevented;
}
"""


def _drag(page, source: str, target: str, y: int) -> bool:
    return page.evaluate(DRAG, [source, target, y])


@pytest.fixture(scope="module")
def browser_page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            page.evaluate(SETUP, list(_body_and_links()))
            yield page
            browser.close()
    finally:
        server.shutdown()


def test_ctrl_p_finds_a_chat_and_enter_opens_it(browser_page):
    page = browser_page
    page.keyboard.press("Control+P")
    page.wait_for_selector(".palette-dialog .palette-input")
    assert page.evaluate("() => document.activeElement.className") == "palette-input"
    page.keyboard.type("rome trip")
    first = page.locator(".palette-option").first
    assert "Trip to Rome" in first.inner_text()
    assert page.evaluate("() => document.querySelector('.palette-input').getAttribute('aria-activedescendant')") == "palette-option-0"
    page.keyboard.press("Enter")
    assert page.locator(".palette-dialog").count() == 0
    assert page.evaluate("() => window.__s.calls.selected") == ["p2"]
    page.keyboard.press("Control+P")
    page.wait_for_selector(".palette-dialog")
    page.keyboard.press("Control+P")                                   # the key again closes it
    page.wait_for_function("() => !document.querySelector('.palette-dialog')")


def test_at_phone_width_it_fits_and_opens_from_more(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 390, "height": 800})
    page.evaluate("() => document.getElementById('app').classList.remove('sidebar-collapsed')")
    page.evaluate("() => document.getElementById('open-palette').click()")
    page.wait_for_selector(".palette-dialog")
    box = page.locator(".palette-dialog").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    title = page.evaluate("() => document.getElementById('open-palette').title")
    assert title == "Command palette (Ctrl+P)"
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 1280, "height": 800})


def test_the_pinned_chats_are_dragged_and_moved_by_keyboard(browser_page):
    page = browser_page
    page.evaluate("() => document.getElementById('app').classList.remove('sidebar-collapsed')")
    item = lambda chat_id: f'.conversation-item[data-id="{chat_id}"]'            # noqa: E731
    assert _drag(page, item("p3"), item("p1"), 3)                                          # above the first one
    page.wait_for_function("() => window.__s.calls.requests.filter((r) => r[0] === '/api/conversations/order').length >= 1")
    assert page.evaluate(ORDER) == ["p3*", "p1*", "p2*", "u1", "u2"]
    assert not _drag(page, item("u2"), item("u1"), 5)                                      # no place among the dated ones
    assert _drag(page, item("u2"), item("p1"), 26)                                         # below p1: pinned there
    page.wait_for_function("() => window.__s.calls.requests.filter((r) => r[0] === '/api/conversations/order').length >= 2")
    assert page.evaluate(ORDER) == ["p3*", "p1*", "u2*", "p2*", "u1"]
    page.focus(f'{item("p3")} .conversation-title')
    page.keyboard.press("Alt+ArrowDown")
    page.wait_for_function("() => window.__s.calls.requests.filter((r) => r[0] === '/api/conversations/order').length >= 3")
    assert page.evaluate(ORDER) == ["p1*", "p3*", "u2*", "p2*", "u1"]
    assert page.evaluate("() => document.activeElement.closest('.conversation-item')?.dataset.id") == "p3"   # focus kept
    requests = page.evaluate("() => window.__s.calls.requests.filter((r) => r[0] === '/api/conversations/order')")
    assert [r[2]["ids"] for r in requests] == [["p3", "p1", "p2"], ["p3", "p1", "u2", "p2"], ["p1", "p3", "u2", "p2"]]
    assert all(r[1] == "PUT" for r in requests)
