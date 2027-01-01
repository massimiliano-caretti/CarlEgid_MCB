"""
Settings > Updates after an update: "Go back to version ..." asks first, then sends exactly the commit the engine
offered; no button when the data were migrated, when the engine offers no way back, or once CarlEgid went back. On the
real page in headless Chromium.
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
  document.body.innerHTML = '<div id="toast-layer"></div><div id="dialog-layer"></div>';
  const { renderUpdatesSettings } = await import("/js/components/updates_settings.js");
  const done = { state: "done", running_version: "G:001.0002", version: "G:001.0002" };
  const way = { target: "old1", version: "G:001.0001", migrated: false };
  const sent = [];
  const open = async (more) => {
    const box = document.body.appendChild(document.createElement("div"));
    const client = { request: async (path, options) => {
      if (options?.method) { sent.push([options.method, path, options.body]); return { state: "waiting", back: true }; }
      return { version: "G:001.0002", check: {}, notify: false, ...more };
    } };
    await renderUpdatesSettings(box, client);
    return box;
  };
  const named = (root, text) => [...root.querySelectorAll("button")].filter((b) => b.textContent.startsWith(text));
  const out = {};
  out.none = named(await open({ apply: done, back: null }), "Go back").length;
  const migrated = await open({ apply: done, back: { ...way, migrated: true } });
  out.migrated = [named(migrated, "Go back").length, migrated.textContent.includes("also converted your data")];
  const returned = await open({ apply: { ...done, back: true, running_version: "G:001.0001" }, back: null });
  out.returned = [named(returned, "Go back").length, returned.textContent.includes("CarlEgid is back on version G:001.0001.")];
  const page = await open({ apply: done, back: way });
  named(page, "Go back to version G:001.0001")[0].click();
  await new Promise((r) => setTimeout(r, 200));
  out.asked = sent.length;
  named(document, "Go back to version G:001.0001").filter((b) => !page.contains(b))[0].click();
  await new Promise((r) => setTimeout(r, 300));
  out.sent = sent;
  out.waiting = page.textContent.includes("Going back starts as soon as nobody chats.");
  return out;
}
"""


def test_going_back_is_asked_first_and_offered_only_when_it_is_safe():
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
    assert out["none"] == 0 and out["migrated"] == [0, True] and out["returned"] == [0, True]
    assert out["asked"] == 0                                                     # nothing before the confirmation
    assert out["sent"] == [["POST", "/api/system/updates/back", {"target": "old1"}]] and out["waiting"]
