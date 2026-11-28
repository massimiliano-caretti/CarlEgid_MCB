// @ts-check
/**
 * Inline comments on a diff (T47): in a diff view (the delivery report's repositories, the review dialog, the arena
 * attempts: renderDiff of arena_card.js with { commentable }) a click on a line opens a small editor; the comment
 * waits as a chip above the message box and goes with the next message as ONE card of kind "review_comments"
 * ({comments: [{path, line, text}]}). The engine validates it and stores it on the user message with the block the
 * model reads ("[Review comments]\n- path:line: text", engine/integrations/channels/cards.py), so the chips come back
 * when the chat is reloaded.
 */

import { renderReviewCard } from "./review_dialog.js";
import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** @typedef {{ path: string, line: number, text: string }} ReviewComment */

// ---------------------------------------------------------------------------
// Pending comments: written on a diff, not sent yet (one list for the page)
// ---------------------------------------------------------------------------

/** @type {ReviewComment[]} */
let pending = [];
/** @type {Set<Function>} */
const listeners = new Set();

function changed() {
  for (const listener of listeners) listener(pendingReviewComments());
}

/** @returns {ReviewComment[]} */
export function pendingReviewComments() {
  return pending.map((comment) => ({ ...comment }));
}

/** @param {ReviewComment} comment */
export function addReviewComment(comment) {
  const text = String(comment.text || "").trim();
  if (!comment.path || !(comment.line > 0) || !text) return;
  pending.push({ path: String(comment.path), line: Number(comment.line), text });
  changed();
}

/** @param {number} index */
export function removeReviewComment(index) {
  pending = pending.filter((_, position) => position !== index);
  changed();
}

/** Called with the pending list at every change; returns the function that stops listening. */
export function onReviewCommentsChange(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The card sent with the next message (null when nothing waits); the pending list is emptied. */
export function takeReviewCommentsCard() {
  if (!pending.length) return null;
  const card = { kind: "review_comments", comments: pendingReviewComments() };
  pending = [];
  changed();
  return card;
}

// ---------------------------------------------------------------------------
// Diff lines: which file and line of the new version each line of a unified diff is
// ---------------------------------------------------------------------------

/**
 * A reader of the lines of a unified diff, in order: returns {path, line} for a line one can comment (added,
 * context or removed: the line where it is, in the new file), null for the headers.
 * @param {string} prefix put before every path ("" = paths relative to the project; else a repository folder + "/")
 */
export function diffLineReader(prefix = "") {
  let path = "";
  let line = 0;
  return (/** @type {string} */ text) => {
    if (text.startsWith("+++ ")) {
      const name = text.slice(4).trim();
      if (name !== "/dev/null") path = name.replace(/^b\//, "");
      return null;
    }
    if (text.startsWith("--- ")) {
      const name = text.slice(4).trim();
      path = name === "/dev/null" ? "" : name.replace(/^a\//, "");
      return null;
    }
    const hunk = /^@@ -\d+(?:,\d+)? \+(\d+)/.exec(text);
    if (hunk) {
      line = Number(hunk[1]);
      return null;
    }
    if (!path || !line || text.startsWith("diff ") || text.startsWith("\\")) return null;
    const where = { path: `${prefix}${path}`, line: Math.max(1, line) };
    if (!text.startsWith("-")) line += 1;
    return where;
  };
}

/**
 * Makes one diff line commentable: a click opens the editor under it; "Comment" keeps the comment as pending.
 * @param {HTMLElement} span the line
 * @param {{ path: string, line: number }} where
 */
export function commentableLine(span, where) {
  span.classList.add("diff-commentable");
  span.setAttribute("title", t("Comment on {path}:{line}", { path: where.path, line: where.line }));
  span.addEventListener("click", () => {
    if (span.nextSibling && /** @type {HTMLElement} */ (span.nextSibling).className === "diff-comment-editor") return;
    const area = el("textarea", { rows: 2, placeholder: t("Your comment for CarlEgid"), "aria-label": t("Comment") });
    const editor = el("div.diff-comment-editor");
    const close = () => editor.remove();
    editor.append(area, el("div.diff-comment-actions", {}, [
      el("button.button.small.primary", { text: t("Comment"), onclick: (event) => {
        event?.preventDefault?.();
        const text = String(area.value || "").trim();
        if (!text) return;
        addReviewComment({ ...where, text });
        editor.className = "diff-comment";             // the editor becomes the comment, shown under its line
        editor.replaceChildren(el("span", { text: `${where.path}:${where.line}: ${text}` }));
      } }),
      el("button.button.small", { text: t("Cancel"), onclick: close }),
    ]));
    span.parentNode?.insertBefore(editor, span.nextSibling);
    area.focus?.();
  });
}

// ---------------------------------------------------------------------------
// Chips: the pending comments above the message box, the sent ones on the user message
// ---------------------------------------------------------------------------

/** @param {ReviewComment} comment */
function chip(comment, remove = null) {
  return el("span.attachment-file.review-comment-chip", { title: comment.text }, [
    el("span.file-icon", { text: "✎" }),
    el("span.file-meta", {}, [el("strong", { text: `${comment.path}:${comment.line}` }), el("small", { text: comment.text })]),
    remove ? el("button.remove", { title: t("Remove"), "aria-label": t("Remove"), text: "×", onclick: remove }) : null,
  ]);
}

/** The pending comments, each with a remove button (composer.js). */
export function renderPendingReviewChips() {
  return pending.map((comment, index) => chip(comment, () => removeReviewComment(index)));
}

/** A stored "review_comments" card on a user message (turn_views.js renderAttachment). */
export function renderReviewCommentChips(card) {
  const comments = Array.isArray(card?.comments) ? card.comments : [];
  return el("div.review-comment-chips", { title: t("Review comments sent with this message") },
    comments.filter((item) => item && item.path).map((item) => chip({ path: String(item.path), line: Number(item.line) || 0,
      text: String(item.text || "") })));
}

/**
 * The chat card of a review: the findings of review_changes ("review", review_dialog.js) or the inline comments a
 * user message carries ("review_comments").
 * @param {any} file
 * @param {(text: string) => void} [onChoice]
 */
export function renderReviewAttachment(file, onChoice) {
  return file.kind === "review" ? renderReviewCard(file, onChoice) : renderReviewCommentChips(file);
}
