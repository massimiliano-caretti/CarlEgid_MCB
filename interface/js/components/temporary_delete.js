/**
 * "CANC" in the sidebar, beside the Temporary chat row under New chat, a word without an icon (the owner, 2026-11-24 and
 * 27/11): visible only while the open chat is temporary, one
 * click deletes it at once, with no confirmation (the engine's remove_temporary: its folder, every row of it and its
 * runs, the files it made), then a fresh empty temporary chat opens (the temporary mode stays on). When the engine's
 * check finds something that still names the chat, the toast lists it instead of claiming success.
 * Every end of a temporary chat dispatches the TEMPORARY_ENDED window event, so that an optional local add-on can end
 * its own temporary chats too (nothing listens when none is configured).
 */

import { appState } from "../state/app_state.js";
import { t } from "../i18n/index.js";
import { showToast } from "./toast.js";

export const TEMPORARY_ENDED = "carlegid:temporary-ended";

/** Tells the page that the temporary chat ended (CANC, or the temporary mode switched off). */
export function announceTemporaryEnded() {
  window.dispatchEvent(new CustomEvent(TEMPORARY_ENDED));
}

/** The places the engine reports after the deletion, as toast lines ("" when nothing is left). */
export function leftoverReport(result) {
  const places = [...(result?.left || []), ...(result?.outside || []).map((path) => t("not removed yet, tried again at the next cleanup: {path}", { path }))];
  return places.length ? t("Temporary chat deleted, but these still name it: {places}", { places: places.join("; ") }) : "";
}

export function enableTemporaryDelete(controller) {
  const button = document.getElementById("temporary-chat-delete");
  if (!button) return;
  // visible for the whole temporary mode (the toggle on), also before its first message, and in a temporary chat
  const render = () => { button.hidden = !(appState.get("temporaryChat") || appState.get("currentConversation")?.temporary); };
  button.addEventListener("click", async () => {
    const id = appState.get("currentConversationId");
    if (button.disabled) return;
    announceTemporaryEnded();
    if (!id) { await controller.newChat(); showToast(t("Temporary chat deleted")); return; }   // nothing saved yet
    button.disabled = true;
    try {
      const report = leftoverReport(await controller.client.deleteConversation(id));
      showToast(report || t("Temporary chat deleted"), { error: Boolean(report) });
      await controller.newChat();
    } catch (error) {
      showToast(error.message, { error: true });
    } finally {
      button.disabled = false;
      render();
    }
  });
  appState.on("currentConversation", render);
  let wasOn = Boolean(appState.get("temporaryChat"));
  appState.on("temporaryChat", () => {                    // the temporary mode switched off ends its chat
    const on = Boolean(appState.get("temporaryChat"));
    if (wasOn && !on) announceTemporaryEnded();
    wasOn = on;
    render();
  });
  render();
}
