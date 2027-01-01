"""
The frame follows CarlEgid's own theme, not the system's (docs/ARTIFACTS.md §7 "Theme"; live check 2026-12-13), in
headless Chromium with the real interface bridge and pages made by the engine's runtime bridge (skipped without a
browser): the address carries the theme before the page's first script, the page's [data-theme] tokens, its own
prefers-color-scheme rules and its color-scheme follow it, a change of the interface's theme reaches the open page
(with its nonce only), "auto" gives the system back, a page that names its own data-theme keeps it.
"""

from __future__ import annotations

import os
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from engine.assistant.artifacts.kinds.theme import page as kind_page
from engine.assistant.artifacts.runtime import bridge
from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

SHELL = '<!DOCTYPE html><html><head></head><body></body></html>'

THEMED_PAGE = """<!doctype html><html><head><title>T</title><style>
:root { color-scheme: light dark; } p { color: rgb(0, 0, 255); }
@media (prefers-color-scheme: dark) { p { color: rgb(255, 0, 0); } }
@media screen and (prefers-color-scheme: light) { p { background-color: rgb(0, 128, 0); } }
</style><script>window.told = 0; window.addEventListener("carlegid-theme", function () { window.told += 1; });
window.first = document.documentElement.getAttribute("data-theme");</script></head><body><p id="p">x</p></body></html>"""
OWN_PAGE = """<!doctype html><html data-theme="light"><head><style>@media (prefers-color-scheme: light) { p { color: rgb(0, 128, 0); } }
</style></head><body><p id="p">x</p></body></html>"""

THEME = r"""
async () => {
  const { ArtifactBridge, VIEWER_EVENT } = await import("/js/components/artifact_bridge.js");
  const theme = await import("/js/components/artifact_theme.js");
  const out = {};
  const root = document.documentElement;
  root.setAttribute("data-theme", "dark");                     // the user chose dark; the system is light
  out.src = [theme.themedSrc("/a/x/"), theme.themedSrc("/a/x/#top&carlegid-theme=light", "dark"), theme.themedSrc("/a/x/#k", "")];
  const open = async (file) => {
    const frame = document.createElement("iframe");
    frame.sandbox = "allow-scripts allow-same-origin";
    document.body.append(frame);
    const ready = new Promise((r) => frame.addEventListener("load", r, { once: true }));
    frame.src = theme.themedSrc(file);                          // as artifact_viewer.js artifactFrame
    await ready;
    window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: { client: { request: async () => ({}), artifactsUrl: "" },
      artifact: { id: "a1", title: "T" }, frame, currentFrame: () => frame } }));
    await new Promise((r) => setTimeout(r, 150));
    return frame;
  };
  const look = (frame) => {
    const doc = frame.contentDocument, p = doc.getElementById("p");
    return [doc.documentElement.getAttribute("data-theme"), getComputedStyle(p).color, getComputedStyle(p).backgroundColor,
      doc.documentElement.style.colorScheme, getComputedStyle(doc.body).backgroundColor];
  };
  const frame = await open("themed.html");
  out.first = frame.contentWindow.first;                        // set before the page's own first script
  out.hash = frame.contentWindow.location.hash;                 // nonce and theme taken out of the address
  out.dark = look(frame);
  root.setAttribute("data-theme", "light");                    // the user changes the theme with the page open
  await new Promise((r) => setTimeout(r, 120));
  out.light = look(frame);
  frame.contentWindow.postMessage({ carlegid: 1, nonce: "x".repeat(32), event: "theme", theme: "dark" }, "*");
  await new Promise((r) => setTimeout(r, 120));
  out.forged = look(frame)[0];                                  // another nonce: nothing changes
  root.removeAttribute("data-theme");                           // "auto": the system's (light) again, nothing forced
  await new Promise((r) => setTimeout(r, 120));
  out.auto = look(frame);
  out.told = frame.contentWindow.told;
  // a kind's page: its tokens follow data-theme
  root.setAttribute("data-theme", "dark");
  const kind = await open("kind.html");
  out.kind = look(kind)[4];
  const own = await open("own.html");
  out.own = [own.contentDocument.documentElement.getAttribute("data-theme"), getComputedStyle(own.contentDocument.getElementById("p")).color];
  return out;
}
"""


def test_the_frame_follows_the_interface_theme(tmp_path):
    (tmp_path / "themed.html").write_text(bridge.inject(THEMED_PAGE, "page"), encoding="utf-8")
    (tmp_path / "own.html").write_text(bridge.inject(OWN_PAGE, "page"), encoding="utf-8")
    (tmp_path / "kind.html").write_text(bridge.inject(kind_page("K", '<p id="p">x</p>'), "document"), encoding="utf-8")
    (tmp_path / "index.html").write_text(SHELL, encoding="utf-8")
    os.symlink(INTERFACE / "js", tmp_path / "js")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_context(color_scheme="light").new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html", wait_until="domcontentloaded")
            out = page.evaluate(THEME)
            browser.close()
    finally:
        server.shutdown()
    assert out["src"] == ["/a/x/#carlegid-theme=dark", "/a/x/#top&carlegid-theme=dark", "/a/x/#k"]
    assert out["first"] == "dark" and out["hash"] == ""
    red, blue, green, clear = "rgb(255, 0, 0)", "rgb(0, 0, 255)", "rgb(0, 128, 0)", "rgba(0, 0, 0, 0)"
    assert out["dark"] == ["dark", red, clear, "dark", clear], out["dark"]          # the system is light, CarlEgid dark
    assert out["light"] == ["light", blue, green, "light", clear], out["light"]
    assert out["forged"] == "light"
    assert out["auto"] == [None, blue, green, "", clear], out["auto"]                # the system's look, untouched
    assert out["told"] == 2                                                          # dark -> light -> auto
    assert out["kind"] == "rgb(13, 13, 13)"                                          # theme.py's dark --bg
    assert out["own"] == ["light", green]                                            # its own choice kept
