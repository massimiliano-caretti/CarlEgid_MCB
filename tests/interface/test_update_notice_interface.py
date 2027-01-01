"""
The update notice (FEAT-2, interface/js/components/update_notice.js), in headless Chromium on the real modules:
nothing without a notice; the notice once, with its button and its close button; closed, it stays hidden for that
version (this browser remembers it) and comes back for a newer one. main.js loads the module only when
GET /api/config carries update_notice, so with updates.notify off the page loads and asks nothing for it.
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
  document.body.innerHTML = '<div id="toast-layer"></div>';
  try { localStorage.clear(); } catch (_) {}
  const { showUpdateNotice } = await import("/js/components/update_notice.js");
  const layer = document.getElementById("toast-layer");
  const out = {};
  out.none = [await showUpdateNotice(null), await showUpdateNotice({ version: "G:001.0700" })];
  const notice = { version: "G:001.0700", head: "a".repeat(40), behind: 4 };
  const box = await showUpdateNotice(notice);
  out.shown = [box.textContent.includes("G:001.0700"), box.getAttribute("role"),
    Boolean(box.querySelector("button.button.small")), Boolean(box.querySelector("button.toast-close[aria-label]"))];
  out.twice = (await showUpdateNotice(notice)) === null && layer.querySelectorAll(".update-notice").length === 1;
  box.querySelector(".toast-close").click();
  out.closed = layer.querySelectorAll(".update-notice").length;
  out.sameAgain = await showUpdateNotice(notice);
  out.newer = Boolean(await showUpdateNotice({ version: "G:001.0701", head: "b".repeat(40), behind: 5 }));
  return out;
}
"""


def test_the_update_notice():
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
    assert out["none"] == [None, None]
    assert out["shown"] == [True, "status", True, True]
    assert out["twice"] is True and out["closed"] == 0
    assert out["sameAgain"] is None and out["newer"] is True


def test_main_loads_the_notice_only_when_the_config_has_one():
    main = (INTERFACE / "js" / "main.js").read_text(encoding="utf-8")
    assert 'if (config?.update_notice) import("./components/update_notice.js")' in main
    assert "update_notice" not in main.split("// --- initial data")[0]       # nothing imported statically
