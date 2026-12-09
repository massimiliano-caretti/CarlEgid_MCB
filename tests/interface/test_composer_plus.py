"""
The message box laid out like the big chat assistants (2026-11-15, composer_menus.js + composer_menu_core.js +
composer_tools.js + composer_connectors.js), in headless Chromium on the real modules served statically (skipped
without Playwright's browser). Every entry must reach the existing function, never a copy:
  - "+": Add files or photos clicks the attach button, Use a project folder the code project button, Request templates
    opens the templates, "Try N" is the real selector (moved in, put back on Escape), the focus goes back to "+";
    arrows move between the entries; role="menu" / "menuitem";
  - connectors: the shown native connectors are switches that PUT /api/connectors/{name} {enabled} and follow the
    engine's answer; MCP connectors are listed with their state, without a switch;
  - tools: Think harder sets the effort, its pill puts it back; Web search clicks the WEB button and an Internet
    blocked pill appears; the Model pill is clicked from its switch (its "Model off" is the button itself, no pill);
  - the model selector moves into the row and back with Classic controls, which also shows the old row;
  - "+" > Artifact opens the kinds' menu; the kind picked is a pill ("×" takes it off) and goes with ONE message
    (takeArtifactKind), nothing without a choice.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
JS = INTERFACE / "js"
playwright = pytest.importorskip("playwright.sync_api")


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


SETUP = r"""
async () => {
  const { arrangeComposer } = await import("/js/components/composer_menus.js");
  const { appState } = await import("/js/state/app_state.js");
  document.body.innerHTML = "";
  const make = (tag, cls, attrs = {}) => Object.assign(document.createElement(tag), { className: cls }, attrs);
  const calls = { attach: 0, project: 0, templates: 0, requests: [] };
  // top bar: the model selector, the code project button, WEB (a click switches its "blocked" class)
  const topbar = make("header", "topbar");
  const selector = make("div", "model-selector", { id: "model-selector", textContent: "Auto" });
  const project = make("button", "toggle-chip", { id: "code-project", title: "Project" });
  project.addEventListener("click", () => calls.project++);
  const web = make("button", "web-activity", { id: "web-activity" });
  web.addEventListener("click", () => web.classList.toggle("blocked"));
  topbar.append(selector, project, web);
  document.body.append(topbar);
  // the composer and its row, with the Ollama switch in the power slot (a click flips on / off)
  const root = make("div", "composer");
  const row = make("div", "composer-row");
  root.append(make("textarea", ""), row);
  document.body.append(root);
  const button = (cls) => make("button", cls);
  const slot = make("span", "composer-switch-slot");
  const ollama = make("button", "model-pill on");
  ollama.addEventListener("click", () => { const on = ollama.classList.contains("on");
    ollama.classList.toggle("on", !on); ollama.classList.toggle("off", on); });
  slot.append(ollama);
  const client = {
    request: async (path, options = {}) => {
      calls.requests.push([path, options.method || "GET", options.body || null]);
      if (path === "/api/connectors") return { connectors: [
        { name: "github", label: "GitHub", status: "native", enabled: true, secret: "file" },
        { name: "jira", label: "Jira", status: "native", enabled: false, secret: "file" },
        { name: "notion", label: "Notion", status: "native", enabled: false, secret: "none" },
        { name: "future", label: "Future", status: "planned", enabled: false, secret: "none" }] };
      if (path.startsWith("/api/connectors/")) return { name: "jira", enabled: options.body.enabled, problem: "" };
      return {};
    },
    mcpServers: async () => [{ name: "files", status: "running", error: null, tools: [] }],
  };
  const composer = { root, textarea: root.querySelector("textarea"), attachments: [], cards: [], handlers: { client },
    micButton: button("mic-button"), voiceNoteButton: button("voice-note-button"), voiceModeButton: button("voice-mode-button"),
    recordButton: button("record-button"), cameraButton: button("photo"), locationButton: button("loc"),
    attachButton: button("attach"), sendButton: button("send-button"), stopButton: button("stop"),
    arenaControl: { select: make("select", "arena-select") },
    updateButtons() {}, toggleTemplates: (open) => { if (open) calls.templates++; } };
  composer.cameraButton.hidden = true;
  composer.attachButton.addEventListener("click", () => calls.attach++);
  composer.arenaControl.select.append(new Option("One approach", "0"), new Option("Try 2 approaches", "2"));
  row.append(slot, composer.attachButton, composer.arenaControl.select, composer.micButton, composer.voiceModeButton,
    composer.stopButton, composer.sendButton);
  appState.setPreference("effort", "auto");
  appState.setPreference("classicControls", false);
  window.__c = { composer, calls, appState, arrangeComposer, selector, topbar };
  window.__refresh = arrangeComposer(composer).refresh;
  return true;
}
"""

PLUS = r"""
async () => {
  const { composer, calls } = window.__c;
  const out = {};
  const plus = document.querySelector(".plus-menu-button");
  out.leftOrder = [...composer.root.querySelector(".composer-row").children].map((n) => n.className.split(" ").pop())
    .filter((name) => ["plus-menu-button", "tools-menu-button", "composer-pills"].includes(name));
  plus.click();
  let menu = document.querySelector(".composer-menu");
  out.role = menu.getAttribute("role");
  out.expanded = plus.getAttribute("aria-expanded");
  out.items = [...menu.querySelectorAll("[role='menuitem']")].map((n) => n.textContent);
  out.arenaInMenu = menu.contains(composer.arenaControl.select);
  out.firstFocused = document.activeElement.textContent;
  menu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  out.secondFocused = document.activeElement.textContent;
  await new Promise((r) => setTimeout(r, 50));                 // the connectors are read
  out.switches = [...menu.querySelectorAll("[role='menuitemcheckbox']")].map((n) => [n.textContent, n.getAttribute("aria-checked")]);
  out.mcp = [...menu.querySelectorAll(".composer-menu-status")].map((n) => n.textContent);
  const jira = [...menu.querySelectorAll("[role='menuitemcheckbox']")].find((n) => n.textContent === "Jira");
  jira.click();
  await new Promise((r) => setTimeout(r, 50));
  out.put = calls.requests.find(([path, method]) => method === "PUT");
  out.jiraOn = jira.getAttribute("aria-checked");
  out.stillOpen = Boolean(document.querySelector(".composer-menu"));
  menu.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  out.closed = !document.querySelector(".composer-menu") && document.activeElement === plus;
  out.arenaBack = composer.arenaControl.select.parentNode === composer.root.querySelector(".composer-row");
  const run = (label) => { plus.click(); [...document.querySelectorAll(".composer-menu [role='menuitem']")]
    .find((n) => n.textContent === label).click(); };
  run("Add files or photos"); run("Use a project folder"); run("Request templates");
  out.calls = { attach: calls.attach, project: calls.project, templates: calls.templates };
  return out;
}
"""

TOOLS = r"""
async () => {
  const { appState, selector, topbar } = window.__c;
  const out = {};
  const tools = document.querySelector(".tools-menu-button");
  const open = () => { tools.click(); return document.querySelector(".composer-menu"); };
  const toggle = async (label) => {
    const entry = [...open().querySelectorAll("[role='menuitemcheckbox']")].find((n) => n.textContent === label);
    entry.click();
    await new Promise((r) => setTimeout(r, 300));
    const state = entry.getAttribute("aria-checked");
    document.querySelector(".composer-menu")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return state;
  };
  out.think = await toggle("Think harder");
  out.effort = appState.get("preferences").effort;
  window.__refresh();
  const pills = () => [...document.querySelectorAll(".composer-pill")].map((n) => n.textContent);
  out.pillsAfterThink = pills();
  out.effortChip = document.querySelector(".effort-menu-button")?.textContent;
  document.querySelector(".effort-menu-button").click();             // the effort beside the model: its menu
  [...document.querySelectorAll(".composer-menu-item")].find((n) => n.textContent === "Auto").click();
  window.__refresh();
  out.effortBack = appState.get("preferences").effort;
  out.web = await toggle("Web search");
  out.ollama = await toggle("Local model (Ollama)");
  window.__refresh();
  out.pills = pills();
  out.selectorInRow = selector.parentNode.classList.contains("composer-model-slot");
  appState.setPreference("classicControls", true); window.__refresh();
  out.classic = [!document.querySelector(".composer").classList.contains("compact-row"), selector.parentNode === topbar];
  appState.setPreference("classicControls", false); window.__refresh();
  return out;
}
"""


ARTIFACT_KIND = r"""
async () => {
  const kinds = await import("/js/components/composer_artifact_kind.js");
  const out = {};
  const plus = document.querySelector(".plus-menu-button");
  const pills = () => [...document.querySelectorAll(".composer-pill")].map((n) => n.textContent);
  out.none = JSON.stringify(kinds.takeArtifactKind());
  plus.click();
  [...document.querySelectorAll(".composer-menu [role='menuitem']")].find((n) => n.textContent === "Artifact").click();
  await new Promise((r) => setTimeout(r, 50));
  const menu = document.querySelector(".artifact-kind-menu");
  out.kinds = [...menu.querySelectorAll("[role='menuitem']")].map((n) => n.textContent);
  [...menu.querySelectorAll("[role='menuitem']")].find((n) => n.textContent === "Spreadsheet").click();
  out.pills = pills();
  plus.click();
  out.entry = [...document.querySelectorAll(".composer-menu [role='menuitem']")].map((n) => n.textContent)
    .find((text) => text.startsWith("Artifact"));
  document.querySelector(".composer-menu").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  out.sent = JSON.stringify(kinds.takeArtifactKind());
  out.after = [pills(), JSON.stringify(kinds.takeArtifactKind())];
  kinds.chooseArtifactKind("voice");
  [...document.querySelectorAll(".composer-pill")].find((n) => n.textContent.startsWith("Artifact")).click();
  out.removed = [pills(), kinds.chosenArtifactKind()];
  return out;
}
"""


def _browser(p):
    """Playwright's own Chromium, else the installed Google Chrome; skipped when neither starts."""
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _run():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            # a page of the same origin that does not start the app (main.js would arrange its own composer too)
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.evaluate(SETUP)
            plus = page.evaluate(PLUS)
            tools = page.evaluate(TOOLS)
            kind = page.evaluate(ARTIFACT_KIND)
            browser.close()
    finally:
        server.shutdown()
    return plus, tools, kind


def test_plus_menu_tools_menu_pills_and_classic_controls():
    plus, tools, kind = _run()
    assert plus["leftOrder"] == ["plus-menu-button", "tools-menu-button", "composer-pills"]
    assert plus["role"] == "menu" and plus["expanded"] == "true"
    # "Add context" lives here since 2026-12-09 (the owner: no separate button in the row)
    assert plus["items"][:3] == ["Add files or photos", "Add context or an agent (@)", "Use a project folder"]
    assert {"Manage connectors", "Add a connector", "Request templates"} <= set(plus["items"])
    assert plus["arenaInMenu"] and plus["arenaBack"]
    assert plus["firstFocused"] == "Add files or photos" and plus["secondFocused"] == "Add context or an agent (@)"
    # on, or set up once (a saved secret): shown; never set up, or only planned: not shown
    assert plus["switches"] == [["GitHub", "true"], ["Jira", "false"]]
    assert plus["mcp"] == ["fileson"]
    assert plus["put"] == ["/api/connectors/jira", "PUT", {"enabled": True}]
    assert plus["jiraOn"] == "true" and plus["stillOpen"] and plus["closed"]
    assert plus["calls"] == {"attach": 1, "project": 1, "templates": 1}
    assert tools["think"] == "true" and tools["effort"] == "deep"
    assert tools["pillsAfterThink"] == [] and tools["effortChip"] == "High" and tools["effortBack"] == "auto"
    assert tools["web"] == "false" and tools["ollama"] == "false"
    # no "Internet blocked" pill: the WEB button itself is in the row, red (owner 2026-12-09); "Model off" is the grey button
    assert tools["pills"] == []
    assert tools["selectorInRow"] and tools["classic"] == [True, True]
    assert kind["none"] == "{}"
    assert kind["kinds"] == ["Document", "Spreadsheet", "Presentation", "Dashboard", "Whiteboard", "Page", "React",
                             "Diagram", "Voice"]
    assert "Artifact: Spreadsheet" in kind["pills"] and kind["entry"] == "Artifact: Spreadsheet"
    assert kind["sent"] == '{"artifact_kind":"spreadsheet"}'
    assert "Artifact: Spreadsheet" not in kind["after"][0] and kind["after"][1] == "{}"
    assert not any(pill.startswith("Artifact") for pill in kind["removed"][0]) and kind["removed"][1] is None


def test_new_composer_files_are_wired_and_small():
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    assert 'href="css/composer_plus.css"' in index
    names = ["composer_menus.js", "composer_menu_core.js", "composer_tools.js", "composer_connectors.js",
             "composer_artifact_kind.js"]
    for name in names:
        assert len((JS / "components" / name).read_text(encoding="utf-8").splitlines()) <= 600
    jsconfig = (INTERFACE / "jsconfig.json").read_text(encoding="utf-8")
    assert all(f"js/components/{name}" in jsconfig for name in names[1:])
    connectors = (JS / "components" / "composer_connectors.js").read_text(encoding="utf-8")
    assert "/api/connectors/${encodeURIComponent(name)}" in connectors      # the same PUT as Settings
    lucide = (JS / "utils" / "lucide_icons.js").read_text(encoding="utf-8")
    assert "lucide-static 0.460.0" in lucide and "arrowUp:" in lucide and "slidersHorizontal:" in lucide
