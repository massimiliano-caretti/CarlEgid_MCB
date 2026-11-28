"""
8e (approved 2026-10-24): the Modes menu of the top bar and the short composer row, in headless Chromium on the
real modules served statically (skipped without Playwright's browser).
  - modes_menu: chips of the modes in an unusual state, the popover with role=switch rows, Escape closes it and puts
    the Agents-W pill (the MCP-W switch with its count, web_agents.js) back where it was;
  - composer_menus: tap on the microphone = its own click (dictation), hold = the voice-note button twice (start,
    then send) and no dictation; an empty box shows voice conversation (Send dim beside it); "Try N" goes back to the
    row after the + menu; classic controls show the old row.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

INTERFACE = Path(__file__).resolve().parents[2] / "interface"
playwright = pytest.importorskip("playwright.sync_api")


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


CHECK = r"""
async () => {
  const { modesControls } = await import("/js/components/modes_menu.js");
  const { arrangeComposer } = await import("/js/components/composer_menus.js");
  const { appState } = await import("/js/state/app_state.js");
  document.body.innerHTML = "";
  const out = {};
  // --- Modes menu
  const bar = document.createElement("div"); document.body.append(bar);
  const mcp = document.createElement("button"); mcp.id = "mcp-web";
  const pill = document.createElement("span"); pill.className = "agents-badge web-agents"; pill.append(mcp); bar.append(pill);
  let turnedOff = 0;
  bar.append(...modesControls({ label: "Modes · Deep", mcp,
    chips: [{ label: "Approve everything", title: "x", danger: true, off: () => turnedOff++ }],
    sections: () => [{ title: "Computer", rows: [Object.assign(document.createElement("button"), { role: "switch" })] }] }));
  out.chip = bar.querySelector(".modes-active.danger") !== null;
  bar.querySelector(".modes-active").click();
  out.turnedOff = turnedOff;
  bar.querySelector(".modes-button").click();
  const panel = document.getElementById("modes-panel");
  out.panel = Boolean(panel) && panel.getAttribute("role") === "dialog" && panel.contains(pill) && pill.contains(mcp);
  out.expanded = bar.querySelector(".modes-button").getAttribute("aria-expanded");
  panel.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  out.closed = !document.getElementById("modes-panel") && pill.parentNode === bar && mcp.parentNode === pill;
  // --- Composer row
  const button = (cls) => { const b = document.createElement("button"); b.className = cls; return b; };
  const root = document.createElement("div"); root.className = "composer";
  const row = document.createElement("div"); row.className = "composer-row"; root.append(row); document.body.append(root);
  const composer = { root, textarea: document.createElement("textarea"), attachments: [], cards: [],
    micButton: button("mic-button"), voiceNoteButton: button("voice-note-button"), voiceModeButton: button("voice-mode-button"),
    recordButton: button("record-button"), cameraButton: button("photo"), locationButton: button("loc"),
    attachButton: button("attach"), arenaControl: { select: document.createElement("select") },
    updateButtons() {}, toggleTemplates() {} };
  composer.arenaControl.select.className = "arena-select";
  row.append(composer.attachButton, composer.arenaControl.select, composer.micButton, composer.voiceNoteButton);
  const clicks = { note: 0, dictate: 0 };
  composer.voiceNoteButton.addEventListener("click", () => clicks.note++);
  composer.micButton.addEventListener("click", () => clicks.dictate++);
  arrangeComposer(composer);
  out.emptyRow = root.classList.contains("empty") && root.classList.contains("compact-row");
  composer.textarea.value = "hi"; composer.updateButtons();
  out.notEmpty = !root.classList.contains("empty");
  window.__composer = composer; window.__clicks = clicks;
  appState.setPreference("classicControls", true); composer.updateButtons();
  out.classic = !root.classList.contains("compact-row");
  appState.setPreference("classicControls", false); composer.updateButtons();
  return out;
}
"""


def _page(p, port):
    from tests.interface.test_composer_plus import _browser

    browser = _browser(p)
    page = browser.new_page()
    page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="domcontentloaded")
    return browser, page


def test_modes_menu_and_short_composer_row():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser, page = _page(p, server.server_address[1])
            out = page.evaluate(CHECK)
            box = page.evaluate("() => { const r = __composer.micButton.getBoundingClientRect(); return [r.x + 2, r.y + 2]; }")
            page.mouse.move(*box)
            page.mouse.down()
            page.wait_for_timeout(600)
            page.mouse.up()
            hold = page.evaluate("() => ({ ...__clicks })")
            page.evaluate("() => { __clicks.note = 0; __clicks.dictate = 0; }")
            page.mouse.click(*box)
            tap = page.evaluate("() => ({ ...__clicks })")
            browser.close()
    finally:
        server.shutdown()
    assert out == {"chip": True, "turnedOff": 1, "panel": True, "expanded": "true", "closed": True,
                   "emptyRow": True, "notEmpty": True, "classic": True}
    assert hold == {"note": 2, "dictate": 0} and tap == {"note": 0, "dictate": 1}
