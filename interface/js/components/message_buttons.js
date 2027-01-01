/**
 * The small buttons under a message of the chat (turn_views.js): an icon button, and the bin of a saved message
 * (ChatController.deleteMessage, chat_message_actions.js, asks for confirmation first).
 */

import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";

export { artifactOfferButton } from "./artifact_offer.js";       // "Open as artifact" under a long answer
export { replayButton } from "./replay_button.js";              // "Redo and compare" under a saved answer (SG-4)

export function actionButton(iconName, title, handler) {
  return el("button.icon-button", { title, "aria-label": title, onclick: handler }, [icon(ICONS[iconName])]);
}

/** The bin under a saved message; null where it does not apply (no handler, no id yet, a read-only chat). */
export function deleteButton(onDelete, messageId, role) {
  if (!onDelete || !messageId || appState.get("currentConversation")?.read_only) return null;
  return actionButton("trash", t("Delete this message"), () => onDelete(messageId, role));
}
