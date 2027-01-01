// @ts-check
/**
 * PC-8.13: the delivery state of a coding turn in the web interface, drawn from the engine's "delivery" (the Run
 * view's, engine/coding/verification/delivery_state.py) with the lines VS Code and the terminal draw too
 * (utils/delivery_lines.js), and the one undo of the whole delivery.
 *
 *   deliveryRows(delivery, { state })               verification rows: the checks to run again, the files changed
 *                                                   since, a part applied, the restore point (state: false = the
 *                                                   caller already says whether the checks hold)
 *   undoButton({ client, conversationId, checkpoint, onDone })   "Undo the turn" after a confirmation that names the
 *                                                   restore point (POST /api/editor/changes/{chat}/undo, the Changes
 *                                                   panel's own undo); null without a restore point
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import "../utils/delivery_lines.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const Lines = /** @type {any} */ (globalThis).CarlEgidDeliveryLines;

/** @param {any} delivery @param {{state?: boolean}} [options] @returns {HTMLElement[]} */
export function deliveryRows(delivery, options = {}) {
  return Lines.deliveryLines(delivery, t, options).flatMap((/** @type {any} */ line) => [
    el(`div.verification-row.${line.tone}.delivery-state`, { text: line.text }),
    line.items ? el("ul.delivery-rerun", { "aria-label": line.text },
      line.items.map((/** @type {string} */ item) => el("li", {}, [el("code", { text: item })]))) : null,
  ].filter(Boolean));
}

/**
 * @param {{client?: any, conversationId?: string, checkpoint?: number | null, onDone?: () => void}} options
 * @returns {HTMLElement | null}
 */
export function undoButton({ client, conversationId, checkpoint, onDone }) {
  if (!client || !conversationId || !checkpoint) return null;
  return el("button.button.small.danger", { text: t("Undo the turn"), onclick: async () => {
    const question = t("Undo every file change of turn #{id} (and of the turns after it)?", { id: checkpoint });
    if (!await confirmDialog(t("Undo the turn"), question, t("Undo the turn"), true)) return;
    try {
      const done = await client.undoTurn(conversationId, checkpoint);
      showToast(t("Files restored: {count}", { count: (done?.restored || []).length }));
      if (onDone) onDone();
    } catch (error) {
      showToast(String(/** @type {any} */ (error)?.message || error), { error: true });
    }
  } });
}
