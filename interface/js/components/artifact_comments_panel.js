// @ts-check
/**
 * The comments panel of the artifact viewer: fills the viewer's comments slot with the artifact's threads
 * (engine/assistant/artifacts/runtime/comments.py through the runtime routes): each thread with where it points
 * (its anchor), its comments, a reply box and Resolve / Reopen; a new comment at the bottom, optionally addressed to
 * CarlEgid (its box, or "@CarlEgid" in the text). The owner gets a notification; when the author may edit the
 * artifact CarlEgid answers in the thread (engine/assistant/artifacts/comment_answer.py): "CarlEgid is answering…"
 * while it works (the panel asks again every POLL_MS, at most POLL_LIMIT times), then its reply with "Changed in
 * version N · Show" (the viewer moves to that version) or why the change was not made.
 * An artifact that did not declare comments shows a note instead.
 *
 * Keyboard and screen readers: every control is a real button or a labelled field; Ctrl+Enter (Cmd+Enter) in a box
 * sends it; the status line is a polite live region, so "answering" and the reply's arrival are announced.
 *
 *   const panel = mountCommentsPanel(slot, {client, artifactId, shareToken}); panel.refresh(); panel.destroy();
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { SHARE_HEADER } from "./artifact_bridge.js";

/** @typedef {{id: string, author_name: string, author_kind: string, body: string, to_assistant: boolean, created_at: string, version?: number|null, problem?: string}} PanelComment */
/** @typedef {{id: string, anchor: {selector?: string, text?: string, label?: string}|null, resolved: boolean, answering?: boolean, comments: PanelComment[]}} PanelThread */
/** @typedef {{request: (path: string, options?: {method?: string, body?: any, headers?: Record<string, string>}) => Promise<any>}} PanelClient */

export const POLL_MS = 2500;
export const POLL_LIMIT = 60;                     // about two and a half minutes, then the panel stops asking
const RELOAD_EVENT = "carlegid:artifact-reload";  // = artifact_bridge.js RELOAD_EVENT (the viewer shows a version)
const MENTION = /(^|[^\w@])@carl\s?egid\b/i;      // = comment_answer.py MENTION

/**
 * Where a thread points, as one short line ("" = the whole artifact).
 * @param {PanelThread["anchor"]} anchor
 */
export function anchorLabel(anchor) {
  if (!anchor) return "";
  const quoted = anchor.text ? `“${anchor.text.slice(0, 80)}”` : "";
  return anchor.label || quoted || anchor.selector || "";
}

/** True when the text names CarlEgid ("@CarlEgid"): the comment is addressed to it like the ticked box.
 * @param {string} text */
export function mentionsCarlEgid(text) {
  return MENTION.test(String(text || ""));
}

/** @param {PanelComment} comment */
function authorOf(comment) {
  if (comment.author_kind === "assistant") return comment.author_name || "CarlEgid";
  return comment.author_name || t("You");
}

/**
 * Sends the box with Ctrl+Enter / Cmd+Enter (Enter alone makes a new line, as in any comment box).
 * @param {HTMLElement} box @param {() => void} send
 */
function sendOnShortcut(box, send) {
  box.addEventListener?.("keydown", (/** @type {KeyboardEvent} */ event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault?.(); send(); }
  });
}

/**
 * @param {HTMLElement} slot the viewer's placeholder for the panel
 * @param {{client: PanelClient, artifactId: string, shareToken?: string, pollMs?: number}} options
 */
export function mountCommentsPanel(slot, { client, artifactId, shareToken = "", pollMs = POLL_MS }) {
  const base = `/api/artifacts/${encodeURIComponent(artifactId)}/runtime/comments`;
  const headers = shareToken ? { [SHARE_HEADER]: shareToken } : {};
  const list = el("div.artifact-comments-list", { role: "list", "aria-label": t("Comment threads") });
  const status = el("p.artifact-comments-status", { role: "status", "aria-live": "polite" });
  let alive = true;
  let polls = 0;
  /** @type {any} */
  let timer = null;

  /** @param {string} path @param {{method?: string, body?: any}} [options] */
  const call = (path, options = {}) => client.request(path, { ...options, headers });

  /** @param {any} error */
  function showError(error) {
    status.textContent = error && error.status === 403
      ? t("Comments are not enabled for this artifact")
      : String((error && error.message) || error);
  }

  /** @param {number} version */
  function showVersion(version) {
    window.dispatchEvent?.(new CustomEvent(RELOAD_EVENT, { detail: { artifact: { id: artifactId }, version } }));
  }

  /** CarlEgid's answer: the version it made, or why it made none. @param {PanelComment} comment */
  function answerNote(comment) {
    if (comment.author_kind !== "assistant") return null;
    if (comment.version) {
      return el("div.artifact-comment-change", {}, [
        el("span", { text: t("Changed in version {version}", { version: comment.version }) }),
        el("button.button.small", { type: "button", text: t("Show"),
          "aria-label": t("Show version {version}", { version: comment.version }),
          onclick: () => showVersion(Number(comment.version)) }),
      ]);
    }
    return comment.problem ? el("p.artifact-comment-problem", { text: t("The change could not be made: {reason}", { reason: comment.problem }) }) : null;
  }

  /** @param {PanelThread} thread */
  function renderThread(thread) {
    const reply = el("textarea.artifact-comments-input", { rows: 2, placeholder: t("Reply"), "aria-label": t("Reply") });
    const where = anchorLabel(thread.anchor);
    const sendReply = () => send(`${base}/${encodeURIComponent(thread.id)}/replies`, { body: reply.value, to_assistant: false });
    sendOnShortcut(reply, sendReply);
    return el(`section.artifact-comments-thread${thread.resolved ? ".resolved" : ""}`, {
      "data-thread": thread.id, role: "listitem",
      "aria-label": where ? t("Comment on {place}", { place: where }) : t("Comment on the whole artifact"),
    }, [
      where ? el("div.artifact-comments-anchor", { text: where, title: thread.anchor?.selector || "" }) : null,
      ...thread.comments.map((comment) => el(`div.artifact-comment${comment.author_kind === "assistant" ? ".assistant" : ""}`, {}, [
        el("strong", { text: authorOf(comment) }),
        comment.to_assistant ? el("span.artifact-comment-badge", { text: t("for CarlEgid") }) : null,
        el("p", { text: comment.body }),
        answerNote(comment),
      ])),
      thread.answering ? el("p.artifact-comments-answering", { text: t("CarlEgid is answering…") }) : null,
      thread.resolved ? null : reply,
      el("div.artifact-comments-actions", {}, [
        thread.resolved ? null : el("button.button", { type: "button", text: t("Reply"), onclick: sendReply }),
        el("button.button", { type: "button", text: thread.resolved ? t("Reopen") : t("Resolve"), onclick: () => send(
          `${base}/${encodeURIComponent(thread.id)}/resolve`, { resolved: !thread.resolved }) }),
      ]),
    ]);
  }

  /** @param {string} path @param {Record<string, any>} body */
  async function send(path, body) {
    if ("body" in body && !String(body.body || "").trim()) return false;
    try {
      await call(path, { method: "POST", body });
      polls = 0;
      await refresh();
      return true;
    } catch (error) {
      showError(error);
      return false;
    }
  }

  /** Asks again while CarlEgid answers a thread (at most POLL_LIMIT times). @param {PanelThread[]} threads */
  function follow(threads) {
    clearTimeout(timer);
    timer = null;
    if (!alive || !threads.some((thread) => thread.answering) || polls >= POLL_LIMIT) return;
    polls += 1;
    timer = setTimeout(() => refresh(), pollMs);
  }

  async function refresh() {
    try {
      /** @type {PanelThread[]} */
      const threads = await call(base);
      if (!alive) return;
      const busy = threads.some((thread) => thread.answering);
      status.textContent = busy ? t("CarlEgid is answering…") : threads.length ? "" : t("No comments yet");
      list.replaceChildren(...threads.map(renderThread));
      follow(threads);
    } catch (error) {
      if (alive) showError(error);
    }
  }

  const input = el("textarea.artifact-comments-input", { rows: 3, placeholder: t("Write a comment"),
    "aria-label": t("Write a comment"), "aria-describedby": `artifact-comments-hint-${artifactId}` });
  const forAssistant = el("input", { type: "checkbox" });
  const submit = async () => {
    const asked = /** @type {HTMLInputElement} */ (forAssistant).checked || mentionsCarlEgid(input.value);
    if (await send(base, { body: input.value, to_assistant: asked })) {
      input.value = "";
      /** @type {HTMLInputElement} */ (forAssistant).checked = false;
    }
  };
  sendOnShortcut(input, submit);
  const form = el("div.artifact-comments-new", {}, [
    input,
    el("label.artifact-comments-assistant", {}, [forAssistant, el("span", { text: t("Ask CarlEgid to answer") })]),
    el("p.artifact-comments-hint", { id: `artifact-comments-hint-${artifactId}`,
      text: t("Or write @CarlEgid. If you can edit this artifact, CarlEgid answers here and makes the change you ask for as a new version.") }),
    el("button.button.primary", { type: "button", text: t("Comment"), onclick: submit }),
  ]);
  slot.replaceChildren(el("div.artifact-comments", { role: "region", "aria-label": t("Comments") },
    [el("h3", { text: t("Comments") }), status, list, form]));
  refresh();
  return {
    refresh,
    destroy() {
      alive = false;
      clearTimeout(timer);
      slot.replaceChildren();
    },
  };
}
