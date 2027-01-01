/**
 * The extension's side of the learning cards of the chat (lib/question_cards.js, media/chat_cards.js): the webview
 * asks, this module calls the engine and answers with a message for the webview.
 *
 *   memoryUndo  Undo of "Learned: ...": a new rule is deleted, a rule merged into an existing one gets its previous
 *               text back (as the web interface's toast) -> {type: "memoryUndone", memory_id, ok, error?}
 *   proposal    the state of a proposal ("state"), or Save ("confirm") / Dismiss ("dismiss") then its state
 *               -> {type: "proposalState", id, proposal} (null: the proposal is gone)
 *
 * Pure module: the engine client (lib/engine_client.js), `post` and `t` are injected (tested with `node --test`).
 */

"use strict";

const PROPOSAL_ACTIONS = ["state", "confirm", "dismiss"];

// ---------------------------------------------------------------------------
// Undo of a learned rule
// ---------------------------------------------------------------------------

async function undoLearned(client, post, message) {
  const id = String(message.memory_id || "");
  if (!id) return;
  const path = `/api/memory/${encodeURIComponent(id)}`;
  const previous = message.previous && typeof message.previous === "object" ? message.previous : null;
  try {
    if (message.created || !previous) await client.request(path, { method: "DELETE" });
    else await client.request(path, { method: "PATCH", body: {
      description: previous.description, content: previous.content, type: previous.type || "feedback" } });
    post({ type: "memoryUndone", memory_id: id, ok: true });
  } catch (error) {
    post({ type: "memoryUndone", memory_id: id, ok: false, error: error.message });
  }
}

// ---------------------------------------------------------------------------
// Proposals: state, Save, Dismiss
// ---------------------------------------------------------------------------

async function proposal(client, post, t, message) {
  const id = String(message.id || "");
  const action = String(message.action || "");
  if (!id || !PROPOSAL_ACTIONS.includes(action)) return;
  const path = `/api/proposals/${encodeURIComponent(id)}`;
  if (action !== "state") {
    try {
      await client.request(`${path}/${action}`, { method: "POST", body: {} });
    } catch (error) {
      post({ type: "notice", level: "error", text: `${t("Error")}: ${error.message}` });
    }
  }
  try {
    post({ type: "proposalState", id, proposal: await client.request(path) });
  } catch (error) {
    // Gone (expired and cleaned, another user's): "no longer available"; the engine unreachable: the card stays
    if (error.status === 404) post({ type: "proposalState", id, proposal: null });
  }
}

/** A message of the webview about the learning cards; any other message is left alone (undefined). */
function learningMessage(client, post, t, message) {
  if (message.type === "memoryUndo") return undoLearned(client, post, message);
  if (message.type === "proposal") return proposal(client, post, t, message);
  return undefined;
}

module.exports = { learningMessage, undoLearned, proposal };
