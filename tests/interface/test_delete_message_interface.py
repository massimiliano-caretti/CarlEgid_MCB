"""
The bin under every message of the web chat (the owner, 2026-11-16): interface/js/components/turn_views.js draws it
under the user's messages and under the answers (the person or plain CarlEgid), never under a queued message; the
click goes to ChatController.deleteMessage (interface/js/chat_message_actions.js, copied onto ChatController), which asks for confirmation first, then
calls DELETE /api/conversations/{id}/messages/{message} and draws the chat again. Cancelled or while a turn runs:
nothing is deleted.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402


@needs_node
def test_javascript_syntax():
    for name in ("components/turn_views.js", "components/chat_view.js", "chat_controller.js", "chat_message_actions.js", "main.js", "api/engine_client.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


SCRIPT = """
const { appState } = await import("__JS__/state/app_state.js");
const { AssistantTurnView, UserTurnView } = await import("__JS__/components/turn_views.js");
const { ChatController } = await import("__JS__/chat_controller.js");
appState.set({ busy: false, currentConversationId: "c1", currentConversation: { id: "c1" } });
const deletes = [];
const bins = (root) => walk(root).filter((n) => n.tagName === "BUTTON" && n.getAttribute("aria-label") === "Delete this message");
const user = new UserTurnView({ id: "u1", role: "user", content: "hello" }, { onDelete: (id, role) => deletes.push([id, role]) });
const queued = new UserTurnView({ content: "later" }, { onDelete: () => deletes.push("queued"), pending: true,
  queued: { onSendNow() {}, onWithdraw() {} } });
const answer = new AssistantTurnView({ onDelete: (id, role) => deletes.push([id, role]), onSpeak() {}, onRegenerate() {} });
answer.setMessageMeta({ id: "a2" });
answer.showActions({ canRegenerate: true });
const unsaved = new AssistantTurnView({ onDelete: () => deletes.push("unsaved"), onSpeak() {} });
unsaved.showActions({ canRegenerate: false });
bins(user.root)[0].click();
bins(answer.root)[0].click();
const counts = { user: bins(user.root).length, queued: bins(queued.root).length, answer: bins(answer.root).length,
  unsaved: bins(unsaved.root).length };

// The controller: confirmation first, then the endpoint and the redraw
const calls = [];
const fake = { client: { deleteMessage: async (c, m) => calls.push(["delete", c, m]) },
  reloadConversation: async (c) => calls.push(["reload", c]) };
const layer = document.getElementById("dialog-layer");
const dialogText = () => layer.textContent;
const press = (label) => buttonWithText(layer, label).click();

let pending = ChatController.prototype.deleteMessage.call(fake, "u1", "user");
await tick();
const askedUser = dialogText();
press("Cancel");
await pending;
const afterCancel = calls.length;

pending = ChatController.prototype.deleteMessage.call(fake, "a2", "assistant");
await tick();
const askedAnswer = dialogText();
press("Delete");
await pending;

appState.set({ busy: true });
await ChatController.prototype.deleteMessage.call(fake, "u1", "user");
const dialogWhileBusy = dialogText();
console.log(JSON.stringify({ deletes, counts, askedUser, askedAnswer, afterCancel, calls, dialogWhileBusy }));
"""


@needs_node
def test_bin_on_user_and_assistant_turns_confirms_then_deletes():
    result = run_node(SCRIPT)
    assert result["counts"] == {"user": 1, "queued": 0, "answer": 1, "unsaved": 0}
    assert result["deletes"] == [["u1", "user"], ["a2", "assistant"]]
    assert "Delete this message?" in result["askedUser"] and "Only this message is deleted" in result["askedUser"]
    assert result["afterCancel"] == 0                                       # cancelled: nothing asked of the engine
    assert "The whole answer is deleted" in result["askedAnswer"]
    assert result["calls"] == [["delete", "c1", "a2"], ["reload", "c1"]]
    assert result["dialogWhileBusy"] == ""                                  # a turn runs: no dialog, no request
