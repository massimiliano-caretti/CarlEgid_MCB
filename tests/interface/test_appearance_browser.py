"""
UNS-20 in headless Chromium on the real index.html (skipped without a browser; no engine: the page starts alone):
  - a saved light theme on a dark system is in place before the first paint (before UNS-20 it came ~160 ms later);
  - a saved accent, high contrast and wallpaper link css/appearance.css before the first paint and show at once;
  - a change made while the page runs shows without a reload;
  - the editor fits a phone's width (no sideways scroll).
"""

from __future__ import annotations

import json
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_app_shell import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

WATCH = """
localStorage.setItem("carlegid.preferences", %s);
window.__seen = null;
new MutationObserver(() => { const theme = document.documentElement && document.documentElement.getAttribute("data-theme");
  if (window.__seen === null && theme) window.__seen = { theme, at: performance.now() }; })
  .observe(document, { childList: true, subtree: true, attributes: true });
"""
READ = """() => { const css = getComputedStyle(document.documentElement); const fp = performance.getEntriesByName("first-paint")[0];
  return { fp: fp ? fp.startTime : null, seen: window.__seen, bg: getComputedStyle(document.body).backgroundColor,
    accent: css.getPropertyValue("--accent").trim(), text: css.getPropertyValue("--text").trim(),
    sheet: !!document.getElementById("appearance-style")?.sheet, main: getComputedStyle(document.querySelector(".main")).backgroundImage,
    column: getComputedStyle(document.querySelector(".chat-column")).backgroundColor,
    navigations: performance.getEntriesByType("navigation").length }; }"""


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            yield browser, f"http://127.0.0.1:{server.server_address[1]}/index.html"
            browser.close()
    finally:
        server.shutdown()


def _open(site, preferences, width=1280):
    browser, url = site
    context = browser.new_context(color_scheme="dark", viewport={"width": width, "height": 800})
    page = context.new_page()
    page.add_init_script(WATCH % json.dumps(json.dumps(preferences)))
    page.goto(url, wait_until="load")
    page.wait_for_timeout(300)
    return context, page


def test_a_saved_light_theme_is_there_before_the_first_paint(site):
    context, page = _open(site, {"theme": "light"})
    try:
        state = page.evaluate(READ)
        assert state["seen"]["theme"] == "light" and state["fp"] is not None
        assert state["seen"]["at"] <= state["fp"]                     # set before the first paint, not after
        assert state["bg"] == "rgb(250, 249, 245)" and not state["sheet"]   # light: tokens.css alone
    finally:
        context.close()


def test_accent_contrast_and_wallpaper_show_from_the_first_paint_and_change_without_reload(site):
    context, page = _open(site, {"theme": "dark", "contrast": "more", "accent": "ocean", "wallpaper": "dunes"})
    try:
        state = page.evaluate(READ)
        assert state["sheet"] and state["accent"] == "#9ccaff" and state["text"] == "#ffffff"
        assert state["bg"] == "rgb(0, 0, 0)" and "radial-gradient" in state["main"]
        assert state["column"] in ("rgb(0, 0, 0)", "rgba(0, 0, 0, 1)")          # high contrast: a full backing
        page.evaluate("""async () => { const { appState } = await import("/js/state/app_state.js");
          appState.setPreference("contrast", "standard"); appState.setPreference("accent", "forest");
          appState.setPreference("theme", "light"); }""")
        page.wait_for_timeout(200)
        after = page.evaluate(READ)
        assert after["accent"] == "#2c733b" and after["bg"] == "rgb(250, 249, 245)" and after["navigations"] == 1
        assert after["column"].replace(" ", "") in ("rgba(250,249,245,0.93)", "color(srgb0.9803920.9764710.960784/0.93)"), after["column"]
    finally:
        context.close()


def test_the_editor_fits_a_phone(site):
    context, page = _open(site, {}, width=390)
    try:
        page.evaluate("""async () => { (await import("/js/components/appearance_editor.js")).openAppearanceDialog(); }""")
        page.wait_for_selector(".look-editor fieldset[data-key='wallpaper']")
        sizes = page.evaluate("""() => { const d = document.querySelector(".dialog");
          return { page: document.documentElement.scrollWidth, view: innerWidth, dialog: d.scrollWidth - d.clientWidth,
                   groups: [...document.querySelectorAll(".look-editor fieldset")].filter((f) => !f.hidden).length }; }""")
        # the Earth's moment (earthTime) is shown only with the Earth wallpaper: hidden here
        assert sizes["page"] <= sizes["view"] and sizes["dialog"] <= 1 and sizes["groups"] == 7
    finally:
        context.close()
