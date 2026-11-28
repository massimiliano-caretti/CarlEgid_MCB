/**
 * "CarlEgid: Review my diff": the uncommitted changes of the workspace (working tree against HEAD, new files
 * included) reviewed by CarlEgid's independent reviewer, outside a chat turn. The findings go to the Problems
 * panel ("CarlEgid") and a summary is shown; nothing is changed in the files.
 *
 * Engine: POST /api/editor/review-diff (capability "review_diff"); the review uses the chat's model when the
 * workspace has a CarlEgid chat, else the default one.
 */

"use strict";

const vscode = require("vscode");

async function reviewDiff(app, problems) {
  const t = app.t;
  const root = app.workspaceFolder();
  if (!root) {
    vscode.window.showWarningMessage(t("Open a folder first: the review needs a git repository."));
    return null;
  }
  if (!(await app.client.has("review_diff"))) {
    vscode.window.showWarningMessage(t("This CarlEgid engine does not offer the review on demand: update CarlEgid."));
    return null;
  }
  let result;
  try {
    result = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: t("CarlEgid is reviewing your changes…"), cancellable: false },
      () => app.client.request("/api/editor/review-diff", { method: "POST", body: { conversation_id: app.conversationId, path: root } }),
    );
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return null;
  }
  result = result || {};                                       // an engine answering 204: nothing reviewed
  const findings = result.findings || [];
  if (!result.ran) {
    vscode.window.showInformationMessage(result.summary || result.error || t("No uncommitted changes to review."));
    return result;
  }
  problems.show(result.diagnostics || []);
  if (!findings.length) {
    vscode.window.showInformationMessage(t("CarlEgid found nothing to report in your changes ({model}, {seconds} s).",
      { model: result.model || "?", seconds: result.seconds ?? "?" }));
  } else {
    const choice = await vscode.window.showInformationMessage(
      t("CarlEgid found {count} things to look at in your changes: see the Problems panel.", { count: findings.length }),
      t("Open Problems"));
    if (choice) await vscode.commands.executeCommand("workbench.actions.view.problems");
  }
  return result;
}

module.exports = { reviewDiff };
