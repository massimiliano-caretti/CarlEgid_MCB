"""
Interface customisation of the web UI, driven in node (no browser):

  - keyboard shortcuts (interface/js/state/keybindings.js): the defaults are the shortcuts the interface always had,
    events match their combination exactly, a combination already in use is refused (conflict), reserved keys and
    plain letters are refused, binding the default again removes the override, "/help" rows show the user's keys;
  - vim mode of the box (components/vim_mode.js): INSERT leaves every key to the box, Esc goes to NORMAL and is not
    passed on, NORMAL motions and edits, Esc in NORMAL is left to the page, a dialog open keeps Esc for the dialog,
    Ctrl combinations always pass;
  - status line (components/status_bar.js): items in the chosen order, empty items left out, nothing chosen = no
    line, registered items (hook point for other components);
  - defaults = today's interface: preferences off, payload without output_style for the default style, wiring.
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

PRELUDE = """
globalThis.localStorage = { getItem: () => null, setItem() {} };
class FakeNode { constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.hidden = false;
  this._classes = new Set(); this.textContent = ""; this.value = ""; this.selectionStart = 0; }
  get classList() { const self = this; return { toggle(c, on) { if (on) self._classes.add(c); else self._classes.delete(c); },
    contains: (c) => self._classes.has(c) }; }
  setSelectionRange(a) { this.selectionStart = a; }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener() {} append(...nodes) { this.children.push(...nodes); } }
globalThis.Node = FakeNode;
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (t) => { const n = new FakeNode("#text"); n.textContent = t; return n; },
  getElementById: () => null, documentElement: {} };
const ev = (key, extra = {}) => ({ key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, isComposing: false,
  preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; }, ...extra });
"""

KEYBINDINGS_SCRIPT = PRELUDE + """
const kb = await import("__JS__/state/keybindings.js");
const r = {};
r.defaults = kb.effectiveBindings({});
r.defaultsNoConflict = kb.findConflicts(r.defaults);
r.matches = {
  newChat: kb.eventMatches(ev("O", { ctrlKey: true, shiftKey: true }), "Ctrl+Shift+O"),
  newChatMac: kb.eventMatches(ev("o", { metaKey: true, shiftKey: true }), "Ctrl+Shift+O"),
  archive: kb.eventMatches(ev("k", { ctrlKey: true }), "Ctrl+K"),
  archiveWithShift: kb.eventMatches(ev("K", { ctrlKey: true, shiftKey: true }), "Ctrl+K"),
  slash: kb.eventMatches(ev("/"), "/"),
  slashShifted: kb.eventMatches(ev("/", { shiftKey: true }), "/"),
  ctrlSlash: kb.eventMatches(ev("/", { ctrlKey: true }), "/"),
  modifierAlone: kb.comboFromEvent(ev("Control", { ctrlKey: true })),
};
r.plain = [kb.isPlainCombo("/"), kb.isPlainCombo("Ctrl+K"), kb.isPlainCombo("Alt+N")];
r.normalize = [kb.normalizeCombo("shift+ctrl+o"), kb.normalizeCombo("cmd+k"), kb.normalizeCombo("Alt+Shift+F2")];
const ok = kb.rebind({}, "archive", "Ctrl+Alt+A");
r.ok = ok;
r.conflict = kb.rebind(ok.overrides, "newChat", "ctrl+alt+a");
r.reserved = kb.rebind({}, "search", "Escape").error;
r.plainLetter = kb.rebind({}, "search", "J").error;
r.unknown = kb.rebind({}, "nope", "Ctrl+J").error;
r.backToDefault = kb.rebind(ok.overrides, "archive", "Ctrl+K").overrides;
r.swap = kb.rebind({}, "archive", "Ctrl+F");             // taken by search: refused
r.invalidStored = kb.effectiveBindings({ archive: "Escape", search: 12 });
r.storedConflict = kb.findConflicts(kb.effectiveBindings({ archive: "Ctrl+F" }));
r.rows = kb.shortcutRows({ archive: "Ctrl+Alt+A" }).map((row) => [row.keys, row.custom === true]);
console.log(JSON.stringify(r));
"""

VIM_SCRIPT = PRELUDE + """
const { vimKey, vimState, VimMode } = await import("__JS__/components/vim_mode.js");
const r = {};
const run = (value, cursor, keys, mode = "normal") => {
  let state = { ...vimState(value, cursor), mode };
  const handled = [];
  for (const key of keys) { const out = vimKey(state, key); state = out.state; handled.push(out.handled); }
  return { value: state.value, cursor: state.cursor, mode: state.mode, handled };
};
r.insertTyping = run("abc", 3, ["x", "Enter", "ArrowUp"], "insert");
r.insertEsc = run("abc", 3, ["Escape"], "insert");
r.normalEsc = run("abc", 1, ["Escape"]);
r.motions = [run("hello world foo", 0, ["w"]).cursor, run("hello world foo", 0, ["w", "w"]).cursor, run("hello world foo", 0, ["2", "w"]).cursor,
  run("hello world", 8, ["b"]).cursor, run("hello world", 0, ["e"]).cursor, run("hello world", 4, ["0"]).cursor, run("hello world", 0, ["$"]).cursor,
  run("  indented", 9, ["^"]).cursor, run("hello", 4, ["l"]).cursor, run("hello", 0, ["h"]).cursor];
r.lines = [run("ab\\ncdef\\ng", 1, ["j"]).cursor, run("ab\\ncdef\\ng", 6, ["k"]).cursor, run("ab\\ncdef\\ng", 5, ["g", "g"]).cursor,
  run("ab\\ncdef\\ng", 0, ["G"]).cursor];
r.x = run("hello", 1, ["x"]);
r.count = run("hello", 0, ["3", "x"]);
r.dd = run("one\\ntwo\\nthree", 5, ["d", "d"]);
r.ddLast = run("one\\ntwo", 5, ["d", "d"]);
r.ddOnly = run("solo", 2, ["d", "d"]);
r.dw = run("hello world", 0, ["d", "w"]);
r.cw = run("hello world", 0, ["c", "w"]);
r.D = run("hello world", 5, ["D"]);
r.C = run("hello world", 5, ["C"]);
r.yyp = run("one\\ntwo", 0, ["y", "y", "p"]);
r.xp = run("ab", 0, ["x", "p"]);
r.undo = run("hello", 0, ["x", "x", "u"]);
r.inserts = { i: run("abc", 1, ["i"]), a: run("abc", 1, ["a"]), I: run("  abc", 4, ["I"]), A: run("abc", 0, ["A"]),
  o: run("ab\\ncd", 0, ["o"]), O: run("ab\\ncd", 3, ["O"]) };
r.swallowed = run("abc", 0, ["z", "Q"]);
r.passes = run("abc", 0, ["Enter", "Tab", "ArrowDown"]);
r.pendingEsc = run("abc", 0, ["d", "Escape"]);

// The textarea layer: dialog open keeps Esc, Ctrl passes, disabled = nothing
const textarea = new FakeNode("textarea");
let dialog = false; let changes = 0;
const vim = new VimMode(textarea, { onChange: () => { changes += 1; }, dialogOpen: () => dialog });
textarea.value = "abc"; textarea.selectionStart = 3;
r.offPasses = vim.handleKeydown(ev("Escape"));
vim.setEnabled(true);
r.indicator = [vim.indicator.hidden, vim.indicator.textContent];
dialog = true;
r.dialogEsc = vim.handleKeydown(ev("Escape"));
dialog = false;
const esc = ev("Escape");
r.toNormal = [vim.handleKeydown(esc), esc.prevented === true, esc.stopped === true, vim.state.mode, vim.indicator.textContent,
  textarea._classes.has("vim-normal")];
r.ctrlPasses = vim.handleKeydown(ev("k", { ctrlKey: true }));
r.edit = [vim.handleKeydown(ev("x")), textarea.value, changes];
r.normalEscLeft = vim.handleKeydown(ev("Escape"));
textarea.value = ""; vim.reset();
r.resetInsert = vim.state.mode;
vim.setEnabled(false);
r.offAgain = [vim.indicator.hidden, vim.handleKeydown(ev("x"))];
console.log(JSON.stringify(r));
"""

STATUS_SCRIPT = PRELUDE + """
const status = await import("__JS__/components/status_bar.js");
const r = {};
const data = { model: "qwen3:8b", context: { used: 9800, window: 16384 }, branch: "feature/x", chatSeconds: 125, lastSeconds: 34 };
r.all = status.statusParts(["time", "model", "context", "branch"], data);
r.none = status.statusParts([], data);
r.notArray = status.statusParts(null, data);
r.empty = status.statusParts(["model", "context", "branch", "time"], { model: "", context: null, branch: "", chatSeconds: 0, lastSeconds: 0 });
r.auto = status.statusParts(["model"], { model: "auto" });
r.onlyOne = status.statusParts(["time"], { chatSeconds: 34, lastSeconds: 34 });
r.ids = status.statusItems().map((item) => item.id);
let clock = "24 min";
const refresh = status.registerStatusItem({ id: "memory", label: "Model in memory", text: () => clock });
r.registered = [status.statusItems().map((item) => item.id), status.statusParts(["memory", "model"], data), typeof refresh];
clock = "";
r.registeredEmpty = status.statusParts(["memory"], data);
try { status.registerStatusItem({ id: "model", text: () => "x" }); r.duplicate = "accepted"; } catch (_) { r.duplicate = "refused"; }
status.registerStatusItem({ id: "broken", label: "Broken", text: () => { throw new Error("x"); } });
r.broken = status.statusParts(["broken", "model"], data);
r.seconds = status.chatSeconds([{ stats: { turn: { elapsed_s: 10.5 } } }, { stats: {} }, {}, { stats: { turn: { elapsed_s: 4 } } }]);
console.log(JSON.stringify(r));
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", script.replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_keybindings_defaults_matching_and_conflicts():
    out = run_node(KEYBINDINGS_SCRIPT)
    # The defaults are the shortcuts the interface always had, and the command palette's Ctrl+P (UNS-19)
    assert out["defaults"] == {"newChat": "Ctrl+Shift+O", "archive": "Ctrl+K", "search": "Ctrl+F", "copyLast": "Ctrl+Shift+C",
                               "captureWindow": "Ctrl+Alt+S", "focusComposer": "/", "palette": "Ctrl+P"}
    assert out["defaultsNoConflict"] == []
    assert out["matches"] == {"newChat": True, "newChatMac": True, "archive": True, "archiveWithShift": False, "slash": True,
                              "slashShifted": True, "ctrlSlash": False, "modifierAlone": ""}
    assert out["plain"] == [True, False, False]
    assert out["normalize"] == ["Ctrl+Shift+O", "Ctrl+K", "Alt+Shift+F2"]
    assert out["ok"] == {"overrides": {"archive": "Ctrl+Alt+A"}, "error": ""}
    assert out["conflict"]["error"] == "Already used by another shortcut" and out["conflict"]["conflict"] == "archive"
    assert out["conflict"]["overrides"] == {"archive": "Ctrl+Alt+A"}                       # unchanged
    assert "reserved" in out["reserved"] and "Ctrl or Alt" in out["plainLetter"] and out["unknown"] == "Unknown shortcut"
    assert out["backToDefault"] == {}
    assert out["swap"]["conflict"] == "search"
    assert out["invalidStored"]["archive"] == "Ctrl+K" and out["invalidStored"]["search"] == "Ctrl+F"   # bad stored values ignored
    assert out["storedConflict"] == [{"keys": "Ctrl+F", "actions": ["archive", "search"]}]   # shown in Settings
    rows = out["rows"]
    assert rows[1] == ["Ctrl+Alt+A", True] and rows[0] == ["Ctrl+Shift+O", False]
    assert [row[0] for row in rows[-3:]] == ["Esc", "↑", "Shift+Enter"]


@needs_node
def test_vim_mode_keys():
    out = run_node(VIM_SCRIPT)
    assert out["insertTyping"]["handled"] == [False, False, False] and out["insertTyping"]["value"] == "abc"
    assert out["insertEsc"] == {"value": "abc", "cursor": 2, "mode": "normal", "handled": [True]}
    assert out["normalEsc"]["handled"] == [False]                       # left to the page (stop / cancel the edit)
    assert out["motions"] == [6, 12, 12, 6, 4, 0, 10, 2, 4, 0]
    assert out["lines"] == [4, 1, 0, 8]
    assert out["x"]["value"] == "hllo" and out["count"]["value"] == "lo"
    assert out["dd"]["value"] == "one\nthree" and out["dd"]["cursor"] == 4
    assert out["ddLast"]["value"] == "one" and out["ddLast"]["cursor"] == 0
    assert out["ddOnly"]["value"] == ""
    assert out["dw"]["value"] == "world"
    assert out["cw"]["value"] == " world" and out["cw"]["mode"] == "insert"
    assert out["D"]["value"] == "hello" and out["D"]["mode"] == "normal"
    assert out["C"]["value"] == "hello" and out["C"]["mode"] == "insert"
    assert out["yyp"]["value"] == "one\none\ntwo"
    assert out["xp"]["value"] == "ba"
    assert out["undo"]["value"] == "ello"                               # the second x undone
    inserts = out["inserts"]
    assert {k: (v["mode"], v["cursor"]) for k, v in inserts.items()} == {
        "i": ("insert", 1), "a": ("insert", 2), "I": ("insert", 2), "A": ("insert", 3), "o": ("insert", 3), "O": ("insert", 3)}
    assert inserts["o"]["value"] == "ab\n\ncd" and inserts["O"]["value"] == "ab\n\ncd"
    assert out["swallowed"] == {"value": "abc", "cursor": 0, "mode": "normal", "handled": [True, True]}   # never typed
    assert out["passes"]["handled"] == [False, False, False]           # Enter sends, Tab and arrows as always
    assert out["pendingEsc"]["handled"] == [True, True]                # Esc cancels a pending operator
    assert out["offPasses"] is False
    assert out["indicator"] == [False, "INSERT"]
    assert out["dialogEsc"] is False                                   # the dialog closes, as always
    assert out["toNormal"] == [True, True, True, "normal", "NORMAL", True]
    assert out["ctrlPasses"] is False
    assert out["edit"] == [True, "ab", 1]                               # Esc put the cursor on "c"
    assert out["normalEscLeft"] is False
    assert out["resetInsert"] == "insert"
    assert out["offAgain"] == [True, False]


@needs_node
def test_status_line_items():
    out = run_node(STATUS_SCRIPT)
    assert out["all"] == [{"id": "time", "text": "2 min 05 s answering (last 34 s)"}, {"id": "model", "text": "qwen3:8b"},
                          {"id": "context", "text": "9.8k/16k"}, {"id": "branch", "text": "⎇ feature/x"}]
    assert out["none"] == [] and out["notArray"] == [] and out["empty"] == []
    assert out["auto"] == [{"id": "model", "text": "Auto"}]
    assert out["onlyOne"] == [{"id": "time", "text": "34 s answering"}]
    assert out["ids"] == ["model", "context", "branch", "time"]
    assert out["registered"][0] == ["model", "context", "branch", "time", "memory"]
    assert out["registered"][1] == [{"id": "memory", "text": "24 min"}, {"id": "model", "text": "qwen3:8b"}]
    assert out["registered"][2] == "function"
    assert out["registeredEmpty"] == [] and out["duplicate"] == "refused"
    assert out["broken"] == [{"id": "model", "text": "qwen3:8b"}]      # a failing item never breaks the line
    assert out["seconds"] == 14.5


# --------------------------------------------------------------------------- #
# Defaults = today's interface, and the wiring
# --------------------------------------------------------------------------- #

def read(path: str) -> str:
    return (JS / path).read_text(encoding="utf-8")


def test_defaults_leave_the_interface_as_it_was():
    state = read("state/app_state.js")
    for line in ('keybindings: {},', 'vimMode: false,', 'statusLine: [],', 'outputStyle: "default",'):
        assert line in state, line
    # The default style is not even sent: the chat request is the one of before
    controller = read("chat_controller.js")
    assert 'preferences.outputStyle !== "default" ? { output_style: preferences.outputStyle } : {}' in controller
    # The status line starts hidden; the toolbar shows the style only when it is not the default
    html = (PROJECT_ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert '<div class="status-bar" id="status-bar" hidden></div>' in html
    toolbar = read("components/toolbar.js")
    assert 'preferences.outputStyle !== "default"' in toolbar


def test_wiring():
    main = read("main.js")
    assert "effectiveBindings(appState.get(\"preferences\").keybindings)" in main and "eventMatches(event, combo)" in main
    assert "isPlainCombo(combo) && (inDialog || document.activeElement !== document.body)" in main
    assert 'event.key.toLowerCase() === "f"' not in main                       # Ctrl+F is one of the bindings now
    assert "controller.eventObservers = [(event) => statusBar.observe(event), (event) => companion.observeChat(event)]" in main
    composer = read("components/composer.js")
    menus = composer.index("if (this.mentionMenu.handleKeydown(event)) return;")
    assert menus < composer.index("if (this.vim.handleKeydown(event)) return;") < composer.index('if (event.key === "Enter"')
    commands = read("components/slash_commands.js")
    assert 'id: "style"' in commands and "shortcutRows(appState.get(\"preferences\").keybindings)" in commands
    settings = read("components/settings_panel.js")
    assert "renderInterfaceSettings(body)" in settings and "renderOutputStyleSettings(body, this.client)" in settings
    client = read("api/engine_client.js")
    assert '"/api/output-styles"' in client
