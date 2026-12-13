/**
 * What the artifact panel asks of the chat (docs/ARTIFACTS.md §7), through the events the composer already listens to
 * (main.js and the chat controller are at their size limit and never name the artifacts):
 *
 *   askToFix(artifact, error)   "Try fixing": the page's error, with the artifact's id and title, into the composer
 *   customize(artifact)         "Customize": a new chat whose composer starts with a request naming the artifact
 *   startChatWith(text)         a new chat whose composer starts with `text`, focused (also the page's New artifact)
 *   startChatArtifacts(client)  the topbar button (#chat-artifacts) listing the artifacts the open chat created; going
 *                               from one chat to another closes the panel (a new chat, or the first message of
 *                               one, keeps it: Customize opens a new chat beside the artifact)
 *
 * The text goes into the composer for the user to read and send: nothing is sent on their behalf.
 */

import { mark, t, currentLocale } from "../i18n/index.js";
import { kindText, titleOf } from "./artifact_noun.js";
import { chooseArtifactKind } from "./composer_artifact_kind.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, artifactsApi, kindOf, relativeTime } from "./artifacts_api.js";
import { closeArtifactHost } from "./artifact_panel.js";

export const MAX_ERROR_IN_MESSAGE = 1500;
// "Customize": the request names the object as the user knows it (artifact_noun.js); artifact_read keeps it an
// artifact turn for every kind (keywords.ARTIFACT_WORDS)
const CHANGE_REQUEST = {
  applice: mark("I want to change the Applice \"{title}\" (id {id}). Read it with artifact_read, then: "),
  document: mark("I want to change the document \"{title}\" (id {id}). Read it with artifact_read, then: "),
  diagram: mark("I want to change the diagram \"{title}\" (id {id}). Read it with artifact_read, then: "),
  code: mark("I want to change the code \"{title}\" (id {id}). Read it with artifact_read, then: "),
  svg: mark("I want to change the SVG image \"{title}\" (id {id}). Read it with artifact_read, then: "),
};
const REFRESH_DELAY_MS = 150;

/** The composer's text: added to what is being written (composer.js listens to carlegid:append-text). */
export function toComposer(text) {
  document.dispatchEvent(new CustomEvent("carlegid:append-text", { detail: { text } }));
}

/** The request "Try fixing" puts in the composer. */
export function fixMessage(artifact, error) {
  const message = String(error?.message || error || "").slice(0, MAX_ERROR_IN_MESSAGE);
  const where = error?.where ? ` (${String(error.where).slice(0, 200)})` : "";
  return t("\"{title}\" (id {id}) shows this error{where}:\n\n{error}\n\nPlease fix it and publish a new version.",
    { title: artifact?.title || artifact?.id || "", id: artifact?.id || "", where, error: message });
}

/** "Try fixing": the request into the composer of the chat beside the panel. */
export function askToFix(artifact, error) {
  toComposer(fixMessage(artifact, error));
}

/** The request "Customize" starts the new chat with. */
export function customizeMessage(artifact) {
  return kindText(artifact, CHANGE_REQUEST,
    { title: artifact?.title || artifact?.id || "", id: artifact?.id || "" });
}

let pendingText = null;
let pendingKind = null;
let watching = false;

/** The composer's text box, focused (the user goes on writing after the prefilled request). */
function focusComposer() {
  const box = document.querySelector?.("#composer textarea");
  if (box && typeof box.focus === "function") box.focus();
}

/**
 * A new chat (the sidebar's New chat button) whose composer starts with `text`, focused: "Customize", the artifacts
 * page's "New artifact" and an example's "Customize in chat". The text goes in once the new chat emptied the composer.
 */
export function startChatWith(text, kind = null) {
  pendingText = text;
  pendingKind = kind;
  if (!watching) {
    watching = true;
    // The chat controller clears the composer, then sets the chat to none: the text goes in after that
    appState.on("currentConversationId", (id) => {
      if (id || pendingText === null) return;
      const waiting = pendingText;
      pendingText = null;
      setTimeout(() => { toComposer(waiting); if (pendingKind) chooseArtifactKind(pendingKind); focusComposer(); }, 0);
    });
  }
  const button = document.getElementById("new-chat");
  if (button) button.click();
  else { pendingText = null; toComposer(text); if (kind) chooseArtifactKind(kind); focusComposer(); }     // no sidebar: this chat's composer
}

/** "Customize": a new chat whose composer names the artifact. */
export function customize(artifact) {
  startChatWith(customizeMessage(artifact));
}

/** The rows of the chat's artifacts menu. */
export function chatArtifactRows(items, onOpen) {
  return items.map((artifact) => el("button.artifact-menu-item", { role: "menuitem", onclick: () => onOpen(artifact) }, [
    icon(KINDS[kindOf(artifact)].icon),
    el("span.artifact-menu-text", {}, [
      el("strong", { text: titleOf(artifact) }),
      el("span.muted", { text: [t(KINDS[kindOf(artifact)].label), relativeTime(artifact.updated_at, currentLocale())].filter(Boolean).join(" · ") }),
    ]),
  ]));
}

/**
 * The topbar button: shown while the open chat has artifacts, with their number; a click lists them, a row opens it
 * in the panel. Read again when the chat changes and when an artifact changes (debounced: a history redraw announces
 * each of its cards).
 * @param {any} client
 * @param {{open: (artifact: any) => void}} handlers
 */
export function startChatArtifacts(client, { open }) {
  const button = document.getElementById("chat-artifacts");
  if (!button) return { refresh: async () => [] };
  let items = [];
  let seq = 0;
  const count = el("span.artifact-chat-count");
  button.replaceChildren(icon(LUCIDE.layers), el("span.chip-label", { text: t("Applices") }), count);
  button.title = t("The Applices of this chat");
  button.setAttribute("aria-haspopup", "menu");
  const refresh = async () => {
    const mine = seq += 1;
    const chat = appState.get("currentConversationId");
    let found = [];
    if (chat) {
      try { found = await artifactsApi.list(client, { conversation_id: chat }); } catch (_) { found = []; }   // a guest, an older engine
    }
    if (mine !== seq) return items;
    items = found.filter((item) => !item.conversation_id || item.conversation_id === chat);
    count.textContent = String(items.length);
    button.hidden = !items.length;
    return items;
  };
  let timer = null;
  const later = () => { clearTimeout(timer); timer = setTimeout(refresh, REFRESH_DELAY_MS); };
  button.addEventListener("click", (event) => {
    event.stopPropagation?.();
    document.querySelectorAll?.(".artifact-menu").forEach((menu) => menu.remove());
    const menu = el("div.context-menu.artifact-menu", { role: "menu", "aria-label": t("The Applices of this chat") },
      chatArtifactRows(items, (artifact) => { menu.remove(); open(artifact); }));
    const rect = button.getBoundingClientRect?.();
    if (rect) { menu.style.top = `${rect.bottom + 4}px`; menu.style.left = `${Math.max(8, rect.right - 300)}px`; }
    document.body.append(menu);
    menu.addEventListener("keydown", (key) => { if (key.key === "Escape") { menu.remove(); button.focus(); } });
    setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
  });
  let previous = appState.get("currentConversationId") || null;
  appState.on("currentConversationId", (id) => {
    if (previous && id && id !== previous) closeArtifactHost();
    previous = id || null;
    later();
  });
  document.addEventListener("carlegid:artifacts-changed", later);
  refresh();
  return { refresh, items: () => items };
}
