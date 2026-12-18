// @ts-check
/**
 * Away mode of the open chat (SG-9, engine/agents/away/): a small banner above the chat, never inside the chat bar.
 *
 *   away        "Away mode: CarlEgid goes on alone ..." with the count of what waits and "I'm back"
 *   back        what was held while the user was away: the return card (away_card.js, loaded only then)
 *   neither     nothing shown
 *
 * The engine switches the mode from the user's own words ("vado via, procedi") or from the chat menu's entry
 * ("I'm away: hold the questions" / "I'm back", awayMenuAction). The state is read when a chat opens and when a turn
 * starts or ends (GET /api/chat/{id}/away); a temporary chat has no away mode. Loaded with the app shell, after
 * start-up.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const STYLE_ID = "away-style";
const START_DELAY_MS = 1200;             // a turn just started: the engine has read the message by then
/** @type {Map<string, any>} */
const states = new Map();                // chat id -> the last state the engine gave
/** @type {any} */
let client = null;

/** The stylesheet, inserted once (a failure leaves the banner unstyled, never broken). */
function loadStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head?.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/away.css" }));
}

const path = (/** @type {string} */ id) => `/api/chat/${encodeURIComponent(id)}/away`;
const openChatId = () => appState.get("currentConversationId") || null;
const temporary = () => Boolean(appState.get("temporaryChat") || appState.get("currentConversation")?.temporary);

// ---------------------------------------------------------------------------
// The state and the switch
// ---------------------------------------------------------------------------

/** Reads the chat's state from the engine and redraws the banner when the chat is still the open one. */
export async function refreshAway(/** @type {string | null} */ conversationId = openChatId()) {
  if (!client || !conversationId || temporary()) return render(null, null);
  try {
    const state = await client.request(path(conversationId));
    states.set(conversationId, state);
    if (conversationId === openChatId()) render(conversationId, state);
  } catch (_) { /* the banner is a help: the chat works without it */ }
}

/** The chat menu's switch. */
export async function setAway(/** @type {string} */ conversationId, /** @type {boolean} */ away) {
  try {
    const state = await client.request(path(conversationId), { method: "PUT", body: { away } });
    states.set(conversationId, state);
    if (conversationId === openChatId()) render(conversationId, state);
    if (away) showToast(t("Away mode on: questions and risky actions will wait for your return."));
  } catch (error) {
    showToast(/** @type {Error} */ (error).message, { error: true });
  }
}

/** The entry of the chat menu (sidebar.js openItemMenu): "I'm away: hold the questions" or "I'm back". */
export function awayMenuAction(/** @type {any} */ conversation, /** @type {Function} */ action) {
  if (!client || !conversation?.id || conversation.temporary || conversation.read_only) return null;
  const away = Boolean(states.get(conversation.id)?.away);
  return action(away ? t("I'm back") : t("I'm away: hold the questions"), "computer", () => setAway(conversation.id, !away));
}

// ---------------------------------------------------------------------------
// The banner
// ---------------------------------------------------------------------------

/**
 * @param {string | null} conversationId
 * @param {any} state  {away, since, via, items}
 */
function render(conversationId, state) {
  const box = document.getElementById("away-banner");
  if (!box) return;
  const items = Array.isArray(state?.items) ? state.items : [];
  if (!conversationId || !state || (!state.away && !items.length)) {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  loadStyle();
  box.hidden = false;
  if (state.away) {
    box.replaceChildren(el("div.away-line", { role: "status" }, [
      el("span.away-mark", { text: "⏸", "aria-hidden": "true" }),
      el("span.away-text", { text: t("Away mode: CarlEgid goes on alone. Questions and risky actions wait for your return.") }),
      items.length ? el("span.away-count", { text: t("{count} waiting", { count: items.length }) }) : null,
      el("button.button.small.away-back", { text: t("I'm back"), onclick: () => setAway(conversationId, false) }),
    ]));
    return;
  }
  import("./away_card.js").then((m) => {
    if (conversationId !== openChatId()) return;
    box.replaceChildren(m.renderAwayCard(conversationId, items, {
      client,
      send: (/** @type {string} */ text) => globalThis.window?.dispatchEvent?.(new CustomEvent("carlegid:send", { detail: { text } })),
      done: () => refreshAway(conversationId),
    }));
  }).catch(() => { box.hidden = true; });
}

/** Once, from the app shell: the banner follows the open chat and its turns. */
export function startAwayBanner(/** @type {any} */ sidebar) {
  client = sidebar.client;
  sidebar.handlers.awayAction = awayMenuAction;
  appState.on("currentConversationId", () => refreshAway());
  let wasBusy = Boolean(appState.get("busy"));
  appState.on("busy", (/** @type {boolean} */ busy) => {
    if (Boolean(busy) === wasBusy) return;                           // only a turn starting or ending
    wasBusy = Boolean(busy);
    const id = openChatId();
    if (busy) setTimeout(() => refreshAway(id), START_DELAY_MS);    // "vado via, procedi" was just sent
    else refreshAway(id);
  });
  refreshAway();
}
