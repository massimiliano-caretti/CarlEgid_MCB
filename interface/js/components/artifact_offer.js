// @ts-check
/**
 * "Open as artifact" under a long answer (docs/ARTIFACTS.md §8; engine/assistant/artifacts/proactive.py): one click
 * makes the answer an artifact of the chat (a document, or the diagram / page / code / table the answer is) and opens
 * it in the panel beside the chat; the next clicks open the same artifact. Shown for a saved answer of a chat that
 * is not read-only, as long as OFFER_MIN_CHARS or OFFER_MIN_LINES (the engine's proactive.offerable), while the
 * runtime config's artifact_answer_offer is not false. turn_views.js (over its size limit) gets it through
 * message_buttons.js.
 *
 *   artifactOfferButton(client, messageId, text)   // a button, or null where it does not apply
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { openArtifact } from "./artifact_card.js";
import { showToast } from "./toast.js";

export const OFFER_MIN_CHARS = 1200;
export const OFFER_MIN_LINES = 30;

/**
 * True for an answer long enough to be offered as an artifact.
 * @param {string} text
 */
export function offerable(text) {
  const body = String(text || "").trim();
  return body.length >= OFFER_MIN_CHARS || body.split("\n").length >= OFFER_MIN_LINES;
}

/**
 * The "Open as artifact" button of an answer, or null where it does not apply.
 * @param {{request: (path: string, options?: any) => Promise<any>} | null | undefined} client
 * @param {string | null | undefined} messageId the saved answer's id
 * @param {string} text the answer's text
 * @param {{config?: any, conversationId?: string | null, readOnly?: boolean, open?: (client: any, id: string) => any,
 *          toast?: (message: string, options?: {error?: boolean}) => any}} [options] (tests)
 * @returns {HTMLButtonElement | null}
 */
export function artifactOfferButton(client, messageId, text, options = {}) {
  const config = "config" in options ? options.config : appState.get("config");
  const conversationId = "conversationId" in options ? options.conversationId : appState.get("currentConversationId");
  const readOnly = "readOnly" in options ? options.readOnly : Boolean(appState.get("currentConversation")?.read_only);
  const { open = openArtifact, toast = showToast } = options;
  if (!client || !messageId || !conversationId || readOnly || config?.artifact_answer_offer === false
      || !offerable(text)) return null;
  const label = t("Keep in the Showcase");
  const button = /** @type {HTMLButtonElement} */ (el("button.icon-button.artifact-offer",
    { type: "button", title: label, "aria-label": label }, [icon(ICONS.canvas)]));
  button.addEventListener("click", async () => {
    if (button.disabled) return;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const made = await client.request(`/api/conversations/${encodeURIComponent(String(conversationId))}/messages/`
        + `${encodeURIComponent(String(messageId))}/artifact`, { method: "POST" });
      await open(client, String(made.artifact_id));
    } catch (error) {
      toast(t("The answer could not go to the Showcase: {reason}", { reason: String(error?.message || error) }),
        { error: true });
    } finally {
      button.disabled = false;
      button.setAttribute("aria-busy", "false");
    }
  });
  return button;
}
