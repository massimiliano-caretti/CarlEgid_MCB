/**
 * "/compact" in the chat panel: the chat's main model summarises the conversation now (engine:
 * POST /api/conversations/{id}/compact, capability "compact"). The engine's notice is shown as a notification and
 * the summary opens in a read-only Markdown tab; no message of the chat is changed (they all stay in the history).
 * When the model writes no summary the notice says that nothing was compacted.
 */

"use strict";

const vscode = require("vscode");

/** The engine's notice in the language of VS Code (its English template + parameters when the engine sent them). */
function noticeText(t, result) {
  return result.message_key ? t(result.message_key, result.message_params || {}) : String(result.message || "");
}

async function compactChat(app) {
  const t = app.t;
  if (!app.conversationId) {
    vscode.window.showInformationMessage(t("Nothing to compact yet: start a chat first."));
    return null;
  }
  if (!(await app.client.has("compact"))) {
    vscode.window.showWarningMessage(t("This CarlEgid engine does not offer /compact: update CarlEgid."));
    return null;
  }
  let result;
  try {
    result = (await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: t("Compacting the conversation…"), cancellable: false },
      () => app.client.request(`/api/conversations/${app.conversationId}/compact`, { method: "POST" }),
    )) || {};                                                  // an engine answering 204: nothing compacted
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return null;
  }
  const notice = noticeText(t, result);
  if (result.fallback) vscode.window.showWarningMessage(notice);
  else if (notice) vscode.window.showInformationMessage(notice);
  if (result.summary) {
    const content = `# ${t("Conversation summary")}\n\n> ${notice}\n\n${result.summary}\n`;
    const document = await vscode.workspace.openTextDocument({ language: "markdown", content });
    await vscode.window.showTextDocument(document, { preview: true });
  }
  return result;
}

module.exports = { compactChat, noticeText };
