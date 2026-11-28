"""
UNS-19: the command palette (interface/js/components/command_palette*.js) and the order of the pinned chats
(sidebar_order.js) in node with the fake DOM of test_artifacts_interface.py: the fuzzy finder (accents, word starts,
several words, "/" for the commands, the highlight), what an empty box lists, the entries read from the app (chats,
the sidebar's rows and More entries shown to the user, the "/" commands with their options = the models), the
palette's combobox and its keys, the rebindable Ctrl+P, the pure reorder helpers and a move saved on the engine; and
nothing of it loads at start-up.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]


@needs_node
def test_the_fuzzy_finder():
    out = run_node("""
const m = await import("__JS__/components/command_palette_match.js");
const entries = [
  { key: "a", kind: "page", label: "Model Arena" }, { key: "b", kind: "chat", label: "Perché il cielo è blu" },
  { key: "c", kind: "model", label: "Model: qwen3.5:9b", keywords: "model qwen3.5:9b" },
  { key: "d", kind: "command", label: "Memory", keywords: "memory" }, { key: "e", kind: "chat", label: "Mamma mia" },
  { key: "f", kind: "setting", label: "Keyboard shortcuts" }];
const labels = (query) => m.rankEntries(entries, query).map((r) => r.entry.key);
console.log(JSON.stringify({
  fold: m.fold("Perché ÉTÉ"), arena: labels("arena"), accents: labels("perche"), words: labels("mod qwen"),
  slash: labels("/m"), none: labels("zzz"), initials: labels("ks"),
  pieces: m.highlightPieces("Model Arena", m.rankEntries(entries, "arena")[0].positions),
  empty: m.defaultView([{ kind: "chat" }, { kind: "chat" }, { kind: "command" }, { kind: "page" }, { kind: "chat", boost: 0.5 }],
    { chat: 1, command: 0 }).map((e) => e.kind + (e.boost ? "*" : "")),
  boosted: m.rankEntries([{ key: "x", kind: "chat", label: "Memo" }, { key: "y", kind: "chat", label: "Memo", boost: 1 }], "memo")
    .map((r) => r.entry.key),
}));
""")
    assert out["fold"] == "perche ete"
    assert out["arena"] == ["a"] and out["accents"] == ["b"] and out["words"] == ["c"]
    assert out["slash"][0] in ("c", "d") and set(out["slash"]) == {"c", "d"}       # "/" keeps the commands and models
    assert out["none"] == [] and out["initials"][0] == "f"                        # word starts: Keyboard Shortcuts
    assert out["pieces"] == [["Model ", False], ["Arena", True]]
    assert out["empty"] == ["chat*", "chat", "page"]                              # recent first, then the quotas
    assert out["boosted"] == ["y", "x"]


SOURCES = r"""
const { appState } = await import("__JS__/state/app_state.js");
const sources = await import("__JS__/components/command_palette_sources.js");
const button = (id, label, hidden = false) => { const b = new FakeNode("button"); b.id = id; b.hidden = hidden;
  b.className = "sidebar-link"; const span = new FakeNode("span"); span.textContent = label; b.append(span);
  b.clicked = 0; b.click = () => { b.clicked += 1; }; byId[id] = b; return b; };
const more = new FakeNode("div"); byId["sidebar-more-list"] = more;
more.append(button("open-memory", "Memory"), button("open-training", "Training", true), button("open-palette", "Command palette"),
  button("open-settings", "Settings"));
const audio = button("open-media-audio", "Audio");             // an entry of a titled group: the group is its detail
audio.closest = (selector) => selector === ".more-group" ? { querySelector: () => ({ textContent: " Media " }) } : null;
more.append(audio);
button("new-chat", "New chat");
const selected = [];
appState.set({ conversations: [{ id: "c1", title: "Budget", pinned: true, updated_at: "2026-11-24T10:00:00Z" },
  { id: "c2", title: "New chat", pinned: false, updated_at: "2026-11-24T09:00:00Z" }], currentConversationId: "c2" });
const ran = [];
const commands = [
  { id: "model", label: "Model", description: "Model of the answers", options: () => [{ value: "qwen3.5:9b", label: "qwen3.5:9b" }],
    run: (value) => ran.push(["model", value]) },
  { id: "new", label: "New chat", description: "New chat", argument: "Name of the chat", run: () => ran.push(["new"]) },
  { id: "memory", label: "Memory", description: "Memory panel", run: () => ran.push(["memory"]) },
  { id: "changes", label: "Changes", description: "Changes", available: () => false, run: () => ran.push(["changes"]) }];
const written = [];
"""


@needs_node
def test_the_entries_come_from_what_the_app_registers():
    out = run_node(SOURCES + """
const chats = sources.chatEntries({ onSelect: (id) => selected.push(id) });
chats[0].run();
const pages = sources.pageEntries();
pages.find((p) => p.label === "Settings").run();
const cmds = sources.commandEntries(commands, (text) => written.push(text));
cmds.forEach((c) => c.run());
const typed = sources.typedEntries("budget", { searchArchive: (q) => written.push(`archive:${q}`), searchSettings: () => {} });
typed[0].run();
console.log(JSON.stringify({ chats: chats.map((c) => [c.label, c.detail]), selected, pages: pages.map((p) => p.label),
  grouped: pages.filter((p) => p.detail).map((p) => [p.label, p.detail, p.keywords]),
  clicked: byId["open-settings"].clicked, cmds: cmds.map((c) => [c.kind, c.label]), ran, written,
  slashTyped: sources.typedEntries("/mo", {}).length, print: sources.printEntry().label }));
""")
    assert out["chats"] == [["Budget", "Pinned"], ["New chat", "Open now"]] and out["selected"] == ["c1"]
    assert out["pages"] == ["New chat", "Memory", "Settings", "Audio"]   # the hidden entry and the palette's own left out
    assert out["grouped"] == [["Audio", "Media", "Media"]]              # More's group: shown and searchable
    assert out["clicked"] == 1
    assert out["cmds"] == [["model", "Model: qwen3.5:9b"], ["command", "New chat"], ["command", "Memory"]]
    assert out["ran"] == [["model", "qwen3.5:9b"], ["memory"]]
    assert out["written"] == ["/new ", "archive:budget"]                 # a command that takes words goes to the box
    assert out["slashTyped"] == 0 and out["print"] == "Print this page"


@needs_node
def test_the_settings_sections_are_learned_when_settings_opens():
    out = run_node("""
let saved = null;
globalThis.localStorage = { getItem: () => saved, setItem: (key, value) => { saved = value; } };
const sources = await import("__JS__/components/command_palette_sources.js");
const dialog = new FakeNode("div"); const body = new FakeNode("div"); body.className = "dialog-body"; dialog.append(body);
body.querySelectorAll = (selector) => walk(body).slice(1).filter((n) => selector.split(", ").includes(n.tagName));   // document order
for (const [tag, text] of [["h3", "General"], ["h4", "Voice conversation"], ["h3", "Programming"]]) {
  const node = new FakeNode(tag); node.textContent = text; body.append(node); }
const label = new FakeNode("label"); label.textContent = "Interrupt by talking over the voice"; body.append(label);
sources.learnSettings(dialog, "en");
const opened = [];
const entries = sources.settingsEntries("en", (title) => opened.push(title));
entries[1].run();
console.log(JSON.stringify({ entries: entries.map((e) => [e.label, e.detail]), opened, other: sources.settingsEntries("it", () => {}).length,
  found: sources.findInSettings(dialog, "interrupt")?.textContent, heading: sources.findInSettings(dialog, "programming")?.tagName }));
""")
    assert out["entries"] == [["General", "Settings"], ["Voice conversation", "Settings › General"], ["Programming", "Settings"]]
    assert out["opened"] == ["Voice conversation"] and out["other"] == 0      # another language: learned again
    assert out["found"] == "Interrupt by talking over the voice" and out["heading"] == "h3"


@needs_node
def test_the_palette_is_a_keyboard_first_combobox():
    out = run_node(SOURCES + """
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes);
  nodes.forEach((n) => { byId[n.attrs.id || n.id] = n; n.dispatch("load"); }); };
document.head = head;
const { openCommandPalette } = await import("__JS__/components/command_palette.js");
const handlers = { onSelect: (id) => selected.push(id), commands: () => commands };
await openCommandPalette(handlers);
const input = walk(layer).find((n) => n.className === "palette-input");
const list = walk(layer).find((n) => n.className === "palette-list");
const rows = () => list.children.map((n) => n.textContent);
const first = rows();
input.value = "memo"; await input.dispatch("input");
const memo = rows();
const attrs = { role: input.attrs.role, controls: input.attrs["aria-controls"], listId: list.id, listRole: list.attrs.role,
  active: input.attrs["aria-activedescendant"] };
await input.dispatch("keydown", { key: "ArrowDown" });
const moved = input.attrs["aria-activedescendant"];
await input.dispatch("keydown", { key: "ArrowUp" });
await input.dispatch("keydown", { key: "Enter" });
const closed = layer.children.length;
await openCommandPalette(handlers);
const reopened = layer.children.length;
await openCommandPalette(handlers);                               // the key again: closes it
console.log(JSON.stringify({ first, memo, attrs, moved, ran, closed, reopened, toggled: layer.children.length,
  style: head.children.map((n) => n.attrs.href), memory: byId["open-memory"].clicked,
  status: walk(layer).find((n) => n.className === "palette-status")?.textContent ?? "closed" }));
""")
    assert out["first"][:2] == ["ChatBudgetPinned", "ChatNew chatOpen now"]              # an empty box: chats, pages, actions
    assert any(row.startswith("PageMemory") for row in out["first"]) and any("Print this page" in row for row in out["first"])
    assert out["memo"][:2] == ["PageMemory", "CommandMemory/memory · Memory panel"]       # a tie: the sources' order
    assert out["attrs"] == {"role": "combobox", "controls": "command-palette-list", "listId": "command-palette-list",
                            "listRole": "listbox", "active": "palette-option-0"}
    assert out["moved"] == "palette-option-1"
    assert out["closed"] == 0 and out["reopened"] == 1 and out["toggled"] == 0
    assert out["style"] == ["css/command_palette.css"]
    assert out["memory"] == 1 and out["ran"] == []                 # Enter clicked the More entry, the palette closed


@needs_node
def test_ctrl_p_is_a_rebindable_shortcut_that_does_nothing_until_the_palette_registers():
    out = run_node("""
const kb = await import("__JS__/state/keybindings.js");
const before = kb.lazyAction("palette")();
let opened = 0;
kb.registerAction("palette", () => { opened += 1; return true; });
const handled = kb.lazyAction("palette")();
const bindings = kb.effectiveBindings({});
console.log(JSON.stringify({ before, handled, opened, keys: bindings.palette, conflicts: kb.findConflicts(bindings),
  matches: kb.eventMatches({ key: "p", metaKey: true, ctrlKey: false, altKey: false, shiftKey: false }, bindings.palette),
  rebound: kb.rebind({}, "palette", "Ctrl+Shift+P").overrides, help: kb.shortcutRows({}).some((row) => row.id === "palette") }));
""")
    assert out["before"] is False and out["handled"] is True and out["opened"] == 1      # the browser keeps Ctrl+P until then
    assert out["keys"] == "Ctrl+P" and out["conflicts"] == [] and out["matches"] is True  # Cmd+P on a Mac
    assert out["rebound"] == {"palette": "Ctrl+Shift+P"} and out["help"] is True


@needs_node
def test_the_pinned_chats_reorder_and_the_move_is_saved_on_the_engine():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const order = await import("__JS__/components/sidebar_order.js");
const ids = ["a", "b", "c"];
const chats = [{ id: "a", pinned: true }, { id: "b", pinned: true }, { id: "c", pinned: true }, { id: "d", pinned: false }];
const list = new FakeNode("div"); const parent = new FakeNode("nav"); parent.append(list);
const calls = [];
const sidebar = { list, client: { request: async (path, options) => { calls.push([path, options.method, options.body]); return {}; } },
  reload: () => calls.push(["reload"]) };
appState.set({ conversations: chats, showArchived: false, search: "" });
const reorder = order.enableReorder(sidebar);
reorder.move("c", -1);
await tick();
const afterMove = appState.get("conversations").map((c) => c.id + (c.pinned ? "*" : ""));
reorder.move("c", -5);
await tick();
const live = walk(parent).find((n) => n.attrs.role === "status").textContent;
console.log(JSON.stringify({
  placeAt: [order.placeAt(ids, "c", "a", false), order.placeAt(ids, "a", "c", true), order.placeAt(ids, "d", "b", true),
    order.placeAt(ids, "b", null, false), order.placeAt(ids, "b", "b", true)],
  moveBy: [order.moveBy(ids, "a", 1), order.moveBy(ids, "a", -1), order.moveBy(ids, "c", -9)],
  applied: order.applyOrder(chats, ["d", "a"]).map((c) => c.id + (c.pinned ? "*" : "")),
  afterMove, calls, live, same: order.enableReorder(sidebar) === reorder }));
""")
    assert out["placeAt"] == [["c", "a", "b"], ["b", "c", "a"], ["a", "b", "d", "c"], ["b", "a", "c"], ["a", "b", "c"]]
    assert out["moveBy"] == [["b", "a", "c"], ["a", "b", "c"], ["c", "a", "b"]]
    assert out["applied"] == ["d*", "a*", "b*", "c*"]
    assert out["afterMove"] == ["a*", "c*", "b*", "d"]                        # at once, before the engine answers
    assert out["calls"] == [["/api/conversations/order", "PUT", {"ids": ["a", "c", "b"]}],
                            ["/api/conversations/order", "PUT", {"ids": ["c", "a", "b"]}]]
    assert out["live"] == "Moved to place 1 of 3" and out["same"] is True


def test_nothing_of_it_loads_at_start_up():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "command_palette" in name or "sidebar_order" in name]
    index = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "command_palette.css" not in index and "sidebar_order.css" not in index
    assert 'id="open-palette"' in index and index.index('id="open-palette"') < index.index('id="open-settings"')
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    for page in ("palette", "sidebar_order"):
        own = json.loads((ROOT / "interface" / "i18n" / "pages" / page / "it.json").read_text(encoding="utf-8"))
        assert own and not set(own) & set(start_up)
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    sidebar = (ROOT / "interface" / "js" / "components" / "sidebar.js").read_text(encoding="utf-8")
    assert 'import("./command_palette.js")' in shell and 'import("./sidebar_order.js")' in sidebar
