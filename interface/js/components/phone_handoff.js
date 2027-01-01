/**
 * The same chat on the phone (RG-10, integrations.telegram.continue_on_phone, off by default; the owner only).
 *
 * "Continue on the phone" in the chat menu binds the open chat to the paired Telegram account: the turn running now is
 * streamed there at once and so is every later turn of the chat; a reply written on the phone continues this chat.
 * While the chat on screen is bound, this module asks every few seconds whether a turn runs in it (GET .../busy, the
 * page visible and nothing followed already) and, when one does, the chat follows it live as after a reload
 * (chat_controller.js, the "carlegid:turn-elsewhere" event). "Back to the PC only" (or /pc on the phone) ends the bind.
 * With the switch off nothing here runs: the menu entry is not built and no request is made.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { showToast } from "./toast.js";

const WATCH_MS = 3_000;                  // how soon the PC notices a reply written on the phone
const RECHECK_TICKS = 20;               // the bind itself read again every 20 ticks
const bound = new Set();                 // chats bound to the phone, as the engine last said
let timer = null;
let watched = null;
let watchedClient = null;

/** True when the configuration offers "Continue on the phone". */
export function phoneOffered() {
  return Boolean(appState.get("config")?.continue_on_phone);
}

/** The menu entry of a chat: "Continue on the phone" or, bound, "Back to the PC only"; null when not offered. */
export function phoneMenuAction(client, conversation, action) {
  if (!phoneOffered() || !conversation?.id || conversation.temporary) return null;
  const on = bound.has(conversation.id);
  return action(on ? t("Back to the PC only") : t("Continue on the phone"), on ? "computer" : "export",
    () => setPhone(client, conversation.id, !on));
}

async function setPhone(client, conversationId, on) {
  try {
    const status = await client.setPhoneHandoff(conversationId, on);
    remember(conversationId, status);
    showToast(status.bound ? t("This chat now continues on your phone (Telegram): the answer streams there")
      : t("This chat is back on the PC only"));
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

function remember(conversationId, status) {
  if (status?.bound) bound.add(conversationId); else bound.delete(conversationId);
  follow(appState.get("currentConversationId"));
}

/** Follows the chat on screen while it is bound: a turn started on the phone is shown live. */
function follow(conversationId) {
  const wanted = conversationId && bound.has(conversationId) ? conversationId : null;
  if (wanted === watched) return;
  clearInterval(timer);
  timer = null;
  watched = wanted;
  if (!wanted) return;
  let ticks = 0;
  timer = setInterval(async () => {
    if (document.hidden || appState.get("busy") || appState.get("currentConversationId") !== wanted) return;
    try {
      ticks += 1;
      if (ticks % RECHECK_TICKS === 0) {     // /pc on the phone ends the bind: noticed within a minute
        remember(wanted, await watchedClient.phoneHandoff(wanted));
        if (watched !== wanted) return;
      }
      const { busy } = await watchedClient.busy(wanted);
      if (busy) window.dispatchEvent(new CustomEvent("carlegid:turn-elsewhere", { detail: { conversationId: wanted } }));
    } catch (_) { /* the engine restarting: asked again at the next tick */ }
  }, WATCH_MS);
}

/** Started with the top bar: the bind of each chat opened is read once (only with the switch on). */
export function startPhoneHandoff(client) {
  watchedClient = client;
  const check = async () => {
    const id = appState.get("currentConversationId");
    if (!phoneOffered() || !id) { follow(null); return; }
    try {
      remember(id, await client.phoneHandoff(id));
    } catch (_) {
      follow(null);
    }
  };
  appState.on("currentConversationId", check);
  appState.on("config", check);
  check();
}
