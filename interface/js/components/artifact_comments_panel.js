// @ts-check
/**
 * The comments panel of the artifact viewer: fills the viewer's comments slot with the artifact's threads
 * (engine/assistant/artifacts/runtime/comments.py through the runtime routes): each thread with where it points
 * (its anchor), its comments, a reply box and Resolve / Reopen; a new comment at the bottom, optionally addressed to
 * CarlEgid (the owner then gets a notification and the assistant answers it with the artifact_comments tool).
 * An artifact that did not declare comments shows a note instead.
 *
 *   const panel = mountCommentsPanel(slot, {client, artifactId, shareToken}); panel.refresh(); panel.destroy();
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { SHARE_HEADER } from "./artifact_bridge.js";

/** @typedef {{id: string, author_name: string, author_kind: string, body: string, to_assistant: boolean, created_at: string}} PanelComment */
/** @typedef {{id: string, anchor: {selector?: string, text?: string, label?: string}|null, resolved: boolean, comments: PanelComment[]}} PanelThread */
/** @typedef {{request: (path: string, options?: {method?: string, body?: any, headers?: Record<string, string>}) => Promise<any>}} PanelClient */

/**
 * Where a thread points, as one short line ("" = the whole artifact).
 * @param {PanelThread["anchor"]} anchor
 */
export function anchorLabel(anchor) {
  if (!anchor) return "";
  const quoted = anchor.text ? `“${anchor.text.slice(0, 80)}”` : "";
  return anchor.label || quoted || anchor.selector || "";
}

/** @param {PanelComment} comment */
function authorOf(comment) {
  if (comment.author_kind === "assistant") return comment.author_name || "CarlEgid";
  return comment.author_name || t("You");
}

/**
 * @param {HTMLElement} slot the viewer's placeholder for the panel
 * @param {{client: PanelClient, artifactId: string, shareToken?: string}} options
 */
export function mountCommentsPanel(slot, { client, artifactId, shareToken = "" }) {
  const base = `/api/artifacts/${encodeURIComponent(artifactId)}/runtime/comments`;
  const headers = shareToken ? { [SHARE_HEADER]: shareToken } : {};
  const list = el("div.artifact-comments-list");
  const status = el("p.artifact-comments-status", { role: "status" });
  let alive = true;

  /** @param {string} path @param {{method?: string, body?: any}} [options] */
  const call = (path, options = {}) => client.request(path, { ...options, headers });

  /** @param {any} error */
  function showError(error) {
    status.textContent = error && error.status === 403
      ? t("Comments are not enabled for this artifact")
      : String((error && error.message) || error);
  }

  /** @param {PanelThread} thread */
  function renderThread(thread) {
    const reply = el("textarea.artifact-comments-input", { rows: 2, placeholder: t("Reply") });
    const where = anchorLabel(thread.anchor);
    return el(`section.artifact-comments-thread${thread.resolved ? ".resolved" : ""}`, { "data-thread": thread.id }, [
      where ? el("div.artifact-comments-anchor", { text: where, title: thread.anchor?.selector || "" }) : null,
      ...thread.comments.map((comment) => el(`div.artifact-comment${comment.author_kind === "assistant" ? ".assistant" : ""}`, {}, [
        el("strong", { text: authorOf(comment) }),
        comment.to_assistant ? el("span.artifact-comment-badge", { text: t("for CarlEgid") }) : null,
        el("p", { text: comment.body }),
      ])),
      thread.resolved ? null : reply,
      el("div.artifact-comments-actions", {}, [
        thread.resolved ? null : el("button.button", { text: t("Reply"), onclick: () => send(
          `${base}/${encodeURIComponent(thread.id)}/replies`, { body: reply.value, to_assistant: false }) }),
        el("button.button", { text: thread.resolved ? t("Reopen") : t("Resolve"), onclick: () => send(
          `${base}/${encodeURIComponent(thread.id)}/resolve`, { resolved: !thread.resolved }) }),
      ]),
    ]);
  }

  /** @param {string} path @param {Record<string, any>} body */
  async function send(path, body) {
    if ("body" in body && !String(body.body || "").trim()) return;
    try {
      await call(path, { method: "POST", body });
      await refresh();
    } catch (error) {
      showError(error);
    }
  }

  async function refresh() {
    try {
      /** @type {PanelThread[]} */
      const threads = await call(base);
      if (!alive) return;
      status.textContent = threads.length ? "" : t("No comments yet");
      list.replaceChildren(...threads.map(renderThread));
    } catch (error) {
      if (alive) showError(error);
    }
  }

  const input = el("textarea.artifact-comments-input", { rows: 3, placeholder: t("Write a comment") });
  const forAssistant = el("input", { type: "checkbox" });
  const form = el("div.artifact-comments-new", {}, [
    input,
    el("label.artifact-comments-assistant", {}, [forAssistant, t("Ask CarlEgid to answer")]),
    el("button.button.primary", { text: t("Comment"), onclick: async () => {
      await send(base, { body: input.value, to_assistant: /** @type {HTMLInputElement} */ (forAssistant).checked });
      input.value = "";
    } }),
  ]);
  slot.replaceChildren(el("div.artifact-comments", {}, [el("h3", { text: t("Comments") }), status, list, form]));
  refresh();
  return {
    refresh,
    destroy() {
      alive = false;
      slot.replaceChildren();
    },
  };
}
