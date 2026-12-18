/**
 * "Redo and compare" under a saved answer (SG-4): the same request runs again in a new chat and the two results are
 * compared side by side. Only the button is loaded with the chat: the dialog, the card and their translations load
 * on the first click (replay_card.js, i18n/pages/replay). Not on a read-only (shared) chat.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

/**
 * @param {any} client the engine client
 * @param {string | null | undefined} messageId the answer's saved id (none yet: no button)
 * @returns {HTMLElement | null}
 */
export function replayButton(client, messageId) {
  if (!client || !messageId || appState.get("currentConversation")?.read_only) return null;
  const title = t("Redo and compare");
  return el("button.icon-button", {
    title, "aria-label": title,
    onclick: async () => {
      const conversationId = appState.get("currentConversationId");
      if (!conversationId) return;
      const card = await import("./replay_card.js");
      await card.openReplayDialog(client, conversationId, messageId);
    },
  }, [icon(ICONS.compare)]);
}
