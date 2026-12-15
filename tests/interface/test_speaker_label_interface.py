"""
No speaker line in the web chat (UI-26, the owner 2026-12-15: the persons code deleted; in CarlEgid there is only the
Entity): interface/js/components/chat_view.js draws no "First.Last:" / "CarlEgid.SYSTEM:" label above a message, even
when an older or imported chat names an interlocutor; the message text is untouched; no side to choose, no group chat
speaker, no GET /api/interlocutors; a new chat is created without an interlocutor. (The VS Code chat keeps its own
label for such a chat: tests/clients/test_shared_speaker_label.py.)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

SETUP = """
FakeNode.prototype.insertBefore = function (node, ref) {
  const child = this._adopt(node);
  const index = ref ? this.children.indexOf(ref) : -1;
  if (index < 0) this.children.push(child); else this.children.splice(index, 0, child);
  return node;
};
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
mount("chat-scroll"); mount("chat-column"); mount("home-starters");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ projects: [], profiles: [], preferences: {}, user: { username: "First.Last", display_name: "First" } });
const { ChatView } = await import("__JS__/components/chat_view.js");
const noop = () => {};
let reply = async () => { throw new Error("404"); };
const asked = [];
const client = { withToken: (u) => u, variants: async () => null, request: (path) => { asked.push(path); return reply(); } };
const view = new ChatView({ client, onOpenCanvas: noop, onOpenPreview: noop, onImageClick: noop, onRegenerate: noop,
  onSpeak: noop }, { onSuggestion: noop, onEditMessage: noop });
const column = document.getElementById("chat-column");
const speakers = () => walk(column).filter((n) => n.classList.contains("turn-speaker")).map((n) => n.textContent);
const chat = [
  { id: "u1", role: "user", content: "hello" },
  { id: "a1", role: "assistant", content: "hi" },
  { id: "u2", role: "user", content: "[Message from another CarlEgid chat]\\nnews", attachments: [{ kind: "chat_message", from_title: "x" }] },
  { id: "a2", role: "assistant", content: "and me" },
];
"""


@needs_node
def test_javascript_syntax():
    for name in ("components/chat_view.js", "chat_controller.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


@needs_node
def test_no_interlocutor_draws_no_label_and_asks_nothing():
    out = run_node(SETUP + """
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1" } });
view.renderMessages(chat);
const stored = speakers();
appState.set({ currentConversationId: null, currentConversation: null });
view.showWelcome();
await tick();
const select = walk(column).find((n) => n.tagName === "SELECT");
console.log(JSON.stringify({ stored, asked, select: Boolean(select) }));
""")
    assert out["stored"] == []                         # no label at all
    assert out["asked"] == []                          # nobody to ask who may answer
    assert out["select"] is False


@needs_node
def test_no_speaker_line_even_when_the_chat_names_an_interlocutor():
    out = run_node(SETUP + """
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1",
  interlocutor: { id: "carlegid", label: "CarlEgid.SYSTEM" }, user_label: "First.Last" } });
view.renderMessages(chat);
const stored = speakers();
const firstUser = column.children.find((n) => n.classList.contains("turn-user"));
const first = firstUser.children[0];
const live = view.appendUserTurn({ content: "more" });
view.appendAssistantTurn();
console.log(JSON.stringify({ stored, first: first.classList.contains("turn-speaker"), all: speakers(),
  bubble: walk(live.root).find((n) => n.classList.contains("user-bubble")).textContent }));
""")
    # the Entity: no "First.Last:" line, even when the chat names an interlocutor; the message's text is untouched
    assert out["stored"] == [] and out["all"] == []
    assert out["first"] is False
    assert out["bubble"] == "more"


@needs_node
def test_carlegid_answers_carry_no_speaker_line():
    out = run_node(SETUP + """
appState.set({ currentConversationId: "c2", currentConversation: { id: "c2",
  interlocutor: { id: "carlegid", label: "CarlEgid.SYSTEM" }, user_label: "First.Last" } });
view.renderMessages(chat.slice(0, 2));
console.log(JSON.stringify({ all: speakers() }));
""")
    assert out["all"] == []                            # the Entity has no speaker line


@needs_node
def test_the_creation_never_sends_an_interlocutor():
    out = run_node("""
const { EngineClient } = await import("__JS__/api/engine_client.js");
const client = new EngineClient("http://engine");
const bodies = [];
client.request = async (path, options) => { bodies.push(options.body); return { id: "c" }; };
await client.createConversation("m");
await client.createConversation("m", { interlocutor: "person:p1" });
console.log(JSON.stringify(bodies.map((body) => body.interlocutor ?? null)));
""")
    assert out == [None, None]
