/**
 * A message written while CarlEgid works waits in the engine's queue (chat_controller.interject): next to it the bin takes
 * it back, and "send now" takes it back, stops the answer in progress and sends it as the next turn at once (the
 * owner, 2026-11-06, as in Codex). Once a safe point of the turn has read it, it is part of the answer: nothing to take.
 */

import { t } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { showToast } from "./components/toast.js";

/** The actions of a message, with "send now" and the bin when it is queued (`queued`: its handlers, else falsy);
 * `button` is turn_views' action button. Returns `actions`. */
export function appendQueuedActions(actions, queued, button) {
  if (!queued) return actions;
  actions.append(button("bolt", t("Send it now: stop the answer in progress"), queued.onSendNow),
    button("trash", t("Delete this queued message"), queued.onWithdraw));
  actions.classList.add("queued-actions");
  return actions;
}

/** @param {any} controller the ChatController; @param {{text: string, attachments: any[], view: any}} entry */
export async function withdrawQueued(controller, conversationId, entry, now) {
  let withdrawn = false;
  try {
    ({ withdrawn } = await controller.client.withdrawInterjection(conversationId, entry.text));
  } catch (_) { /* the turn ended meanwhile: the message is already in the chat */ }
  if (!withdrawn) {
    showToast(t("Already read: the message is part of the answer in progress"));
    return;
  }
  controller.pendingInterjections = controller.pendingInterjections.filter((item) => item !== entry);
  entry.view.root.remove();
  if (!now) {
    showToast(t("Queued message deleted"));
    return;
  }
  await controller.stop();
  await controller.waitUntilIdle();
  if (appState.get("currentConversationId") !== conversationId) {
    controller.composer.setText(entry.text);
    return;
  }
  await controller.send({ text: entry.text, attachments: entry.attachments });
}
