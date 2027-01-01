// @ts-check
/**
 * The artifact open beside a chat comes back when the page is reloaded (docs/ARTIFACTS.md §7 "Reload"), in the same
 * view: Preview or Code, the older version the user picked, full screen.
 *
 *   remember(entry)       the viewer (artifact_viewer.js) keeps {chat, id, mode, version, fullscreen} in this tab's
 *                         sessionStorage. Never in the address bar or the history: no key, no frame address, only
 *                         the artifact's id, which opens nothing by itself (the engine checks the session)
 *   forget(id)            the user closed it, another took its place or the chat changed
 *   startRestore(open)    at start-up: when the first chat the tab shows is the remembered one, open(entry) brings
 *                         the artifact back (reopenArtifact); another chat drops the entry. An artifact that no
 *                         longer exists, or that this account may no longer open, is dropped without a word
 *
 * One entry per tab: another tab keeps its own, and closing the tab forgets it.
 */

import { appState } from "../state/app_state.js";

export const RESTORE_KEY = "carlegid.artifactOpen";
const ID = /^[A-Za-z0-9_-]{1,80}$/;                     // = artifacts_sidebar.js ARTIFACTS_HASH_PATTERN
const CHAT = /^[A-Za-z0-9_-]{1,128}$/;

/** @typedef {{chat: string, id: string, mode: string, version: number|null, fullscreen: boolean}} OpenArtifact */

function store() {
  try { return typeof sessionStorage === "undefined" ? null : sessionStorage; } catch (_) { return null; }   // storage off
}

/** The entry of this tab, checked (null: none, or not one of ours). @returns {OpenArtifact|null} */
export function remembered() {
  let entry = null;
  try { entry = JSON.parse(store()?.getItem(RESTORE_KEY) || "null"); } catch (_) { return null; }
  if (!entry || typeof entry !== "object" || !ID.test(String(entry.id)) || !CHAT.test(String(entry.chat))) return null;
  return { chat: String(entry.chat), id: String(entry.id), mode: entry.mode === "code" ? "code" : "preview",
    version: Number.isInteger(entry.version) && entry.version > 0 ? entry.version : null, fullscreen: entry.fullscreen === true };
}

/** Keeps the artifact open beside `chat` (written only when it changed). @param {Partial<OpenArtifact>} entry */
export function remember({ chat, id, mode = "preview", version = null, fullscreen = false }) {
  const kept = store();
  if (!kept || !CHAT.test(String(chat)) || !ID.test(String(id))) return;
  const text = JSON.stringify({ chat: String(chat), id: String(id), mode: mode === "code" ? "code" : "preview",
    version: Number.isInteger(version) && Number(version) > 0 ? version : null, fullscreen: fullscreen === true });
  try { if (kept.getItem(RESTORE_KEY) !== text) kept.setItem(RESTORE_KEY, text); } catch (_) { /* full or off: not kept */ }
}

/** Drops the entry of artifact `id` (any entry when id is empty). @param {string} [id] */
export function forget(id = "") {
  const kept = store();
  if (!kept) return;
  if (id && remembered()?.id !== String(id)) return;
  try { kept.removeItem(RESTORE_KEY); } catch (_) { /* off */ }
}

/**
 * Waits for the first chat the tab shows: the remembered one -> open(entry), any other -> the entry goes.
 * @param {(entry: OpenArtifact) => any} open
 */
export function startRestore(open) {
  const entry = remembered();
  if (!entry) return;
  let done = false;
  const check = (/** @type {any} */ chat) => {
    if (done || !chat) return;
    done = true;
    if (String(chat) === entry.chat) open(entry);
    else forget(entry.id);
  };
  appState.on("currentConversationId", check);
  check(appState.get("currentConversationId"));
}
