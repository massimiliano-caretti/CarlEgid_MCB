"""
Whose Escape is it (js/utils/escape_owner.js, used by main.js): the page's Escape stops the running answer, but never
when the Escape belongs to something else open on the page (UI audit 27/11), in headless Chromium on the real module:
  - a menu that closes itself on Escape (the sidebar's menus, the artifacts' chat menu) or a popover dialog;
  - a field being edited (a rename, the sidebar search), not the message box;
  - a menu or the lightbox still open with the focus elsewhere; an Escape another handler already used;
  - the message box and the page itself keep the old Escape (stop the answer).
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
  const { escapeTaken } = await import("/js/utils/escape_owner.js");
  document.body.innerHTML = '<textarea id="box"></textarea><input id="search"><button id="plain">x</button>';
  const box = document.getElementById("box");
  const taken = (target, prevent = false) => {
    let result = null;
    const listen = (e) => { result = escapeTaken(e, box); };
    document.addEventListener("keydown", listen);
    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    if (prevent) target.addEventListener("keydown", (e) => e.preventDefault(), { once: true });
    target.dispatchEvent(event);
    document.removeEventListener("keydown", listen);
    return result;
  };
  const out = {};
  out.box = taken(box);
  out.page = taken(document.getElementById("plain"));
  out.field = taken(document.getElementById("search"));
  // a menu that removes itself on its own Escape, before the page's handler runs
  const menu = document.createElement("div"); menu.className = "context-menu"; menu.setAttribute("role", "menu");
  const item = document.createElement("button"); menu.append(item); document.body.append(menu);
  menu.addEventListener("keydown", (e) => { if (e.key === "Escape") menu.remove(); });
  out.menuClosing = taken(item);
  out.menuGone = !document.querySelector(".context-menu");
  // a menu still open while the focus is elsewhere
  document.body.append(Object.assign(document.createElement("div"), { className: "context-menu" }));
  out.menuOpen = taken(document.getElementById("plain"));
  document.querySelector(".context-menu").remove();
  const panel = Object.assign(document.createElement("div"), { className: "modes-panel" }); panel.setAttribute("role", "dialog");
  const select = document.createElement("select"); panel.append(select); document.body.append(panel);
  out.modes = taken(select);
  panel.remove();
  document.body.append(Object.assign(document.createElement("div"), { className: "lightbox" }));
  out.lightbox = taken(document.body);
  document.querySelector(".lightbox").remove();
  out.prevented = taken(document.getElementById("plain"), true);
  out.after = [taken(box), taken(document.body)];
  return out;
}
"""


def test_escape_belongs_to_what_is_open():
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
    assert out["box"] is False and out["page"] is False       # the message box and the page: stop the answer
    assert out["field"] is True                                # a field being edited keeps its Escape
    assert out["menuClosing"] is True and out["menuGone"] is True
    assert out["menuOpen"] is True and out["modes"] is True and out["lightbox"] is True
    assert out["prevented"] is True
    assert out["after"] == [False, False]                      # nothing open any more: as before


def test_main_asks_before_stopping():
    main = (INTERFACE / "js" / "main.js").read_text(encoding="utf-8")
    assert 'import { escapeTaken } from "./utils/escape_owner.js";' in main
    assert "if (inDialog || escapeTaken(event, composer.textarea)) return;" in main
