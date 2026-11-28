/**
 * "CarlEgid: Draft CarlEgid.md" (/init in the chat panel): a draft CarlEgid.md of the workspace folder, read from the
 * project by the engine (commands, layout, conventions, critical modules). Nothing is written before the user sees
 * the diff and chooses "Write it": the engine keeps the draft as a proposal, written by POST /api/proposals/{id}/confirm
 * (which refuses when CarlEgid.md changed meanwhile). An existing CarlEgid.md is never replaced: only the sections it
 * lacks are added.
 *
 * Engine: POST /api/projects/init (capability "init"), owner only.
 */

"use strict";

const vscode = require("vscode");

async function initProject(app) {
  const t = app.t;
  const root = app.workspaceFolder();
  if (!root) {
    vscode.window.showWarningMessage(t("Open a folder first: /init drafts the CarlEgid.md of a project."));
    return null;
  }
  if (!(await app.client.has("init"))) {
    vscode.window.showWarningMessage(t("This CarlEgid engine cannot draft CarlEgid.md: update CarlEgid."));
    return null;
  }
  let result;
  try {
    result = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: t("CarlEgid is reading the project…"), cancellable: false },
      () => app.client.request("/api/projects/init", { method: "POST", body: { conversation_id: app.conversationId, path: root } }),
    );
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return null;
  }
  result = result || {};                                       // an engine answering 204: no draft
  const proposal = result.proposal;
  if (!proposal) {
    vscode.window.showInformationMessage(t("CarlEgid.md already has every section /init would write: nothing to add."));
    return result;
  }
  const diff = await vscode.workspace.openTextDocument({ content: proposal.diff || "", language: "diff" });
  await vscode.window.showTextDocument(diff, { preview: true });
  const write = t("Write it");
  const choice = await vscode.window.showInformationMessage(
    result.exists ? t("Add the missing sections to CarlEgid.md? Your text stays as it is.")
      : t("Write this draft as CarlEgid.md?"),
    { modal: true }, write, t("Dismiss"));
  try {
    if (choice === write) {
      await app.client.request(`/api/proposals/${encodeURIComponent(proposal.id)}/confirm`, { method: "POST", body: {} });
      vscode.window.showInformationMessage(t("CarlEgid.md written: check it and correct it."));
    } else {
      await app.client.request(`/api/proposals/${encodeURIComponent(proposal.id)}/dismiss`, { method: "POST", body: {} });
    }
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
  }
  return { ...result, choice };
}

module.exports = { initProject };
