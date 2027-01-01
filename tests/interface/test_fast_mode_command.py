"""
"/fast" (components/slash_commands.js toggleFastMode), node with a fake DOM: it switches the chat's fast mode on
the same model (PATCH fast_mode), keeps the chat shown up to date and says which mode is on; the "/fast" entry is
listed (with its description) only with an open chat, and the effort command is unchanged.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" },
  open() {}, marked: { setOptions() {}, parse: (text) => text }, DOMPurify: () => ({ addHook() {}, sanitize: (html) => html }) };
FakeNode.prototype.remove = function remove() {};
const toastLayer = new FakeNode("div");
Object.assign(document, { addEventListener() {}, getElementById: (id) => (id === "toast-layer" ? toastLayer : null) });
delete globalThis.navigator;
globalThis.navigator = {};
const { appState } = await import("__JS__/state/app_state.js");
const { slashCommands, toggleFastMode } = await import("__JS__/components/slash_commands.js");
const r = {};
const patches = [];
const client = { updateConversation: async (id, fields) => { patches.push([id, fields]); return { id, fast_mode: fields.fast_mode }; } };
const context = { controller: { client }, composer: {}, modelSelector: { isInstalled: () => false }, panels: {}, templates: [],
  chatModels: () => [], client: {}, projectsBar: null };
appState.set({ messages: [], config: { access: { owner: true } }, busy: false });
const ids = () => slashCommands(context).filter((c) => !c.available || c.available()).map((c) => c.id);
r.withoutChat = ids().includes("fast");
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1", fast_mode: false } });
r.withChat = ids().includes("fast");
r.effort = ids().includes("effort");
await toggleFastMode(client);
r.on = appState.get("currentConversation").fast_mode;
await toggleFastMode(client);
r.off = appState.get("currentConversation").fast_mode;
r.patches = patches;
r.toasts = toastLayer.children.map((n) => n.textContent);
console.log(JSON.stringify(r));
"""


@needs_node
def test_fast_command_toggles_the_chat_switch():
    out = run_node(SCRIPT)
    assert out["withoutChat"] is False and out["withChat"] is True and out["effort"] is True
    assert out["patches"] == [["c1", {"fast_mode": True}], ["c1", {"fast_mode": False}]]
    assert out["on"] is True and out["off"] is False
    assert any("same model" in toast for toast in out["toasts"]) and any("off" in toast for toast in out["toasts"])
