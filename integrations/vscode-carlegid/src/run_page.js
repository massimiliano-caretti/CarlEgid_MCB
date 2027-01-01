/**
 * "CarlEgid: Open the Run page": what happened in the latest turn of the chat, step by step (engine Run page data:
 * GET /api/runs/{chat} and /api/runs/{chat}/run/{id}), in a webview: status, summary, the timeline of model calls,
 * tools, patches and tests, and the delivery report. The full Run page is in the web interface (button).
 * The buttons of the delivery and verification cards act as in the chat panel (open the diff of a file, open the
 * review, undo the turn, open a file at a line): `hooks` are the same callbacks the chat panel receives.
 * PC-8.13: the turn's "delivery" (lib/delivery_view.js, the lines of the web and the terminal): whether the checks hold
 * for the files now, the checks to run again, and "Run the checks again" in the recorded environment (POST
 * /api/chat/{chat}/environment-records/{record}/rerun after a modal confirmation).
 */

"use strict";

const crypto = require("crypto");
const vscode = require("vscode");
const render = require("../lib/render");
const { deliveryHtml } = require("../lib/delivery_view");

const MAX_TIMELINE = 400;

function timelineRow(event, t) {
  const e = render.escapeHtml;
  switch (event.kind) {
    case "model_call":
      return `<tr><td>🧠</td><td>${e(event.model || "")}</td><td>${e([event.prompt_tokens ? `${render.formatTokens(event.prompt_tokens)} in` : "",
        event.eval_tokens ? `${render.formatTokens(event.eval_tokens)} out` : "", event.duration_s ? `${event.duration_s}s` : "",
        (event.tool_calls || []).join(", ")].filter(Boolean).join(" · "))}</td></tr>`;
    case "tool":
      return `<tr class="${event.ok === false ? "bad" : ""}"><td>⚙</td><td>${e(event.name || "")}</td><td><code>${e(String(event.arguments || "").slice(0, 160))}</code>${event.denied ? ` ${e(t("Denied"))}` : ""}</td></tr>`;
    case "patch":
      return `<tr><td>✎</td><td>${e(event.path || (event.files || []).join(", "))}</td><td><span class="added">+${e(event.added ?? "")}</span> <span class="removed">−${e(event.removed ?? "")}</span></td></tr>`;
    case "test":
      return `<tr class="${event.ok ? "" : "bad"}"><td>🧪</td><td>${e(event.source || "")}</td><td>${e(event.ok ? t("Tests passed") : t("Tests failed"))} · ${e(event.passed ?? "?")}/${e((event.passed || 0) + (event.failed || 0))}</td></tr>`;
    case "decision":
      return `<tr><td>◆</td><td>${e(event.type || "")}</td><td>${e(event.text || "")}</td></tr>`;
    case "error":
      return `<tr class="bad"><td>✖</td><td>${e(t("Error"))}</td><td>${e(event.text || "")}</td></tr>`;
    case "stop":
      return `<tr><td>■</td><td>${e(event.status || "")}</td><td>${e(event.detail || "")}</td></tr>`;
    default:
      return "";
  }
}

/**
 * A click on the page (see PAGE_SCRIPT) mapped to the extension: the same actions as the cards of the chat panel.
 * @param {{type: string, path?: string, line?: string, checkpoint?: string}} message
 * @param {{openDiff?: Function, openReview?: Function, undoTurn?: Function, openFile?: Function}} hooks
 */
function handleRunPageMessage(message, hooks = {}) {
  const call = (name, ...args) => (typeof hooks[name] === "function" ? hooks[name](...args) : undefined);
  switch (message && message.type) {
    case "browser": return vscode.commands.executeCommand("carlegid.openInBrowser");
    case "open-diff": return message.path ? call("openDiff", String(message.path)) : undefined;
    case "open-review": return call("openReview");
    case "undo-turn": {
      const checkpoint = Number(message.checkpoint);
      return Number.isInteger(checkpoint) && checkpoint > 0 ? call("undoTurn", checkpoint) : undefined;
    }
    case "open-file": return message.path ? call("openFile", String(message.path), Number(message.line) || 1) : undefined;
    case "recheck": return message.record ? call("recheck", String(message.record)) : undefined;
    default: return undefined;
  }
}

// Every element with data-action posts {type: action, ...its data attributes}; "browser" is the header button.
const PAGE_SCRIPT = `const vscode = acquireVsCodeApi();
document.body.addEventListener("click", (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  event.preventDefault();
  vscode.postMessage({ ...target.dataset, type: target.dataset.action });
});`;

/** The recorded checks of a turn again, same environment, after a modal confirmation; the result as a message. */
async function recheckEnvironment(app, conversationId, record) {
  const t = app.t;
  const run = t("Run again");
  const asked = await vscode.window.showWarningMessage(
    t("Run the recorded tests again, same sandbox? Nothing else runs."), { modal: true }, run);
  if (asked !== run) return null;
  const path = `/api/chat/${conversationId}/environment-records/${encodeURIComponent(record)}/rerun`;
  const done = await app.client.request(path, { method: "POST", body: { confirm: true } });
  if (done && done.ok) {
    const seconds = done.seconds;
    vscode.window.showInformationMessage(t("Passed again in the same environment ({seconds} s)", { seconds }));
  } else vscode.window.showWarningMessage(t("Did not pass again in the same environment"));
  return done;
}

async function openRunPage(app, hooks = {}) {
  const t = app.t;
  const conversationId = app.conversationId;
  if (!conversationId) {
    vscode.window.showInformationMessage(t("No CarlEgid chat in this workspace yet."));
    return;
  }
  let view;
  try {
    const runs = await app.client.request(`/api/runs/${conversationId}`);
    const list = Array.isArray(runs) ? runs : [];
    const last = list[list.length - 1];
    if (!last) {
      vscode.window.showInformationMessage(t("No turn to show yet."));
      return;
    }
    view = (await app.client.request(`/api/runs/${conversationId}/run/${encodeURIComponent(last.id)}`)) || {};
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return;
  }
  const panel = vscode.window.createWebviewPanel("carlegid.run", t("CarlEgid run"), vscode.ViewColumn.Active,
    { enableScripts: true, localResourceRoots: [vscode.Uri.joinPath(app.context.extensionUri, "media")] });
  const e = render.escapeHtml;
  const run = view.run || {};
  const summary = view.summary || {};
  const rows = (view.timeline || []).slice(0, MAX_TIMELINE).map((event) => timelineRow(event, t)).join("");
  const report = view.report ? render.renderDeliveryCard(view.report, t) : "";
  const cards = (view.cards || []).filter((c) => c.kind === "verification").map((c) => render.renderVerificationCard(c, t)).join("");
  const css = panel.webview.asWebviewUri(vscode.Uri.joinPath(app.context.extensionUri, "media", "chat.css"));
  const code = crypto.randomBytes(16).toString("hex");     // nonce of the page script (CSP)
  panel.webview.html = `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${panel.webview.cspSource}; script-src 'nonce-${code}'">
<link rel="stylesheet" href="${css}"></head><body class="run-page">
<h2>${e(t("Run"))}: ${e(String(run.request || "").slice(0, 160))}</h2>
<p class="muted">${e(run.status || "")} · ${e(run.model || "")} · ${e(run.started_at || "")}${run.ended_at ? ` → ${e(run.ended_at)}` : ""}</p>
<p>${e(t("Model calls"))}: ${e(summary.model_calls ?? 0)} · ${e(t("Tool calls"))}: ${e(summary.tool_calls ?? 0)} · ${e(t("Patches"))}: ${e(summary.patches ?? 0)} · ${e(t("Tests"))}: ${e(summary.tests ?? 0)} · ${e(t("Errors"))}: ${e(summary.errors ?? 0)}</p>
<p><button type="button" class="btn" data-action="browser">${e(t("Open the chat in the browser"))}</button></p>
${cards}${report}${deliveryHtml(view.delivery, t)}
<h3>${e(t("Timeline"))}</h3><table class="timeline">${rows}</table>
${(view.notes || []).map((note) => `<p class="muted">${e(note)}</p>`).join("")}
<script nonce="${code}">${PAGE_SCRIPT}</script>
</body></html>`;
  panel.webview.onDidReceiveMessage(async (message) => {
    try {
      const recheck = (record) => recheckEnvironment(app, conversationId, record);
      await handleRunPageMessage(message, { ...hooks, recheck });
    } catch (error) {
      vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    }
  });
}

module.exports = { openRunPage, timelineRow, handleRunPageMessage, recheckEnvironment, PAGE_SCRIPT };
