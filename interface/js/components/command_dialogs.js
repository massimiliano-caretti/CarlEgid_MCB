/**
 * The dialogs of the "/" commands that had only a button or a menu before (slash_commands.js runs them):
 *
 *   /context      context use of the chat's last request, broken down by part (GET /api/conversations/{id}/context:
 *                 computed by the engine from the request it really sent, engine/agents/chat/context_usage.py)
 *   /status       engine, Ollama, ComfyUI, loaded models and memory (the same data as the sidebar's status line)
 *   /doctor       the health checks of Settings > Health, run at once (owner)
 *   /permissions  the folder permission rules (global, and the chat's project), as in Settings / project (owner)
 *   /hooks        the project dialog with its hooks (owner; hooks belong to a project)
 *   /review       "Review my diff" of the VS Code extension: the same route (POST /api/editor/review-diff, owner)
 *   /rewind       undo from a chosen message: the files (restore point) and/or the conversation (edit from there)
 *   /export       Markdown, JSON, HTML, JSONL or PDF of the chat (chat_export_dialog.js, also the sidebar's Export...)
 *
 * Nothing here decides anything by itself: every change (restoring files, restarting from a message) waits for the
 * user's click, with the same confirmations as the buttons it mirrors.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { formatTime } from "../utils/dates.js";
import { clear, el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { renderHealthSettings } from "./health_settings.js";
import { renderPermissionRules } from "./permission_rules.js";
import { renderRepositories } from "./run_view.js";
import { showToast } from "./toast.js";

export const CONTEXT_PART_LABELS = {
  system: mark("System prompt"),
  tools: mark("Tool definitions"),
  memories: mark("Memories"),
  documents: mark("Documents"),
  turn_context: mark("Context of the turn (time, place, project map...)"),
  conversation: mark("Conversation"),
  tool_results: mark("Tool results"),
};

const isOwner = () => appState.get("config")?.access?.owner !== false;

function ownerOnly() {
  showToast(t("This feature is reserved for the owner of CarlEgid"), { error: true });
}

function formatTokens(value) {
  return Number(value || 0).toLocaleString();
}

/** Rows of the /context table: [{id, label, tokens, percent}] (percent of the context window when known). */
export function contextRows(data) {
  const window = data.num_ctx || data.total || 0;
  return (data.parts || []).map((part) => ({
    id: part.id, label: CONTEXT_PART_LABELS[part.id] || part.id, tokens: part.tokens,
    percent: window ? Math.round((part.tokens / window) * 1000) / 10 : 0,
  }));
}

export async function openContextDialog(client, conversationId) {
  const { body } = openDialog({ title: t("Context in use") });
  if (!conversationId) {
    body.append(el("p.muted", { text: t("Send a message first: there is no chat yet.") }));
    return;
  }
  body.append(el("p.muted", { text: t("Loading...") }));
  let data;
  try {
    data = await client.contextBreakdown(conversationId);
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.message }));
    return;
  }
  clear(body);
  if (!data.available) {
    body.append(el("p", { text: t("No request has been sent to the model in this chat since CarlEgid started: send a message to see the breakdown.") }),
      el("p.muted", { text: t("The saved conversation is about {tokens} tokens ({count} messages).",
        { tokens: formatTokens(data.conversation), count: data.messages || 0 }) }));
    return;
  }
  const rows = contextRows(data);
  body.append(
    el("p.muted", { text: t("Last request to {model}: what it contained, by part (estimated tokens).", { model: data.model }) }),
    el("table.commands-table", {}, [el("tbody", {}, [
      ...rows.map((row) => el("tr", {}, [
        el("td", { text: t(row.label) }),
        el("td", { text: formatTokens(row.tokens), style: "text-align:right" }),
        el("td", { style: "width:40%" }, [el("span.context-bar", { style: "width:100%;display:inline-block" },
          [el("span.context-fill", { style: `width:${Math.min(100, row.percent)}%` })])]),
        el("td", { text: `${row.percent}%`, style: "text-align:right" }),
      ])),
      el("tr", {}, [el("td", {}, [el("strong", { text: t("Total") })]), el("td", { text: formatTokens(data.total), style: "text-align:right" }),
        el("td"), el("td")]),
    ])]),
    el("p", { text: data.num_ctx
      ? t("Context window: {window} tokens, {free} still free (the answer needs room too).",
        { window: formatTokens(data.num_ctx), free: formatTokens(data.free) })
      : t("Context window: not reported") }),
  );
  // Only a tokenizer that counts differently is worth a line (append() would draw a null as the word "null")
  if (data.token_factor && data.token_factor !== 1) {
    body.append(el("p.muted", { text: t("This model's tokenizer counts about {factor}x the estimate (learned from its real prompt sizes).",
      { factor: data.token_factor }) }));
  }
}

export async function openStatusDialog(client) {
  const { body } = openDialog({ title: t("Status") });
  body.append(el("p.muted", { text: t("Checking...") }));
  let health = null;
  let resources = null;
  try { health = await client.health(); } catch (_) { /* engine down: shown below */ }
  try { resources = await client.resources(); } catch (_) { /* secondary information */ }
  clear(body);
  const preferences = appState.get("preferences") || {};
  const lines = [
    [t("Engine"), health ? t("running") : t("not reachable")],
    [t("Ollama"), health?.ollama ? t("ok") : t("not reachable")],
    [t("ComfyUI (images and video)"), health?.comfyui ? t("running") : t("off")],
    [t("Model of the answers"), preferences.model || appState.get("config")?.default_model || "auto"],
  ];
  if (resources) {
    lines.push([t("GPU"), resources.gpu?.available
      ? t("VRAM {used}/{total} GB", { used: (resources.gpu.used_mb / 1024).toFixed(1), total: (resources.gpu.total_mb / 1024).toFixed(1) })
      : t("GPU n/a")]);
    if (resources.ram?.total_mb) lines.push([t("Memory"), t("Free RAM {free} GB", { free: (resources.ram.available_mb / 1024).toFixed(0) })]);
    for (const model of resources.models || []) {
      lines.push([model.name, `${model.gpu_percent}% GPU / ${model.cpu_percent}% CPU${model.context
        ? ` · ${t("context {size}k", { size: Math.round(model.context / 1024) })}` : ""}${model.context_reason
        ? ` · ${tEngine(model.context_reason, model.context_reason_key, model.context_reason_params)}` : ""}`]);
    }
    if (!(resources.models || []).length) lines.push([t("Models loaded"), t("No model loaded")]);
  }
  body.append(el("table.commands-table", {}, [el("tbody", {}, lines.map(([label, value]) =>
    el("tr", {}, [el("td", { text: label }), el("td", { text: String(value) })])))]));
  if (isOwner()) body.append(el("button.button", { text: t("Run the health checks"), onclick: () => openDoctorDialog(client) }));
}

export function openDoctorDialog(client) {
  if (!isOwner()) return ownerOnly();
  const { body } = openDialog({ title: t("Health"), wide: true });
  renderHealthSettings(body, client, { runNow: true });
}

export function openPermissionsDialog(client) {
  if (!isOwner()) return ownerOnly();
  const { body } = openDialog({ title: t("Folder permissions"), wide: true });
  renderPermissionRules(body, client);
  const projectId = appState.get("currentConversation")?.project_id || appState.get("currentProjectId");
  if (projectId) {
    body.append(el("h3", { text: t("Rules of this chat's project") }));
    renderPermissionRules(body, client, { projectId });
  }
}

/** /hooks: hooks belong to a project, so the project dialog opens (or how to get one). */
export function openHooksDialog(projectsBar) {
  if (!isOwner()) return ownerOnly();
  const projectId = appState.get("currentConversation")?.project_id || appState.get("currentProjectId");
  const project = (appState.get("projects") || []).find((item) => item.id === projectId);
  if (project && !project.shared && projectsBar) {
    projectsBar.edit(project);
    return;
  }
  const { close, body, footer } = openDialog({ title: t("Project hooks") });
  body.append(el("p", { text: t("Hooks are commands run after each edit and before the final answer; they belong to a project (project settings), and CarlEgid.md can add more. This chat is not in a project of yours.") }));
  if (projectsBar) footer.append(el("button.button.primary", { text: t("New project"), onclick: () => { close(); projectsBar.edit(null); } }));
}

const SEVERITY_ORDER = { critical: 0, high: 1, error: 1, medium: 2, warning: 2, low: 3, info: 4 };

/** /review: the uncommitted changes of the chat's project reviewed by the independent reviewer (no file is changed). */
export async function openReviewDialog(client, conversationId) {
  if (!isOwner()) return ownerOnly();
  const { body } = openDialog({ title: t("Review my diff"), wide: true });
  body.append(el("p.muted", { text: t("CarlEgid is reviewing your changes…") }));
  let result;
  try {
    result = await client.reviewDiff({ conversation_id: conversationId || null });
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.message }));
    return;
  }
  clear(body);
  if (!result.ran) {
    body.append(el("p", { text: result.summary || result.error || t("No uncommitted changes to review.") }));
    return;
  }
  const findings = [...(result.findings || [])]
    .sort((a, b) => (SEVERITY_ORDER[a.severity] ?? 5) - (SEVERITY_ORDER[b.severity] ?? 5));
  body.append(el("p.muted", { text: findings.length
    ? t("CarlEgid found {count} things to look at in your changes ({model}, {seconds} s).",
      { count: findings.length, model: result.model || "?", seconds: result.seconds ?? "?" })
    : t("CarlEgid found nothing to report in your changes ({model}, {seconds} s).",
      { model: result.model || "?", seconds: result.seconds ?? "?" }) }));
  if (result.summary) body.append(el("p", { text: result.summary }));
  for (const finding of findings) {
    const where = finding.file ? `${finding.file}${finding.line ? `:${finding.line}` : ""}` : "";
    body.append(el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [el("strong", { text: finding.severity || "" }), where ? el("code", { text: where }) : null]),
      el("div.memory-item-description", { text: finding.message }),
      finding.snippet ? el("pre", { text: finding.snippet, style: "max-height:160px;overflow:auto;font-size:0.85em" }) : null,
    ]));
  }
  // The reviewed diff of every repository (project + added folders): its lines take inline comments
  const repos = renderRepositories(result.repos);
  if (repos.length) body.append(el("h4", { text: t("Repositories") }), ...repos);
}

/**
 * The restore point to use for "undo the files from this message": the first one created at or after the message
 * (restoring it also undoes every later turn). null when no file changed from there on.
 */
export function checkpointFrom(checkpoints, message) {
  const at = String(message?.created_at || "");
  return [...(checkpoints || [])]
    .filter((point) => String(point.created_at || "") >= at)
    .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)) || a.id - b.id)[0] || null;
}

/** /rewind: choose one of your messages, then undo the files and/or restart the conversation from there. */
export async function openRewindDialog({ client, controller, conversationId, messages }) {
  const { close, body } = openDialog({ title: t("Rewind"), wide: true });
  const userMessages = (messages || []).filter((message) => message.role === "user" && message.id).reverse();
  if (!conversationId || !userMessages.length) {
    body.append(el("p.muted", { text: t("Nothing to rewind in this chat.") }));
    return;
  }
  let checkpoints = [];
  try { checkpoints = await client.checkpoints(conversationId); } catch (_) { /* no restore points: conversation only */ }
  body.append(el("p.muted", { text: t("Choose the message to go back to. The files go back to before it (the changes of the later turns are undone too); the conversation restarts from it: the later messages stay in a branch you can switch back to.") }));
  for (const message of userMessages) {
    const point = checkpointFrom(checkpoints, message);
    const text = String(message.content || "").split("\n")[0].slice(0, 160) || t("(attachments only)");
    body.append(el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [el("span.memory-item-name", { text }),
        el("span.muted", { text: message.created_at ? formatTime(message.created_at) : "" })]),
      el("div.memory-item-actions", {}, [
        point ? el("button.button.small.danger", {
          text: t("Undo the files from here"),
          title: t("Bring {count} files back to before this message", { count: (point.files || []).length }),
          onclick: async () => {
            if (!(await confirmDialog(t("Undo the files?"),
              t("Bring {count} files back to before this turn? The changes of the later turns are undone too.",
                { count: (point.files || []).length }), t("Undo"), true))) return;
            try {
              const { restored } = await client.restoreCheckpoint(conversationId, point.id);
              showToast(t("{count} files restored", { count: restored.length }));
            } catch (error) {
              showToast(error.message, { error: true });
            }
          },
        }) : el("span.muted", { text: t("No file changes from here") }),
        el("button.button.small", {
          text: t("Restart the conversation from here"),
          onclick: () => { close(); controller.editMessage(message, message.content || ""); },
        }),
      ]),
    ]));
  }
}

/** /export: the chat as Markdown, JSON, HTML, JSONL or PDF (chat_export_dialog.js, the sidebar's "Export..." too). */
export { downloadPdf, openExportDialog } from "./chat_export_dialog.js";
