"""
The /archive and /search descriptions name the user's own shortcuts (state/keybindings.js), not fixed keys:

  - with no override they show the default combinations (Ctrl+K, Ctrl+F);
  - after a rebind in the preferences the menu row, the menu heading and "/help" show the new combination at once;
  - the translation is one template with a {keys} placeholder (no fixed keys left in the descriptions).
"""

from __future__ import annotations

import pytest

from tests.interface.test_slash_menu import FAKE_DOM, JS, PROJECT_ROOT, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.window = { matchMedia: () => ({ matches: false }), open() {},
  marked: { setOptions() {}, parse: (text) => text },
  DOMPurify: () => ({ addHook() {}, sanitize: (html) => html }) };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = {};
const { SlashMenu, describeCommand } = await import("__JS__/components/slash_menu.js");
const { appState } = await import("__JS__/state/app_state.js");
const { slashCommands, userKeys } = await import("__JS__/components/slash_commands.js");
const results = {};
const context = { controller: {}, composer: {}, modelSelector: { isInstalled: () => false },
  panels: { archive: { open() {} }, search: { open() {} } }, chatModels: () => [], templates: [], client: {}, projectsBar: null };
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1", title: "Budget" }, messages: [],
  config: { access: { owner: true } }, busy: false });
const describe = (id) => describeCommand(slashCommands(context).find((c) => c.id === id));
const preferences = appState.get("preferences");
appState.set({ preferences: { ...preferences, keybindings: {} } });
results.defaults = [describe("archive"), describe("search")];
appState.set({ preferences: { ...preferences, keybindings: { archive: "Ctrl+Alt+A", search: "Alt+F3" } } });
results.custom = [describe("archive"), describe("search")];
results.keys = userKeys("archive");
const textarea = new FakeNode("textarea"); textarea.value = "";
const container = new FakeNode("div");
const menu = new SlashMenu({ textarea, container, commands: () => slashCommands(context) });
textarea.value = "/arch"; menu.refresh();
results.menuText = menu.root.textContent;
results.plain = describeCommand({ description: "Plain {keys}" });
console.log(JSON.stringify(results));
"""


@needs_node
def test_descriptions_follow_the_users_shortcuts():
    out = run_node(SCRIPT)
    assert out["defaults"] == ["Chat archive: every chat, with search (Ctrl+K)", "Search the words of this chat (Ctrl+F)"]
    assert out["custom"] == ["Chat archive: every chat, with search (Ctrl+Alt+A)",
                             "Search the words of this chat (Alt+F3)"]
    assert out["keys"] == {"keys": "Ctrl+Alt+A"}
    assert "Ctrl+Alt+A" in out["menuText"] and "Ctrl+K" not in out["menuText"]
    assert out["plain"] == "Plain {keys}"                  # a command without parameters is shown as it is


@pytest.mark.parametrize("path", ["components/slash_commands.js"])
def test_no_fixed_keys_left_in_the_descriptions(path):
    source = (JS / path).read_text(encoding="utf-8")
    assert "with search (Ctrl+K)" not in source and "this chat (Ctrl+F)" not in source
    assert 'mark("Chat archive: every chat, with search ({keys})")' in source
    assert 'mark("Search the words of this chat ({keys})")' in source
    assert PROJECT_ROOT.is_dir()
