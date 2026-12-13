"""
The artifact panel's keyboard and screen-reader behaviour (artifact_panel.js, artifact_keys.js, artifact_header.js
artifactMenu), in headless Chromium on the real modules served statically (skipped without a browser):
  - the panel is a region named after the artifact shown;
  - Escape closes its open menu (the focus back on the button), then leaves full screen, then (the focus inside)
    closes the panel, and the page's own Escape (stop the answer) never runs too; a dialog over it keeps its Escape;
  - in full screen Tab cycles inside the panel and a focus that leaves comes back;
  - Ctrl+Shift+A hides the panel and opens the last artifact again; Ctrl+. switches Preview / Code.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

import pytest

playwright = pytest.importorskip("playwright.sync_api")

SCRIPT = r"""
async () => {
  const panelModule = await import("/js/components/artifact_panel.js");
  const { artifactMenu } = await import("/js/components/artifact_header.js");
  await import("/js/components/artifact_keys.js");
  document.body.innerHTML = '<textarea id="box"></textarea><aside id="artifact-panel" hidden></aside><div id="dialog-layer"></div>';
  let pageEscapes = 0;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") pageEscapes += 1; });   // main.js stops the answer
  const opened = [];
  const press = (key, extra = {}) => (document.activeElement || document.body).dispatchEvent(
    new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...extra }));
  const out = {};
  const show = () => {
    const host = panelModule.openPanelHost({ onClose: () => opened.push("closed") });
    const more = Object.assign(document.createElement("button"), { textContent: "More", className: "artifact-tool" });
    const preview = Object.assign(document.createElement("button"), { textContent: "Preview", className: "artifact-segment on" });
    const code = Object.assign(document.createElement("button"), { textContent: "Code", className: "artifact-segment" });
    code.addEventListener("click", () => { code.classList.add("on"); preview.classList.remove("on"); out.mode = "code"; });
    host.body.append(more, preview, code);
    window.dispatchEvent(new CustomEvent("carlegid:artifact-viewer", { detail: { artifact: { id: "a1", title: "Budget" }, client: { name: "c" } } }));
    return { host, more, code };
  };
  let { host, more } = show();
  const panel = document.getElementById("artifact-panel");
  out.region = [panel.getAttribute("role"), panel.getAttribute("aria-label")];
  more.focus();
  artifactMenu(more, [{ label: "One", run() {} }, { label: "Two", run() {} }], "More");
  press("ArrowDown");
  out.arrow = document.activeElement.textContent;
  press("Escape");
  out.menu = [Boolean(document.querySelector(".artifact-menu")), document.activeElement === more, panel.hidden];
  host.setFullscreen(true);
  panel.querySelector(".artifact-panel-resizer").focus();          // the first focusable of the panel
  press("Tab", { shiftKey: true });
  out.trapBack = document.activeElement.textContent;               // from the first, Shift+Tab goes to the last
  press("Tab");
  out.trapForward = document.activeElement.className;              // from the last, Tab goes to the first
  document.getElementById("box").focus();
  out.focusBack = panel.contains(document.activeElement);
  press("Escape");
  out.full = [host.isFullscreen(), panel.hidden];
  more.focus();
  document.getElementById("dialog-layer").innerHTML = '<div class="dialog-backdrop"></div>';
  press("Escape");
  out.dialog = panel.hidden;
  document.getElementById("dialog-layer").innerHTML = "";
  press("Escape");
  out.closed = [panel.hidden, opened.slice(), pageEscapes];
  document.getElementById("box").focus();
  press("Escape");
  out.outside = pageEscapes;                                          // no panel: the page's Escape as before
  // Ctrl+Shift+A opens the last artifact again (through the viewer), and hides it
  const viewer = await import("/js/components/artifact_viewer.js");
  const keys = await import("/js/components/artifact_keys.js");
  out.shortcut = [keys.shortcutOf(new KeyboardEvent("keydown", { key: "A", ctrlKey: true, shiftKey: true }), false),
                  keys.shortcutOf(new KeyboardEvent("keydown", { key: ".", ctrlKey: true }), true),
                  keys.shortcutOf(new KeyboardEvent("keydown", { key: ".", ctrlKey: true }), false)];
  ({ host } = show());
  const code = [...panel.querySelectorAll(".artifact-segment")].find((n) => n.textContent === "Code");
  out.toggled = panelModule.toggleMode();
  out.hide = panelModule.togglePanel((client, id) => opened.push(["open", client.name, id]));
  out.reopen = panelModule.togglePanel((client, id) => opened.push(["open", client.name, id]));
  out.opens = opened.filter((o) => Array.isArray(o));
  return out;
}
"""


def test_escape_focus_trap_region_and_shortcuts():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(SCRIPT)
            browser.close()
    finally:
        server.shutdown()
    assert out["region"] == ["region", "Artifact panel: Budget"]
    assert out["arrow"] == "Two"
    assert out["menu"] == [False, True, False]                 # the menu closed, the focus back on its button
    assert out["trapBack"] == "Code" and out["trapForward"] == "artifact-panel-resizer" and out["focusBack"] is True
    assert out["full"] == [False, False]                       # Escape left full screen, the panel stays
    assert out["dialog"] is False                              # a dialog over it keeps its own Escape
    # closed; the page saw only the Escape meant for the dialog (main.js leaves it to the dialog), never the panel's
    assert out["closed"] == [True, ["closed"], 1]
    assert out["outside"] == 2
    assert out["shortcut"] == ["panel", "mode", ""]
    assert out["toggled"] is True and out["mode"] == "code"
    assert out["hide"] is True and out["reopen"] is True and out["opens"] == [["open", "c", "a1"]]


WRITING = r"""
async () => {
  const { observeArtifactWriting, fencedSoFar } = await import("/js/components/artifact_writing.js");
  const panelModule = await import("/js/components/artifact_panel.js");
  // the text fallback (interface.artifact_live_preview off): the live preview is test_artifact_live_browser.py
  (await import("/js/state/app_state.js")).appState.set({ config: { artifact_live_preview: false } });
  document.body.innerHTML = '<aside id="artifact-panel" hidden></aside>';
  const panel = document.getElementById("artifact-panel");
  const out = {};
  observeArtifactWriting({ type: "token", text: "ignored" });                  // nothing shown: nothing to do
  out.idle = panel.hidden;
  observeArtifactWriting({ type: "artifact_writing", kind: "document", chosen: false });
  out.shown = [panel.hidden, panel.querySelector(".artifact-title").textContent, panel.querySelector(".artifact-subtitle").textContent];
  for (const text of ["Here it is:\n```mark", "down\n# Basil\n", "Water it", " daily\n```\nDone."]) observeArtifactWriting({ type: "token", text });
  out.text = panel.querySelector(".artifact-writing-text").textContent;
  await new Promise((r) => setTimeout(r, 1100));
  out.clock = panel.querySelector(".artifact-writing-clock").textContent;
  observeArtifactWriting({ type: "activity", phase: "done" });
  out.ended = panel.hidden;
  // the real artifact takes the panel's place: the writing state goes with its host
  observeArtifactWriting({ type: "artifact_writing", kind: "slides" });
  const other = panelModule.openPanelHost();
  other.body.append(Object.assign(document.createElement("p"), { textContent: "the artifact" }));
  observeArtifactWriting({ type: "token", text: "```\nx" });
  out.replaced = [panel.hidden, panel.textContent];
  observeArtifactWriting({ type: "artifact_writing", kind: "page" });          // an artifact shown: left alone
  out.kept = panel.textContent;
  out.fence = [fencedSoFar("no fence"), fencedSoFar("```\n"), fencedSoFar("a\n```js\nlet x\n```\nb")];
  return out;
}
"""


def test_the_panel_shows_the_artifact_being_written():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(WRITING)
            browser.close()
    finally:
        server.shutdown()
    assert out["idle"] is True
    assert out["shown"] == [False, "Writing the artifact…", "Document"]
    assert out["text"] == "# Basil\nWater it daily\n" and out["clock"] in ("1 s", "2 s")
    assert out["ended"] is True
    assert out["replaced"] == [False, "the artifact"] and out["kept"] == "the artifact"
    assert out["fence"] == ["", "", "let x\n"]
