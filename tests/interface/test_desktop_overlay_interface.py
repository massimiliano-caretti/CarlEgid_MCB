"""
DESK-05's overlay in the CarlEgid window (components/desktop_overlay.js, desktop_ink.js), in headless Chromium
(Playwright; skipped where no browser starts) over a page of the interface's own origin, with a fake engine client and
a "shared screen" made of a canvas stream:

  - BLOCKING: the frame a model gets (drawn from the video track, as CameraMode.captureBlob does) is byte for byte the
    same with the ink on and off, while the page itself does show the ink (the negative control)
  - BLOCKING: a click on the ink reaches the shared screen's preview under it (pointer-events: none)
  - the floating bar is a child of <body>, never of the composer; the mode, listening / capturing, the target and the
    next action shown; one item cleared by its own button, all by Clear all, the speed sent apart from any model, the
    Stop sent with the ink removed before the answer; the owner's shortcut clears; a frame fence hides the ink
    before the engine is told; switched off: the bar hidden, the ink gone, the engine told
  - loaded only by desktop_chip.js on demand; the composer never touched; strings in the catalogs
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_app_shell import _browser, _Quiet  # noqa: E402
from tests.interface.test_review_interface import JS  # noqa: E402

playwright = pytest.importorskip("playwright.sync_api")
INTERFACE = JS.parent
CHANGED_JS = ["components/desktop_overlay.js", "components/desktop_ink.js", "components/desktop_chip.js"]

SETUP = """async () => {
  document.head.innerHTML = '<link rel="stylesheet" href="/css/camera.css">';
  document.body.innerHTML = '<main><section class="screen-panel"><div class="camera-video-wrap"></div></section>'
    + '<form class="composer" id="composer"><textarea></textarea></form></main>';
  const source = document.createElement("canvas");
  source.width = 640; source.height = 360;
  const paint = source.getContext("2d");
  for (let i = 0; i < 8; i += 1) { paint.fillStyle = `hsl(${i * 45} 70% 50%)`; paint.fillRect(i * 80, 0, 80, 360); }
  paint.fillStyle = "#fff"; paint.fillRect(260, 150, 120, 60);
  const video = document.createElement("video");
  video.muted = true; video.autoplay = true; video.playsInline = true;
  video.style.width = "640px"; video.style.height = "360px"; video.style.display = "block";
  video.srcObject = source.captureStream(30);
  document.querySelector(".camera-video-wrap").append(video);
  await video.play();
  for (let i = 0; i < 100 && !video.videoWidth; i += 1) await new Promise((r) => setTimeout(r, 20));
  window.__clicks = 0;
  video.addEventListener("click", () => { window.__clicks += 1; });
  window.__frame = () => {                       // what a model gets: the video track drawn, as captureBlob does
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    const context = canvas.getContext("2d");
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return Array.from(context.getImageData(0, 0, canvas.width, canvas.height).data).join(",");
  };
  window.__calls = [];
  window.__pending = [];
  const PATH = "/api/system/desktop-agent/overlay";
  window.__state = { version: 1, fence: 0, screen: [640, 360], x11: false, keys: { clear: "ctrl+alt+k", bar: "ctrl+alt+b" },
    status: { mode: "guide", listening: true, capturing: false, speed: "balanced", bar: true,
              target: { key: "Target: {what}", params: { what: "Send" } }, next: { key: "Next: {what}", params: { what: "Click" } } },
    items: [{ id: "pointer", kind: "pointer", x: 320, y: 180, label: { key: "Click “{name}”", params: { name: "Send" } } },
            { id: "i2", kind: "box", x: 250, y: 140, w: 140, h: 80 }, { id: "i3", kind: "highlight", x: 10, y: 10, w: 100, h: 40 }] };
  window.__push = (next) => { window.__state = next; const waiting = window.__pending.splice(0); waiting.forEach((r) => r(next)); };
  window.__client = { request: (path, options = {}) => {
    window.__calls.push({ path, method: options.method || "GET", body: options.body || null });
    if (path.startsWith(PATH + "?since=")) {
      const since = Number(new URL(path, location.href).searchParams.get("since"));
      if (since < window.__state.version) return Promise.resolve(window.__state);
      return new Promise((resolve) => window.__pending.push(resolve));
    }
    if (path === PATH + "/stop") return Promise.resolve({ ...window.__state, items: [], version: window.__state.version + 1 });
    if (path.startsWith(PATH + "/ink")) {
      const id = path.slice((PATH + "/ink/").length);
      const items = id ? window.__state.items.filter((item) => item.id !== decodeURIComponent(id)) : [];
      return Promise.resolve({ ...window.__state, items, version: window.__state.version + 1 });
    }
    return Promise.resolve({ ...window.__state, version: window.__state.version + 1 });
  } };
  const { startDesktopOverlay } = await import("/js/components/desktop_overlay.js");
  window.__overlay = startDesktopOverlay(window.__client, window.__state);
}"""


@pytest.fixture(scope="module")
def page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            tab = browser.new_page(viewport={"width": 1100, "height": 700})
            tab.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            tab.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            tab.evaluate(SETUP)
            yield tab
            browser.close()
    finally:
        server.shutdown()


def _settle(page, ms: int = 120) -> None:
    page.wait_for_timeout(ms)


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_the_frame_for_the_model_never_holds_the_ink_and_a_click_goes_through(page):
    off = page.evaluate("() => window.__frame()")
    wrap = page.locator(".camera-video-wrap")
    page_off = wrap.screenshot()
    page.evaluate("() => window.__overlay.update({ on: true })")
    _settle(page, 300)
    layer = page.evaluate("""() => { const svg = document.querySelector('.camera-video-wrap svg.desktop-ink');
      return svg && { shapes: svg.childElementCount, events: getComputedStyle(svg).pointerEvents,
                      visibility: getComputedStyle(svg).visibility }; }""")
    assert layer and layer["shapes"] >= 4 and layer["events"] == "none" and layer["visibility"] == "visible"
    assert wrap.screenshot() != page_off                       # the owner sees the ink on the page
    assert page.evaluate("() => window.__frame()") == off      # the model's frame: identical, byte for byte
    box = page.evaluate("() => { const r = document.querySelector('.camera-video-wrap video').getBoundingClientRect();"
                        " return [r.left, r.top, r.width, r.height]; }")
    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2                # the virtual pointer's own place
    assert page.evaluate(f"() => document.elementFromPoint({x}, {y}).tagName") == "VIDEO"
    page.mouse.click(x, y)
    assert page.evaluate("() => window.__clicks") == 1


def test_the_bar_floats_outside_the_composer_and_shows_the_state(page):
    page.evaluate("() => window.__overlay.update({ on: true })")
    _settle(page)
    bar = page.evaluate("""() => { const bar = document.querySelector('.desktop-overlay-bar');
      return { parent: bar.parentElement.tagName, inComposer: Boolean(bar.closest('.composer')), hidden: bar.hidden,
               text: bar.textContent, position: getComputedStyle(bar).position, items: bar.querySelectorAll('li').length,
               speed: bar.querySelector('select').value, options: bar.querySelectorAll('option').length }; }""")
    assert bar["parent"] == "BODY" and bar["inComposer"] is False and bar["hidden"] is False
    assert bar["position"] == "fixed"
    for words in ("Guide", "Listening", "Target: Send", "Next: Click", "Clear all", "Stop"):
        assert words in bar["text"], words
    assert bar["items"] == 3 and bar["speed"] == "balanced" and bar["options"] == 3
    composer = page.evaluate("() => [...document.querySelector('#composer').children].map((n) => n.tagName)")
    assert composer == ["TEXTAREA"]                                  # nothing added to the composer


def test_clear_one_all_speed_stop_shortcut_fence_and_off(page):
    page.evaluate("() => window.__overlay.update({ on: true })")
    _settle(page)
    calls = lambda: page.evaluate("() => window.__calls.filter((c) => !c.path.includes('?since=')).map((c) => [c.method, c.path, c.body])")  # noqa: E731
    page.evaluate("() => { window.__calls.length = 0; }")
    page.locator(".desktop-overlay-items li").nth(1).locator("button").click()
    _settle(page)
    assert ["DELETE", "/api/system/desktop-agent/overlay/ink/i2", None] in calls()
    assert page.locator(".desktop-overlay-items li").count() == 2
    page.locator(".desktop-overlay-speed").select_option("deliberate")
    _settle(page)
    assert ["PUT", "/api/system/desktop-agent/overlay/speed", {"speed": "deliberate"}] in calls()
    page.keyboard.press("Control+Alt+k")
    _settle(page)
    assert ["DELETE", "/api/system/desktop-agent/overlay/ink", None] in calls()
    # a frame fence: the ink hidden, then the engine told which fence was honoured
    page.evaluate("() => window.__push({ ...window.__state, version: window.__state.version + 5, fence: 7, items: [{ id: 'p', kind: 'pointer', x: 50, y: 50 }] })")
    _settle(page)
    assert page.evaluate("() => getComputedStyle(document.querySelector('svg.desktop-ink')).visibility") == "hidden"
    assert ["PUT", "/api/system/desktop-agent/overlay/view", {"visible": True, "fence": 7}] in calls()
    page.evaluate("() => window.__push({ ...window.__state, version: window.__state.version + 1, fence: 0 })")
    _settle(page)
    page.evaluate("() => { window.__calls.length = 0; }")
    page.locator(".desktop-overlay-bar button.danger").click()
    assert page.evaluate("() => document.querySelector('svg.desktop-ink')") is None     # gone before the answer
    _settle(page)
    assert ["POST", "/api/system/desktop-agent/overlay/stop", None] in calls()
    page.evaluate("() => window.__overlay.update({ on: false })")
    _settle(page)
    assert page.evaluate("() => document.querySelector('.desktop-overlay-bar').hidden") is True
    assert ["PUT", "/api/system/desktop-agent/overlay/view", {"visible": False, "fence": 0}] in calls()


def test_loaded_on_demand_never_in_the_composer_strings_translated():
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "desktop_overlay" not in main and "desktop_ink" not in main
    chip = (JS / "components" / "desktop_chip.js").read_text(encoding="utf-8")
    assert 'import("./desktop_overlay.js")' in chip and 'from "./desktop_overlay.js"' not in chip
    for name in ("composer.js", "composer_menus.js", "composer_plus.js"):
        path = JS / "components" / name
        if path.exists():
            assert "desktop-overlay" not in path.read_text(encoding="utf-8"), name
    assert "desktop-overlay" not in (INTERFACE / "css" / "composer.css").read_text(encoding="utf-8")
    css = (INTERFACE / "css" / "camera.css").read_text(encoding="utf-8")
    assert "pointer-events: none" in css[css.index(".desktop-ink"):]
    startup = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    assert page["Execution speed"] == "Velocità di esecuzione" and "Execution speed" not in startup
    assert page["Clear this ink"] == "Cancella questo segno"
    assert startup["Deliberate"] == "Ponderato" and startup["Next: {what}"] == "Prossima azione: {what}"
