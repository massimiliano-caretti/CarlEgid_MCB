// @ts-check
/**
 * The artifact open beside the chat, in the message box (docs/ARTIFACTS.md §7): while the panel shows one of the
 * user's own artifacts, a small chip "<kind icon> title ×" sits in the composer's row and every message sent carries
 * its id (chat_controller.js reads composer.artifactChip.id()), so CarlEgid works on THAT artifact: the engine reads
 * its current version into the turn and offers artifact_publish / artifact_read (engine/assistant/artifacts/
 * chat_turn.py; another account's id is ignored there).
 *
 *   the chip     shown from the viewer's event (carlegid:artifact-viewer) until the panel closes; "×" takes it off for
 *                the artifact shown (opening another, or asking about a selection, puts it back)
 *   a selection  the page's "Ask CarlEgid" (the bridge's "selection" notice, SELECTION_EVENT): the quote goes at the
 *                start of the message box ("At this point: «…» "), focused, the chip on; the artifacts page, if it
 *                covers the chat, closes so the chat is in view. Nothing is sent on its own. The next message also
 *                carries the selection itself (artifact_selection: the engine puts only its lines in the turn).
 *                A quick action of the button's menu (Improve, Explain, Shorten, Translate) puts its short instruction
 *                with the quote instead (actionText) and the message carries artifact_action: the engine's note then
 *                asks for an `edits` publish (improve, shorten) or an answer in the chat (explain, translate)
 *   fields()     what chat_controller.js adds to the message: {artifact_id, artifact_selection, artifact_action} (once);
 *                and the composer's "Artifact" output choice, {artifact_kind}, with the next message (composer_artifact_kind.js);
 *                the turn is then watched for an answer written as a code block (artifact_apply.js)
 */

import { currentLanguage, t } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, isMine, kindOf } from "./artifacts_api.js";
import { watchTurn } from "./artifact_apply.js";
import "./artifact_keys.js";
import { takeArtifactKind } from "./composer_artifact_kind.js";                   // the panel's shortcuts: Ctrl+Shift+A, Ctrl+. (fixed, in /help)

export const VIEWER_EVENT = "carlegid:artifact-viewer";
export const SELECTION_EVENT = "carlegid:artifact-selection";
export const MAX_QUOTE_CHARS = 600;
export const MAX_SELECTION_CHARS = 2000;      // = ChatBody.artifact_selection

/** The quote a selection puts in the message box (cut at MAX_QUOTE_CHARS, one line). @param {string} text */
export function selectionQuote(text) {
  const flat = String(text || "").replace(/\s+/g, " ").trim();
  const cut = flat.length > MAX_QUOTE_CHARS ? `${flat.slice(0, MAX_QUOTE_CHARS)}…` : flat;
  return cut ? t("At this point: «{text}» ", { text: cut }) : "";
}

/** The quick actions that put an instruction in the box (ask keeps "At this point"); the last four: a CodiCEBook
 * cell's code actions (notebook_assist.js), answered in the chat (engine/assistant/artifacts/chat_turn.py ACTIONS). */
export const QUICK_ACTIONS = Object.freeze(["improve", "explain", "shorten", "translate", "refactor", "tests", "bugs", "fix"]);

/**
 * The message box's text for a quick action on a selection ("" for ask or an unknown action).
 * @param {string} action
 * @param {string} text
 * @param {string} [language] the interface's language: Translate goes to English, from English to Italian
 */
export function actionText(action, text, language = currentLanguage()) {
  const flat = String(text || "").replace(/\s+/g, " ").trim();
  const cut = flat.length > MAX_QUOTE_CHARS ? `${flat.slice(0, MAX_QUOTE_CHARS)}…` : flat;
  if (!cut) return "";
  if (action === "improve") return t("Improve this passage: «{text}»", { text: cut });
  if (action === "explain") return t("Explain this passage: «{text}»", { text: cut });
  if (action === "shorten") return t("Shorten this passage: «{text}»", { text: cut });
  if (action === "refactor") return t("Refactor this notebook code, same behaviour: «{text}»", { text: cut });
  if (action === "tests") return t("Write tests for this notebook code: «{text}»", { text: cut });
  if (action === "bugs") return t("Find the bugs in this notebook code: «{text}»", { text: cut });
  if (action === "fix") return t("Fix this error of a notebook cell: «{text}»", { text: cut });
  if (action === "translate") {
    const target = String(language || "").startsWith("en") ? t("Italian") : t("English");
    return t("Translate this passage into {language}: «{text}»", { language: target, text: cut });
  }
  return "";
}

/**
 * The chip of a composer: {element, id()}. The composer needs textarea, setText(text) and updateButtons().
 * @param {{textarea: any, setText: (text: string) => void, updateButtons?: () => void}} composer
 * @param {EventTarget} [target]
 */
export function mountArtifactChip(composer, target = window) {
  /** @type {{id: string, title: string, kind: string} | null} */
  let open = null;
  let removed = false;
  let selection = "";
  let action = "";
  let client = null;
  const element = el("span.composer-artifact-chip", { hidden: true });
  const render = () => {
    const visible = Boolean(open && !removed);
    element.hidden = !visible;
    if (!visible || !open) { element.replaceChildren(); return; }
    const kind = KINDS[kindOf(open)];
    const label = titleOf(open);
    element.replaceChildren(
      el("span.composer-artifact-chip-label", { title: t("CarlEgid works on {title}, open beside the chat", { title: label }) },
        [icon(kind.icon), el("span", { text: label })]),
      el("button.composer-artifact-chip-remove", { type: "button", title: t("Send the message without it"),
        "aria-label": t("Remove {title} from the message", { title: label }),
        onclick: () => { removed = true; render(); composer.textarea?.focus?.(); } }, [icon(LUCIDE.x)]),
    );
  };
  target.addEventListener?.(VIEWER_EVENT, (event) => {
    const artifact = /** @type {CustomEvent} */ (event).detail?.artifact || {};
    if (/** @type {CustomEvent} */ (event).detail?.client) client = /** @type {CustomEvent} */ (event).detail.client;
    const own = artifact.id && !artifact.shared_with_me && isMine(artifact);
    const next = own ? { id: String(artifact.id), title: String(artifact.title || ""), kind: kindOf(artifact) } : null;
    if (next?.id !== open?.id) { removed = false; selection = ""; action = ""; }
    open = next;
    render();
  });
  target.addEventListener?.(SELECTION_EVENT, async (event) => {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const quick = QUICK_ACTIONS.includes(detail.action) ? detail.action : "";
    const quote = quick ? actionText(quick, detail.text) : selectionQuote(detail.text);
    if (!quote) return;
    // the chat pane inside that artifact, open, takes the selection itself (artifact_chat_pane.js)
    const shownId = String(detail.artifact?.id || "").replace(/[^A-Za-z0-9_-]/g, "");
    if (shownId && document.querySelector?.(`.artifact-chat-pane:not(.collapsed)[data-artifact-id="${shownId}"]`)) return;
    if (open && String(detail.artifact?.id || "") === open.id) {
      removed = false;
      selection = String(detail.text || "").slice(0, MAX_SELECTION_CHARS);
      action = quick;
    }
    render();
    if (document.body?.classList?.contains("artifacts-page-open")) {
      await import("./artifacts_page.js").then((m) => m.closeArtifactsPage()).catch(() => {});
    }
    const current = String(composer.textarea?.value || "").trimStart();
    composer.setText(current ? `${quote}${quick ? " " : ""}${current}` : quote);
    composer.updateButtons?.();
  });
  const id = () => (open && !removed ? open.id : null);
  /** The fields of the message being sent (the selection only once); the turn is then watched for a code answer. */
  const fields = () => ({ ...takeArtifactKind(), ...openFields() });
  const openFields = () => {
    const sent = id();
    if (!sent) return {};
    const chosen = selection, quick = action;
    selection = "";
    action = "";
    if (client) watchTurn(client, { id: sent, kind: open?.kind || "page" });
    if (!chosen) return { artifact_id: sent };
    return quick ? { artifact_id: sent, artifact_selection: chosen, artifact_action: quick }
      : { artifact_id: sent, artifact_selection: chosen };
  };
  return { element, id, fields, artifact: () => (removed ? null : open) };
}
