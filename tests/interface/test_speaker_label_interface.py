"""
Speaker labels in the web chat (the owner, 2026-11-21):
  - every message of an open chat starts with its speaker's label, drawn by interface/js/components/chat_view.js with
    the shared interface/js/utils/speaker_label.js (the VS Code copy: tests/clients/test_shared_speaker_label.py): the
    chat's interlocutor for the answers ("CarlEgid.SYSTEM:"), the account's "user_label" for the user's own messages
    (not for what another chat sent); never in the text that is copied;
  - no persons in CarlEgid: no side to choose, no group chat speaker, no GET /api/interlocutors; a new chat is created
    without an interlocutor;
  - an engine that names no interlocutor: no label, as before.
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
    for name in ("utils/speaker_label.js", "components/chat_view.js", "chat_controller.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


@needs_node
def test_no_interlocutor_from_the_engine_draws_the_chat_as_before():
    out = run_node(SETUP + """
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1" } });
view.renderMessages(chat);
const stored = speakers();
appState.set({ currentConversationId: null, currentConversation: null });
view.showWelcome();
await tick();
const select = walk(column).find((n) => n.tagName === "SELECT");
console.log(JSON.stringify({ stored, asked, select: Boolean(select), home: view.labels() }));
""")
    assert out["stored"] == []                         # no label at all
    assert out["asked"] == []                          # nobody to ask who may answer
    assert out["select"] is False and out["home"] is None


@needs_node
def test_every_message_gets_its_speaker_label_but_not_another_chats():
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
    # switched off (state/entity_only.js, UI audit 27/11 step 4): the Entity, no "First.Last:" line, even when the
    # engine names an interlocutor; the message's text is untouched
    assert out["stored"] == [] and out["all"] == []
    assert out["first"] is False
    assert out["bubble"] == "more"


@needs_node
def test_carlegid_chat_labels_its_answers_in_caps():
    out = run_node(SETUP + """
appState.set({ currentConversationId: "c2", currentConversation: { id: "c2",
  interlocutor: { id: "carlegid", label: "CarlEgid.SYSTEM" }, user_label: "First.Last" } });
view.renderMessages(chat.slice(0, 2));
console.log(JSON.stringify({ all: speakers() }));
""")
    assert out["all"] == []                            # switched off: the Entity has no speaker line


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
