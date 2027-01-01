"""
Screen reader notices and toasts (UI audit 27/11), in headless Chromium on the real modules:
  - announce() speaks through the hidden polite region of index.html; firstSentence() gives the first sentence of an
    answer as plain text (no code, no markdown marks), cut to a length;
  - the end of a turn announces "CarlEgid answered: …" or "Answer stopped" (chat_events.js);
  - every toast has a close button; a notice pauses while the pointer is on it; an error stays until closed (each
    failure its own message) and only the last five errors are kept.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

import pytest

playwright = pytest.importorskip("playwright.sync_api")

SCRIPT = r"""
async () => {
  document.body.innerHTML = '<div id="toast-layer"></div><div id="sr-announcer" aria-live="polite"></div>';
  const { announce, firstSentence } = await import("/js/utils/announce.js");
  const { showToast } = await import("/js/components/toast.js");
  const out = {};
  out.first = [
    firstSentence("## Title\n\n**Yes**, the [file](x.md) is ready. More text."),
    firstSentence("```js\ncode()\n```\nDone! Next"),
    firstSentence("a".repeat(300), 20),
    firstSentence(""),
  ];
  announce("CarlEgid answered: hello.");
  await new Promise((r) => setTimeout(r, 120));
  out.region = document.getElementById("sr-announcer").textContent;
  const layer = document.getElementById("toast-layer");
  showToast("Saved");
  const notice = layer.lastElementChild;
  out.notice = [notice.textContent, Boolean(notice.querySelector("button.toast-close[aria-label]")), notice.getAttribute("role")];
  notice.dispatchEvent(new MouseEvent("mouseenter"));
  for (const text of ["E1", "E2", "E2", "E3", "E4", "E5"]) showToast(text, { error: true });
  out.errors = [...layer.querySelectorAll(".toast.error")].map((n) => [n.textContent, n.getAttribute("role")]);
  layer.querySelector(".toast.error .toast-close").click();
  out.afterClose = [...layer.querySelectorAll(".toast.error")].map((n) => n.textContent);
  return out;
}
"""


def test_announcements_and_toasts():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(SCRIPT)
            page.wait_for_timeout(5600)                       # past the notice's 5 s: it stays while hovered
            still = page.evaluate("[...document.querySelectorAll('#toast-layer .toast:not(.error)')].length")
            browser.close()
    finally:
        server.shutdown()
    assert out["first"] == ["Title Yes, the file is ready.", "Done!", "a" * 19 + "…", ""]
    assert out["region"] == "CarlEgid answered: hello."
    assert out["notice"] == ["Saved", True, None]
    assert out["errors"] == [[e, "alert"] for e in ("E2", "E2", "E3", "E4", "E5")]   # the last five stay
    assert out["afterClose"] == ["E2", "E3", "E4", "E5"]
    assert still == 1                                                          # hovered: not removed


def test_the_turn_end_is_announced():
    events = (INTERFACE / "js" / "chat_events.js").read_text(encoding="utf-8")
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    assert 'import { announce, firstSentence } from "./utils/announce.js";' in events
    assert 't("CarlEgid answered: {text}", { text: start })' in events and 'announce(t("Answer stopped"))' in events
    assert 'id="sr-announcer" role="status" aria-live="polite" aria-atomic="true"' in index
