"""
Her window out of the browser (the owner, 2026-11-16, companion_popout.js), in headless Chrome on the real modules
served statically (skipped without a browser):
  - a click on the pop-out button moves the companion's own node (not a copy) into a Document Picture-in-Picture
    window: the page's stylesheets and theme go with it (kept in step), the avatar animates on that window's frames,
    the in-page drag is inert there; closing that window puts the node back exactly where it was, with its position;
  - sent to the bar while out, a click on her chip in the bar takes her out again (remembered, never without a click);
  - without the Picture-in-Picture API a popup window hosts the same node; when the popup is blocked she stays in the
    page and a short notice says so.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

import pytest

playwright = pytest.importorskip("playwright.sync_api")

SETUP = r"""
async ({ pip, blocked }) => {
  if (!pip) Object.defineProperty(window, "documentPictureInPicture", { value: undefined });
  if (blocked) window.open = () => null;
  for (const href of ["/css/tokens.css", "/css/layout.css", "/css/companion.css"]) {
    document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href }));
  }
  document.documentElement.setAttribute("data-theme", "dark");
  document.body.innerHTML = '<main id="chat"></main><div id="toast-layer"></div>';
  localStorage.clear();
  const { appState } = await import("/js/state/app_state.js");
  const { CompanionController } = await import("/js/components/companion_panel.js");
  const client = {
    personas: async () => [{ id: "assistant", person: "MainProfile", person_full: "MainProfile Test", builtin: true,
                             label: "Assistant", avatar: { character: "orb" } }],
    request: async () => { throw new Error("no engine"); },
  };
  const controller = new CompanionController({ client, voiceOutput: { events: new EventTarget() },
                                               voiceInput: { events: new EventTarget() } });
  appState.set({ config: { features: ["voice"] } });
  await new Promise((resolve) => setTimeout(resolve, 100));
  appState.setPreference("companion", true);
  controller.placeAt(40, 50);
  window.companion = { controller, appState };
  return Boolean(controller.panel && !controller.panel.hidden && controller.popButton);
}
"""

STATE = r"""
async () => {
  const { controller } = window.companion;
  const panel = controller.panel;
  const doc = panel.ownerDocument;
  const view = doc.defaultView;
  const before = controller.avatar.frame;
  await new Promise((resolve) => view.setTimeout(resolve, 150));
  let remembered = null;
  try { remembered = localStorage.getItem("carlegid.companion.popout"); } catch (_) {}
  return {
    out: doc !== document, inPage: document.contains(panel), popped: panel.classList.contains("popped-out"),
    framesHere: controller.avatar.frameView === view, animating: controller.avatar.frame !== before,
    sheets: doc.querySelectorAll('link[rel="stylesheet"]').length, theme: doc.documentElement.getAttribute("data-theme"),
    position: view.getComputedStyle(panel).position, title: controller.popButton.title,
    pressed: controller.popButton.getAttribute("aria-pressed"), left: panel.style.left, top: panel.style.top,
    beforeDock: panel.nextElementSibling === controller.dock, remembered, hidden: panel.hidden,
    toast: document.getElementById("toast-layer").textContent,
  };
}
"""


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _page(browser, server, **options):
    page = browser.new_page(viewport={"width": 1200, "height": 800})
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
    assert page.evaluate(SETUP, {"pip": True, "blocked": False, **options}) is True
    return page


def _state(page):
    return page.evaluate(STATE)


def test_her_window_leaves_the_browser_and_comes_back_where_it_was():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _page(browser, server)
            if not page.evaluate("Boolean(window.documentPictureInPicture)"):
                browser.close()
                pytest.skip("this Chrome has no Document Picture-in-Picture")
            page.click(".companion-popout")                            # a real gesture
            page.wait_for_function("window.companion.controller.popout.open")
            out = _state(page)
            # the page's theme changes while she is out: her window follows
            page.evaluate("document.documentElement.setAttribute('data-theme', 'light')")
            followed = page.evaluate("new Promise((r) => setTimeout(() => r(documentPictureInPicture.window"
                                     ".document.documentElement.getAttribute('data-theme')), 50))")
            # the in-page drag is inert out there: a drag on her header leaves the position alone
            dragged = page.evaluate("""() => { const header = window.companion.controller.panel.querySelector('.companion-header');
                const view = header.ownerDocument.defaultView;
                let captured = false;
                header.setPointerCapture = () => { captured = true; };
                header.dispatchEvent(new view.PointerEvent('pointerdown', { bubbles: true, clientX: 5, clientY: 5 }));
                delete header.setPointerCapture;
                return captured; }""")
            page.evaluate("documentPictureInPicture.window.close()")     # the user closes her window
            page.wait_for_function("!window.companion.controller.popout.open")
            back = _state(page)
            # sent to the bar while out, then a click on her chip in the bar: out again
            page.click(".companion-popout")
            page.wait_for_function("window.companion.controller.popout.open")
            page.evaluate("window.companion.controller.setSize('min')")
            docked = _state(page)
            page.click(".companion-dock")
            page.wait_for_function("window.companion.controller.popout.open")
            again = _state(page)
            page.evaluate("window.companion.controller.togglePopout()")   # back in the page by her button
            chosen = _state(page)
            browser.close()
    finally:
        server.shutdown()
    assert out["out"] and not out["inPage"] and out["popped"]           # the node itself moved
    assert out["framesHere"] and out["animating"]                       # her own window's frames
    assert out["sheets"] >= 3 and out["theme"] == "dark" and out["position"] == "static"
    assert out["pressed"] == "true" and "back in the page" in out["title"] and out["remembered"] == "1"
    assert followed == "light" and dragged is False                    # the system moves her window, not the page
    assert not back["out"] and back["inPage"] and not back["popped"] and back["framesHere"]
    assert back["beforeDock"] and (back["left"], back["top"]) == ("40px", "50px")
    assert back["pressed"] == "false" and back["remembered"] == "0"     # closed by the user: forgotten
    assert not docked["out"] and docked["hidden"] and docked["remembered"] == "1"   # to the bar: remembered
    assert again["out"] and not again["hidden"] and again["animating"]
    assert not chosen["out"] and chosen["inPage"] and chosen["remembered"] == "0"


def test_a_popup_hosts_her_without_picture_in_picture_and_a_blocked_one_keeps_her_in_the_page():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _page(browser, server, pip=False)
            with page.expect_popup() as opened:
                page.click(".companion-popout")
            popup = opened.value
            page.wait_for_function("window.companion.controller.popout.open")
            out = _state(page)
            popup.close()
            page.wait_for_function("!window.companion.controller.popout.open")
            back = _state(page)
            blocked_page = _page(browser, server, pip=False, blocked=True)
            blocked_page.click(".companion-popout")
            blocked_page.wait_for_function("document.getElementById('toast-layer').textContent.length > 0")
            blocked = _state(blocked_page)
            browser.close()
    finally:
        server.shutdown()
    assert out["out"] and not out["inPage"] and out["framesHere"] and out["animating"]
    assert out["sheets"] >= 3 and out["position"] == "static"
    assert back["inPage"] and back["beforeDock"] and (back["left"], back["top"]) == ("40px", "50px")
    assert not blocked["out"] and blocked["inPage"] and "stays in the page" in blocked["toast"]


def test_the_pop_out_button_sits_by_the_others_and_nothing_else_moved():
    panel = (INTERFACE / "js" / "components" / "companion_panel.js").read_text(encoding="utf-8")
    assert 'el("span.companion-name"), minimize, this.sizeButton, this.popButton,' in panel
    assert "[header, canvas, buttons, status]" in panel
    assert "if (this.poppedOut || event.target.closest(\"button\")) return;" in panel


GEOMETRY = r"""
() => {
  const { controller } = window.companion;
  const panel = controller.panel;
  const view = panel.ownerDocument.defaultView;
  return {
    kind: controller.popout.kind, maximized: controller.popout.maximized, out: panel.ownerDocument !== document,
    pip: Boolean(window.documentPictureInPicture?.window), here: view === window.documentPictureInPicture?.window,
    x: view.screenX, y: view.screenY, width: view.outerWidth, height: view.outerHeight,
    inner: [view.innerWidth, view.innerHeight],
    area: [view.screen.availLeft, view.screen.availTop, view.screen.availWidth, view.screen.availHeight],
    pressed: controller.sizeButton.getAttribute("aria-pressed"), title: controller.sizeButton.title,
    framesHere: controller.avatar.frameView === view, size: window.companion.appState.get("preferences").companionSize,
  };
}
"""


def _her_window(page):
    """The Playwright page of the separate window that shows her now."""
    for candidate in page.context.pages:
        if candidate != page and not candidate.is_closed() \
                and candidate.evaluate("Boolean(document.querySelector('.companion-panel'))"):
            return candidate
    raise AssertionError("her window is not open")


def test_her_window_out_of_the_browser_maximises_on_its_screen_and_comes_back_to_its_size():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _page(browser, server)
            if not page.evaluate("Boolean(window.documentPictureInPicture)"):
                browser.close()
                pytest.skip("this Chrome has no Document Picture-in-Picture")
            page.click(".companion-popout")
            page.wait_for_function("window.companion.controller.popout.open")
            small = page.evaluate(GEOMETRY)
            # which window opens the large one and what it asks for (headless Playwright sizes new pages itself)
            page.evaluate("""() => { const pip = documentPictureInPicture.window; const open = pip.open.bind(pip);
                pip.open = (...args) => { window.companion.opened = { by: 'pip', features: args[2] }; return open(...args); }; }""")
            _her_window(page).click(".companion-size")                      # a gesture in her own window
            page.wait_for_function("window.companion.controller.popout.maximized")
            page.wait_for_timeout(150)
            big = page.evaluate(GEOMETRY)
            opened = page.evaluate("window.companion.opened")
            animating = _state(page)["animating"]
            _her_window(page).click(".companion-size")                      # restore, from the large window
            page.wait_for_function("window.companion.controller.popout.kind === 'pip'")
            back = page.evaluate(GEOMETRY)
            _her_window(page).dblclick(".companion-name")                   # a double click on her title bar
            page.wait_for_function("window.companion.controller.popout.maximized")
            _her_window(page).dblclick(".companion-name")
            page.wait_for_function("window.companion.controller.popout.kind === 'pip'")
            twice = page.evaluate(GEOMETRY)
            browser.close()
    finally:
        server.shutdown()
    assert small["kind"] == "pip" and small["here"] and not small["maximized"] and small["pressed"] == "false"
    assert small["title"] == "Maximise the avatar's window on its screen" and small["size"] == "normal"
    # a normal window filling the work area of the screen she was on; the PiP window gone, she did not fall back in
    assert big["kind"] == "popup" and big["out"] and not big["pip"] and big["maximized"]
    left, top, width, height = small["area"]
    assert opened == {"by": "pip", "features": f"popup,width={width},height={height},left={left},top={top}"}
    assert big["framesHere"] and animating and big["pressed"] == "true" and "size and place" in big["title"]
    # back into a Picture-in-Picture window of the size it had
    assert back["kind"] == "pip" and back["here"] and not back["maximized"] and back["inner"] == small["inner"]
    assert back["framesHere"] and back["pressed"] == "false" and back["size"] == "normal"
    assert twice["kind"] == "pip" and twice["here"] and twice["inner"] == small["inner"]


def test_a_popup_host_maximises_in_place_and_goes_back_to_its_bounds():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _page(browser, server, pip=False)
            with page.expect_popup() as opened:
                page.click(".companion-popout")
            popup = opened.value
            page.wait_for_function("window.companion.controller.popout.open")
            small = page.evaluate(GEOMETRY)
            popup.click(".companion-size")
            page.wait_for_function("window.companion.controller.popout.maximized")
            page.wait_for_timeout(150)
            big = page.evaluate(GEOMETRY)
            popup.click(".companion-size")
            page.wait_for_function("!window.companion.controller.popout.maximized")
            page.wait_for_timeout(150)
            back = page.evaluate(GEOMETRY)
            hosts = len(page.context.pages)
            browser.close()
    finally:
        server.shutdown()
    assert small["kind"] == big["kind"] == back["kind"] == "popup" and hosts == 2   # the same window throughout
    assert [big["x"], big["y"], big["width"], big["height"]] == big["area"] and big["pressed"] == "true"
    assert (back["x"], back["y"], back["width"], back["height"]) == (small["x"], small["y"], small["width"], small["height"])
    assert back["pressed"] == "false"


def test_in_the_page_the_size_button_still_makes_her_window_large():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _page(browser, server)
            page.click(".companion-size")
            state = page.evaluate(GEOMETRY)
            browser.close()
    finally:
        server.shutdown()
    assert not state["out"] and state["size"] == "max" and state["pressed"] == "true"
    assert state["title"] == "Back to the small window"
