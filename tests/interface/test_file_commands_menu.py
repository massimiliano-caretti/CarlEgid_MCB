"""
The chat's skills and file commands in the "/" menu of the web composer (interface/js/components/file_commands.js,
slash_menu.js), driven in node with the fake DOM of test_slash_menu.py:
  - the list of GET /api/conversations/{id}/commands goes to appState "chatCommands" (an error = an empty list);
  - a listed name already taken by a built-in or a saved prompt is left out; the others show their description and
    their argument hint, and Enter sends "/name arguments" as a normal message (the engine runs it);
  - namespaced names ("/frontend:test") and "_" are parsed as command names, a path is still not a command.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

NODE_SCRIPT = FAKE_DOM + """
const { SlashMenu, parseSlashInput } = await import("__JS__/components/slash_menu.js");
const { fileCommandEntries, refreshChatCommands } = await import("__JS__/components/file_commands.js");
const { appState } = await import("__JS__/state/app_state.js");
const results = {};
results.parse = ["/frontend:test unit", "/pdf_merge", "/home/me/file"].map((value) => parseSlashInput(value));

const asked = [];
const client = { chatCommands: (id) => { asked.push(id); return Promise.resolve({ commands: [
  { name: "frontend:test", kind: "command", description: "Run the frontend tests", argument_hint: "[pattern]" },
  { name: "help", kind: "command", description: "A file command named like a built-in" },
  { name: "release-notes", kind: "skill", description: "" }], warnings: [] }); } };
await refreshChatCommands(client, "c1");
results.stored = appState.get("chatCommands").map((item) => item.name);
const failing = { chatCommands: () => Promise.reject(new Error("403")) };
await refreshChatCommands(failing, "c2");
results.afterError = appState.get("chatCommands");
await refreshChatCommands(client, "c1");

const sent = [];
const entries = fileCommandEntries(appState.get("chatCommands"), ["help", "new"], (text) => sent.push(text));
results.entries = entries.map((entry) => [entry.id, entry.description, entry.argument]);

const textarea = new FakeNode("textarea"); textarea.value = "";
const container = new FakeNode("div");
const menu = new SlashMenu({ textarea, container, commands: () => entries, onRun: () => {} });
const type = (value) => { textarea.value = value; menu.refresh(); };
const shown = () => byClass(menu.root, "slash-item").map((n) => n.children[0].textContent);
type("/fro");
results.filtered = shown();
menu.handleKeydown(key("Enter"));
results.box = textarea.value;
type("/frontend:test unit");
results.hint = byClass(menu.root, "slash-hint").length;
menu.handleKeydown(key("Enter"));
type("/release-notes");
menu.handleKeydown(key("Enter"));
menu.handleKeydown(key("Enter"));
results.sent = sent;
results.asked = asked;
console.log(JSON.stringify(results));
"""


@needs_node
def test_file_commands_join_the_menu_and_send_the_message():
    out = run_node(NODE_SCRIPT)
    assert out["parse"] == [{"name": "frontend:test", "argument": "unit"}, {"name": "pdf_merge", "argument": None}, None]
    assert out["stored"] == ["frontend:test", "help", "release-notes"] and out["afterError"] == []
    assert out["entries"] == [["frontend:test", "Run the frontend tests", "[pattern]"],
                              ["release-notes", "Skill of the project", "Arguments (optional)"]]   # /help stays built-in
    assert out["filtered"] == ["/frontend:test"] and out["box"] == "/frontend:test "
    assert out["hint"] == 1
    assert out["sent"] == ["/frontend:test unit", "/release-notes"]
    assert out["asked"] == ["c1", "c1"]
