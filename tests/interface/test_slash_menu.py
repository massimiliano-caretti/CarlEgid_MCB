"""
"/" command menu of the message box (interface/js/components/slash_menu.js, slash_commands.js), driven in node with a
minimal fake DOM:
  - parsing: "/" opens the whole list, "/me" filters it, "/effort de" filters the options, "/new Budget 2026" is a
    free-text argument, "/home/me/file" and plain text are never commands;
  - keys: arrows move, Enter/Tab choose, Escape closes for that text (reopens when it changes), Enter is left to the
    box when the menu is closed, unavailable commands are hidden;
  - wiring: the composer asks the menu first, main.js builds the commands, the toolbar shares the effort levels.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
JS = PROJECT_ROOT / "interface" / "js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

COMMAND_IDS = ["new", "temporary", "plan", "hints", "effort", "model", "profile", "collection", "template", "documents",
               "memory", "todo", "archive", "search", "settings", "share", "voice", "stop", "retry", "continue", "edit",
               "copy", "help"]

FAKE_DOM = """
class FakeNode {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.className = "";
    this._text = ""; this.parentNode = null; this.hidden = false; this.id = ""; this._classes = new Set(); }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  get firstChild() { return this.children[0] || null; }
  removeChild(node) { this.children = this.children.filter((n) => n !== node); }
  setAttribute(name, value) { this.attrs[name] = String(value); if (name === "id") this.id = String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  dispatchEvent(event) { (this.listeners[event.type] || []).forEach((handler) => handler(event)); return true; }
  click() { (this.listeners.click || []).forEach((handler) => handler({ preventDefault() {} })); }
  scrollIntoView() {}
  setSelectionRange() {}
  get classList() { const self = this; return {
    add(c) { self._classes.add(c); }, remove(c) { self._classes.delete(c); },
    toggle(c, on) { if (on) self._classes.add(c); else self._classes.delete(c); return on; },
    contains: (c) => self._classes.has(c) }; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
}
globalThis.Node = FakeNode;
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (text) => { const n = new FakeNode("#text");
  n._text = String(text); return n; }, getElementById: () => null, documentElement: {} };
function walk(node, out = []) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }
const byClass = (root, name) => walk(root).filter((n) => n.className.split(" ").includes(name));
const key = (k, extra = {}) => ({ key: k, shiftKey: false, isComposing: false, preventDefault() { this.prevented = true; }, ...extra });
"""

NODE_SCRIPT = FAKE_DOM + """
const { SlashMenu, parseSlashInput, matchCommands, matchOptions } = await import("__JS__/components/slash_menu.js");
const results = {};
results.parse = ["/", "/pl", "/effort de", "/new Budget 2026", "/home/me/file", "hello", "/a\\nb", "/Plan "]
  .map((value) => parseSlashInput(value));
const plain = [{ id: "plan", label: "Plan" }, { id: "help", label: "Help" }, { id: "hints", label: "Hints" },
  { id: "template", label: "Templates" }, { id: "stop", label: "Stop", available: () => false }];
results.match = { h: matchCommands(plain, "h").map((c) => c.id), lp: matchCommands(plain, "lp").map((c) => c.id),
  all: matchCommands(plain, "").map((c) => c.id), none: matchCommands(plain, "zz").map((c) => c.id) };
results.options = matchOptions([{ value: "deep", label: "Deep" }, { value: "auto", label: "Auto" }], "de").map((o) => o.value);

// A menu over a fake box with four commands: immediate, with options, with free text, unavailable
const ran = [];
const commands = [
  { id: "memory", label: "Memory", description: "Memory panel", run: (a) => ran.push(["memory", a]) },
  { id: "effort", label: "Effort", description: "Effort of the answers",
    options: () => ["auto", "fast", "normal", "deep", "heavy"].map((v) => ({ value: v, label: v[0].toUpperCase() + v.slice(1) })),
    run: (a) => ran.push(["effort", a]) },
  { id: "new", label: "New chat", description: "New chat", argument: "Name of the chat", run: (a) => ran.push(["new", a]) },
  { id: "stop", label: "Stop", description: "Stop", available: () => false, run: (a) => ran.push(["stop", a]) },
];
const textarea = new FakeNode("textarea"); textarea.value = "";
const container = new FakeNode("div");
const runs = [];
const menu = new SlashMenu({ textarea, container, commands: () => commands, onRun: () => runs.push(textarea.value) });
const type = (value) => { textarea.value = value; menu.refresh(); };
const shown = () => byClass(menu.root, "slash-item").map((n) => n.children[0].textContent);
const active = () => byClass(menu.root, "slash-item").findIndex((n) => n.getAttribute("aria-selected") === "true");

type("/");
results.allOpen = { open: menu.open, items: shown(), expanded: textarea.getAttribute("aria-expanded"), active: active() };
type("/me");
const enter1 = key("Enter");
results.memory = { items: shown(), consumed: menu.handleKeydown(enter1), ran: ran.slice(), box: textarea.value, open: menu.open,
  prevented: enter1.prevented === true, expanded: textarea.getAttribute("aria-expanded") };
type("/effort");
menu.handleKeydown(key("Enter"));
results.effortLevel2 = { box: textarea.value, items: shown(), heading: byClass(menu.root, "slash-heading").map((n) => n.textContent) };
menu.handleKeydown(key("ArrowDown")); menu.handleKeydown(key("ArrowDown"));
results.effortActive = active();
menu.handleKeydown(key("ArrowUp")); menu.handleKeydown(key("ArrowUp")); menu.handleKeydown(key("ArrowUp"));
results.effortWrapped = active();
menu.handleKeydown(key("Enter"));
results.effortRan = ran.slice(1);
type("/effort de");
results.effortTyped = shown();
menu.handleKeydown(key("Tab"));
results.effortTab = ran.slice(2);
type("/new Budget 2026");
results.newHint = { open: menu.open, items: shown(), hints: byClass(menu.root, "slash-hint").length };
results.newConsumed = menu.handleKeydown(key("Enter"));
results.newRan = ran.slice(3);
type("/home/me/file");
results.path = { open: menu.open, consumed: menu.handleKeydown(key("Enter")) };
type("/me");
menu.handleKeydown(key("Escape"));
results.escaped = { open: menu.open, expanded: textarea.getAttribute("aria-expanded") };
menu.refresh();
results.staysClosed = menu.open;
type("/mem");
results.reopens = menu.open;
type("/stop");
results.unavailable = menu.open;
type("/xyz");
results.unknown = { open: menu.open, consumed: menu.handleKeydown(key("Enter")) };
type("/memory extra");
results.extraText = menu.open;
type("/");
menu.handleKeydown(key("Enter", { shiftKey: true }));
results.shiftEnter = { open: menu.open, ran: ran.length };
byClass(menu.root, "slash-item")[1].click();            // the mouse: "effort" -> second level
results.clicked = textarea.value;
results.runs = runs;
console.log(JSON.stringify(results));
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", script.replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_slash_menu_parses_filters_and_handles_the_keys():
    out = run_node(NODE_SCRIPT)
    assert out["parse"] == [{"name": "", "argument": None}, {"name": "pl", "argument": None},
                            {"name": "effort", "argument": "de"}, {"name": "new", "argument": "Budget 2026"},
                            None, None, None, {"name": "plan", "argument": ""}]
    assert out["match"] == {"h": ["help", "hints"], "lp": ["help"], "all": ["plan", "help", "hints", "template"], "none": []}
    assert out["options"] == ["deep"]
    assert out["allOpen"] == {"open": True, "items": ["/memory", "/effort", "/new"], "expanded": "true", "active": 0}
    assert out["memory"] == {"items": ["/memory"], "consumed": True, "ran": [["memory", None]], "box": "", "open": False,
                             "prevented": True, "expanded": "false"}
    assert out["effortLevel2"]["box"] == "/effort "
    assert out["effortLevel2"]["items"] == ["Auto", "Fast", "Normal", "Deep", "Heavy"]
    assert out["effortLevel2"]["heading"] == ["/effort · Effort of the answers"]
    assert out["effortActive"] == 2 and out["effortWrapped"] == 4           # wraps around
    assert out["effortRan"] == [["effort", "heavy"]]
    assert out["effortTyped"] == ["Deep"] and out["effortTab"] == [["effort", "deep"]]
    assert out["newHint"] == {"open": True, "items": [], "hints": 1}
    assert out["newConsumed"] is True and out["newRan"] == [["new", "Budget 2026"]]
    assert out["path"] == {"open": False, "consumed": False}               # a path goes as a normal message
    assert out["escaped"] == {"open": False, "expanded": "false"} and out["staysClosed"] is False and out["reopens"] is True
    assert out["unavailable"] is False
    assert out["unknown"] == {"open": False, "consumed": False}
    assert out["extraText"] is False                                        # "/memory extra" is not a command
    assert out["shiftEnter"] == {"open": True, "ran": 4}                    # Shift+Enter is not a choice
    assert out["clicked"] == "/effort "
    assert out["runs"] == ["", "", "", ""]                                  # the box is empty when a command ran


def test_commands_and_wiring_in_the_interface():
    commands = (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    for command in COMMAND_IDS:
        assert f'id: "{command}"' in commands, command
    assert "Computer" not in commands.split("export function slashCommands")[1]    # sensitive switches stay chips
    composer = (JS / "components" / "composer.js").read_text(encoding="utf-8")
    assert "new SlashMenu(" in composer and "if (this.slashMenu.handleKeydown(event)) return;" in composer
    assert "this.slashMenu.refresh()" in composer and "export const REQUEST_TEMPLATES" in composer
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "commands: () => slashCommands({" in main and "toggleTemporary = enableTemporaryChat(controller)" in main
    assert "userActions: userActionsPanel" in main
    toolbar = (JS / "components" / "toolbar.js").read_text(encoding="utf-8")
    assert 'import { EFFORT_LEVELS } from "../state/effort_levels.js"' in toolbar and "const EFFORT_LEVELS" not in toolbar
    css = (PROJECT_ROOT / "interface" / "css" / "composer.css").read_text(encoding="utf-8")
    assert ".slash-menu" in css and ".slash-item.active" in css and ".commands-table" in css
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert '"/" command menu' in readme and "`/help`" in readme


@needs_node
@pytest.mark.parametrize("name", ["components/slash_menu.js", "components/slash_commands.js", "components/composer.js",
                                  "components/toolbar.js", "components/model_selector.js", "state/effort_levels.js", "main.js"])
def test_changed_scripts_parse(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_a_reduced_profile_hides_the_commands_of_its_missing_features():
    from tests.interface.test_review_interface import run_node

    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const { slashCommands, COMMAND_FEATURES } = await import("__JS__/components/slash_commands.js");
const context = { controller: {}, composer: { setText() {} }, panels: {}, modelSelector: { isInstalled: () => false },
  chatModels: () => [], templates: [], toggleTemporary() {} };
const offered = () => slashCommands(context).filter((c) => !c.available || c.available()).map((c) => c.id);
appState.set({ config: { features: ["core", "coding"], access: { owner: true } } });
const reduced = offered();
appState.set({ config: { access: { owner: true } } });
const full = offered();
appState.set({ currentConversation: { id: "c1", code_folder: "/tmp/p" } });
const coding = offered();
console.log(JSON.stringify({ reduced, full, coding, mapped: Object.keys(COMMAND_FEATURES) }));
""")
    for hidden in ("voice", "memory", "documents", "cameras", "music", "diary", "remote"):
        assert hidden not in out["reduced"] and hidden in out["full"], hidden
    assert "new" in out["reduced"] and "effort" in out["reduced"]
    assert "hints" not in out["full"] and "hints" in out["coding"]             # only where its chip is shown
    ids = (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert all(f'id: "{name}"' in ids for name in out["mapped"])              # no stale name in the map


@needs_node
def test_a_failed_pdf_export_is_a_message_and_the_diary_off_spends_no_turn():
    from tests.interface.test_review_interface import run_node

    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const { downloadPdf } = await import("__JS__/components/command_dialogs.js");
const { slashCommands } = await import("__JS__/components/slash_commands.js");
const opened = []; globalThis.window = { ...(globalThis.window || {}), open: (url) => opened.push(url) };
globalThis.fetch = async () => ({ ok: false, json: async () => ({ detail: "PDF export failed: LaTeX" }) });
await downloadPdf({ exportUrl: () => "/x.pdf" }, "c1");
const toasts = walk(document.body).map((n) => n.textContent).join(" ");
const sent = [];
const context = { controller: { send: (m) => sent.push(m) }, composer: { setText() {} }, panels: {},
  modelSelector: { isInstalled: () => false }, chatModels: () => [], templates: [], toggleTemporary() {} };
const diary = () => slashCommands(context).find((c) => c.id === "diary");
appState.set({ config: { presence_diary: false, access: { owner: true } } });
diary().run("");
const whenOff = sent.length;
appState.set({ config: { presence_diary: true, access: { owner: true } } });
diary().run("");
console.log(JSON.stringify({ toasts, opened, whenOff, whenOn: sent.length }));
""")
    assert "PDF export failed: LaTeX" in out["toasts"] and out["opened"] == []
    assert out["whenOff"] == 0 and out["whenOn"] == 1
