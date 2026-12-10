/**
 * "CarlEgid: Show a project run by several agents" (PC-8.13): a project of the agents board in a VS Code tab, from
 * the same JSON as the web board and `carlegid project show` (GET /api/projects/agents/{id} and .../patch): status,
 * outcome, base, the integration checks, the delivery (whether the checks still hold, the files changed since, the
 * checks to run again, a part applied, the restore point: lib/delivery_view.js), the files with their hunks.
 *
 *   open-file / open-diff    the file of the project's folder; the file's hunks as a diff in an untitled tab
 *   apply                    the whole patch after a modal confirmation (an unverified one says so first)
 *   apply-hunks              only the ticked hunks: anything less than every hunk of a verified patch is applied
 *                            as unverified, and the confirmation says so ({confirm, unverified, hunks})
 *   recheck                  the integration checks again (POST .../checks)
 *   undo                     the applied patch undone from its restore point (POST .../undo) after a confirmation
 *   board / refresh          the web agents board; the view read again
 *
 * Nothing is written without a click and a modal answer; the engine's routes keep their own checks (owner, the
 * caller's projects only, a patch not verified only with unverified: true).
 */

"use strict";

const crypto = require("crypto");
const path = require("path");
const vscode = require("vscode");
const { projectHtml, hunkLines } = require("../lib/delivery_view");

const ROUTE = "/api/projects/agents";

// A click on [data-action] posts its data attributes, with the ticked hunks of the page ({path: [ids]}, chosen, total)
const PAGE_SCRIPT = `const vscode = acquireVsCodeApi();
document.body.addEventListener("click", (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  event.preventDefault();
  const boxes = [...document.querySelectorAll("input[data-hunk]")];
  const hunks = {};
  for (const box of boxes.filter((item) => item.checked)) {
    (hunks[box.dataset.path] = hunks[box.dataset.path] || []).push(box.dataset.hunk);
  }
  vscode.postMessage({ ...target.dataset, type: target.dataset.action, hunks,
    chosen: boxes.filter((item) => item.checked).length, total: boxes.length });
});`;

/** The diff of one file of the patch, from its hunks. */
function fileDiff(file) {
  const heads = (file.hunks || []).map((hunk) => `@@ -${hunk.old_start},${hunk.old_lines}`
    + ` +${hunk.new_start},${hunk.new_lines} @@\n${hunkLines(hunk)}`);
  return [`--- a/${file.path}`, `+++ b/${file.path}`, ...heads].join("\n") + "\n";
}

async function confirm(t, question, label) {
  return (await vscode.window.showWarningMessage(question, { modal: true }, label)) === label;
}

/**
 * One message of the page. state: {id, view, patch, reload()}.
 * @returns {Promise<string>} what was done ("" for nothing)
 */
async function handleProjectMessage(app, state, message) {
  const t = app.t;
  const base = `${ROUTE}/${state.id}`;
  const view = state.view || {};
  const integration = view.integration || {};
  const files = (state.patch && state.patch.files) || [];
  const post = (action, body = {}) => app.client.request(`${base}/${action}`, { method: "POST", body });
  switch (message && message.type) {
    case "open-file": {
      if (!view.folder || !message.path) return "";
      await vscode.window.showTextDocument(vscode.Uri.file(path.join(view.folder, String(message.path))));
      return "open-file";
    }
    case "open-diff": {
      const file = files.find((item) => item.path === message.path);
      if (!file) return "";
      const document = await vscode.workspace.openTextDocument({ content: fileDiff(file), language: "diff" });
      await vscode.window.showTextDocument(document, { preview: true });
      return "open-diff";
    }
    case "apply":
    case "apply-hunks": {
      const verified = (integration.checks || {}).state === "verified";
      const partial = message.type === "apply-hunks" && Number(message.chosen) < Number(message.total);
      if (message.type === "apply-hunks" && !Number(message.chosen)) {
        vscode.window.showWarningMessage(t("No hunk chosen: nothing to apply"));
        return "";
      }
      const unverified = partial || !verified;
      const chosen = message.type === "apply" ? message.total : message.chosen;
      const where = t("{chosen} of {total} hunks will be written into {folder}, with a restore point first",
        { chosen, total: message.total, folder: view.folder || "" });
      const label = unverified ? t("Apply unverified") : t("Apply");
      const why = partial ? t("The checks ran on the whole patch, not on this part: you decide")
        : t("Nothing proved this combination works: you decide");
      if (!await confirm(t, unverified ? `${why}. ${where}` : where, label)) return "";
      const body = { confirm: true, unverified };
      if (message.type === "apply-hunks") body.hunks = message.hunks || {};
      const done = await post("apply", body);
      vscode.window.showInformationMessage(t("Written: {files}", { files: (done.written || []).join(", ") }));
      return "apply";
    }
    case "recheck":
      await post("checks");
      vscode.window.showInformationMessage(t("Checking: the project's tests run on exactly this combination"));
      return "recheck";
    case "undo": {
      const question = t("The files of the applied patch go back to restore point #{id}: {files}",
        { id: integration.checkpoint || "?", files: (integration.written || []).join(", ") });
      if (!await confirm(t, question, t("Undo"))) return "";
      const done = await post("undo", { confirm: true });
      vscode.window.showInformationMessage(t("Files restored: {count}", { count: (done.restored || []).length }));
      return "undo";
    }
    case "board":
      await vscode.env.openExternal(vscode.Uri.parse(app.interfaceUrl("/#/board")));
      return "board";
    case "refresh":
      return "refresh";
    default:
      return "";
  }
}

async function pickProject(app) {
  const t = app.t;
  const projects = ((await app.client.request(ROUTE)) || {}).projects || [];
  if (!projects.length) {
    vscode.window.showInformationMessage(
      t("No project yet: create one with carlegid project new or on the agents board."));
    return "";
  }
  const items = projects.map((item) => ({ label: item.title, id: item.id,
    description: [item.status, (item.outcome || {}).label].filter(Boolean).join(" · ") }));
  const picked = await vscode.window.showQuickPick(items, { placeHolder: t("The project to show") });
  return picked ? picked.id : "";
}

/** The project tab (projectId: one already known, e.g. from a link; else a pick among the user's projects). */
async function openProjectView(app, projectId = "") {
  const t = app.t;
  let id = projectId;
  try {
    id = id || await pickProject(app);
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return null;
  }
  if (!id) return null;
  const panel = vscode.window.createWebviewPanel("carlegid.project", t("CarlEgid project"), vscode.ViewColumn.Active,
    { enableScripts: true, localResourceRoots: [vscode.Uri.joinPath(app.context.extensionUri, "media")] });
  const state = { id, view: null, patch: null };
  const css = panel.webview.asWebviewUri(vscode.Uri.joinPath(app.context.extensionUri, "media", "chat.css"));
  state.reload = async () => {
    state.view = await app.client.request(`${ROUTE}/${id}`);
    state.patch = await app.client.request(`${ROUTE}/${id}/patch`);
    const code = crypto.randomBytes(16).toString("hex");
    panel.webview.html = `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src ${panel.webview.cspSource}; script-src 'nonce-${code}'">
<link rel="stylesheet" href="${css}"></head><body class="run-page project-page">
${projectHtml(state.view || {}, (state.patch && state.patch.files) || [], t)}
<script nonce="${code}">${PAGE_SCRIPT}</script></body></html>`;
  };
  try {
    await state.reload();
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
  }
  panel.webview.onDidReceiveMessage(async (message) => {
    try {
      const done = await handleProjectMessage(app, state, message);
      if (["apply", "recheck", "undo", "refresh"].includes(done)) await state.reload();
    } catch (error) {
      vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    }
  });
  return state;
}

module.exports = { openProjectView, handleProjectMessage, fileDiff, PAGE_SCRIPT };
