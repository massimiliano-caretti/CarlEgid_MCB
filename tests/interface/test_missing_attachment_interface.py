"""
An attachment whose file is gone (`missing: true`) is a still note with its name, whatever its kind: no picture, no
link and no request for it at each opening of the chat; the others are drawn as before. Real module, headless Chromium.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

SCRIPT = r"""
async () => {
  window.marked = { setOptions() {} }; window.DOMPurify = () => ({ addHook() {}, sanitize: (html) => html });
  const { renderAttachment } = await import("/js/components/turn_views.js");
  const asked = [];
  const client = { fileUrl: (file) => { asked.push(file.id); return `/files/${file.id}`; }, url: (path) => path, withToken: (url) => url };
  const draw = (file) => renderAttachment(file, client, () => {});
  const gone = ["image", "video", "audio", "file"].map((kind) => draw({ id: `gone-${kind}`, kind, name: `a.${kind}`, missing: true }));
  const kept = draw({ id: "kept", kind: "image", name: "b.png" });
  return { texts: gone.map((node) => node.textContent), sources: gone.map((node) => node.querySelectorAll("img, video, audio, a").length),
    kept: kept.querySelectorAll("img").length, askedGone: asked.filter((id) => id.startsWith("gone")).length };
}
"""


def test_a_file_that_is_gone_is_a_note_and_is_never_requested():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(SCRIPT)
            browser.close()
    finally:
        server.shutdown()
    assert all("This file is no longer available" in text for text in out["texts"]) and "a.image" in out["texts"][0]
    assert out["sources"] == [0, 0, 0, 0] and out["askedGone"] == 0 and out["kept"] == 1
