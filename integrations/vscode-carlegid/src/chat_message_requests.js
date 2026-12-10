/**
 * Requests about the chat made apart from a turn (part of ChatPanel, src/chat_panel.js): the bin under a stored
 * message, "/btw <question>", the Agents pill's block, "Turn off and go on" of the "Plan mode is on" card and the
 * "send now" / bin of a message still queued during a turn. Each takes the panel (its app, post and loadHistory).
 */

const vscode = require("vscode");

/**
 * The bin under a stored message: after a modal confirmation the engine deletes that question, or the whole answer
 * turn with its steps and earlier versions (DELETE /api/conversations/{id}/messages/{message}), never what follows.
 */
async function deleteMessage(panel, messageId, isUser) {
  const t = panel.app.t.bind(panel.app), conversationId = panel.app.conversationId;
  if (!messageId || !conversationId) return;
  if (panel.app.busy) {
    panel.post({ type: "notice", level: "warning", text: t("Wait for CarlEgid to finish answering") });
    return;
  }
  const detail = isUser ? t("Only this message is deleted: the answer and the rest of the chat stay.")
    : t("The whole answer is deleted, with its steps and earlier versions: the rest of the chat stays.");
  const yes = t("Delete");
  if (await vscode.window.showWarningMessage(t("Delete this message?"), { modal: true, detail }, yes) !== yes) return;
  try {
    await panel.app.client.request(`/api/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}`, { method: "DELETE" });
    await panel.loadHistory();
  } catch (error) {
    panel.post({ type: "notice", level: "error", text: error.message });
  }
}

/** "/btw <question>": answered apart by the engine (POST /api/chat/{id}/btw), nothing is added to the chat. */
async function askSideQuestion(panel, question) {
  const conversationId = panel.app.conversationId;
  if (!question || !conversationId) {
    panel.post({ type: "notice", level: "warning", text: panel.app.t("Write the question after /btw, in a chat with messages") });
    return;
  }
  try {
    const reply = await panel.app.client.request(`/api/chat/${conversationId}/btw`, { method: "POST", body: { question } });
    vscode.window.showInformationMessage(question, { modal: true, detail: String(reply.answer || panel.app.t("No answer")) });
  } catch (error) {
    panel.post({ type: "notice", level: "error", text: panel.app.t("Side question not answered: {error}", { error: error.message }) });
  }
}

/**
 * The Agents pill of the box (as the browser's agents_badge.js): its state (no "blocked" field) or a block / unblock of
 * the sub-agents for this user's turns (GET / PUT /api/system/agents-block). An engine without the route: allowed.
 */
/**
 * Agents-L's list with no agent at work (the owner, 2026-12-10, as the browser's): the agents ready to use, from
 * GET /api/agents (the open project's agents too); a refused read: an empty list.
 */
async function agentsAvailable(panel) {
  const id = panel.app.conversationId;
  const named = (agent) => ({ name: String(agent.label || agent.name || ""), description: String(agent.description || "") });
  try {
    const data = await panel.app.client.request(`/api/agents${id ? `?conversation_id=${encodeURIComponent(id)}` : ""}`);
    panel.post({ type: "agentsAvailable", builtIn: (data.built_in || []).map(String),
      custom: (data.agents || []).map((agent) => ({ name: String(agent.name || ""), description: String(agent.description || "") })),
      domain: (data.domain_agents || []).map(named) });
  } catch (_) {
    panel.post({ type: "agentsAvailable", builtIn: [], custom: [], domain: [], failed: true });
  }
}

async function agentsBlock(panel, message) {
  const client = panel.app.client, route = "/api/system/agents-block";
  try {
    const state = typeof message.blocked === "boolean"
      ? await client.request(route, { method: "PUT", body: { blocked: message.blocked } }) : await client.request(route);
    panel.post({ type: "agentsBlockState", state: { blocked: Boolean(state && state.blocked) } });
  } catch (error) {
    // A refused switch keeps the pill's real state (read again); a refused read: allowed, as an older engine
    const asked = typeof message.blocked === "boolean";
    const state = asked ? await client.request(route).catch(() => null) : null;
    panel.post({ type: "agentsBlockState", state: state && { blocked: Boolean(state.blocked) },
      ...(asked ? { text: String(error.message || error), level: "warning" } : {}) });
  }
}

/**
 * "Turn off and go on" (the card shown when the chat's plan mode refused a change): the plan turn is stopped, the chat
 * switches to `mode` (accept_edits | ask: the engine remembers it) and a new turn takes the request up again.
 */
async function exitPlanMode(panel, mode) {
  await panel.app.setPermissionMode(mode === "accept_edits" ? "accept_edits" : "ask");
  if (panel.app.busy) await panel.app.stop();
  return panel.app.send(panel.app.t("Plan mode is off now: you can make the changes. Go on with my request from where you stopped."),
    { queue: true });
}

/**
 * The trash button of the history menu: a modal confirmation, then DELETE /api/conversations/{id} keeping what is
 * attached to the chat (its worktree and recordings stay on the disk); the open chat deleted = a new empty one.
 */
async function deleteConversation(panel, message) {
  const id = String(message.id || "");
  if (!id) return undefined;
  const current = id === panel.app.conversationId;
  if (current && panel.app.busy) {
    panel.post({ type: "notice", level: "warning", text: panel.app.t("Wait for CarlEgid to finish answering") });
    return undefined;
  }
  const title = String(message.title || "") || panel.app.t("New chat");
  const choice = await vscode.window.showWarningMessage(
    panel.app.t("Delete the chat \"{title}\"? Its messages cannot be recovered.", { title }), { modal: true },
    panel.app.t("Delete"));
  if (choice !== panel.app.t("Delete")) return undefined;
  try {
    await panel.app.client.request(`/api/conversations/${encodeURIComponent(id)}?worktree=keep&recordings=keep`, { method: "DELETE" });
  } catch (error) {
    panel.post({ type: "notice", level: "error", text: panel.app.t("Chat not deleted: {error}", { error: error.message }) });
    return undefined;
  }
  if (current) await panel.app.setConversation(null);
  panel.post({ type: "notice", level: "info", text: panel.app.t("Chat deleted") });
  const items = await panel.conversations();
  panel.post({ type: "conversations", items: message.bookmarks ? items.filter((item) => item.pinned) : items,
    bookmarks: Boolean(message.bookmarks), current: panel.app.conversationId });
  return undefined;
}

/**
 * A message written while CarlEgid works waits in the engine's queue: its bin takes it back; "send now" (the bolt, as
 * in the browser's queued_messages.js) takes it back, stops the answer in progress and sends it as the next turn at
 * once. Once a safe point read it, it is part of the answer: nothing to take back.
 */
async function queuedMessage(panel, message) {
  const app = panel.app, t = app.t.bind(app), id = String(message.id || "");
  const entry = await app.withdrawInterjection(id);
  if (!entry) {
    panel.post({ type: "queuedState", id, state: "read" });
    panel.post({ type: "notice", level: "info", text: t("Already read: the message is part of the answer in progress") });
    return undefined;
  }
  panel.post({ type: "queuedState", id, state: "withdrawn" });
  if (message.action !== "sendNow") {
    panel.post({ type: "notice", level: "info", text: t("Queued message deleted") });
    return undefined;
  }
  await app.stop();
  await app.whenIdle();
  // Another chat was opened meanwhile: the message belongs to the chat it was written in, never to this one
  if (app.conversationId !== entry.conversationId) return panel.post({ type: "focusInput", text: entry.text });
  return app.send(entry.text);
}

module.exports = { agentsAvailable, agentsBlock, askSideQuestion, deleteConversation, deleteMessage, exitPlanMode, queuedMessage };
