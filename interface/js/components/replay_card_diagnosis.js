/**
 * From a diagnosis to a regression case (EV-2): the "diagnosis" card the engine puts on the answer of a turn that
 * diagnosed a past turn (diagnose_turn; engine/agents/runs/diagnosis/cause.py). Loaded on demand (turn_views.js lazy
 * cards), with the translations of the replay page catalog.
 *
 *   the cause class code named from the findings (tool failure, stale context, capability unavailable, wrong answer,
 *   unknown), "supported by the evidence" or "uncertain" (several classes, or none), and the evidence lines;
 *   "Pin as a regression case" / "Pin as an unseen case" pin the DIAGNOSED turn in the lab's ledger through SG-4's
 *   pin (POST /api/chat/{chat}/turns/{message}/pin, expect "better": a replay passes once it does better than the
 *   failure; EV-9's set). Nothing is pinned without this click.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const CAUSES = {
  tool_failure: () => t("Tool failure"), stale_context: () => t("Stale context"),
  capability_unavailable: () => t("Capability unavailable"), wrong_answer: () => t("Wrong answer"),
  unknown: () => t("Unknown cause"),
};
const causeName = (cause) => (CAUSES[cause] || CAUSES.unknown)();

/** The pin of the diagnosed turn: the note says what the diagnosis found (the ledger keeps it with the case). */
async function pin(client, file, set, buttons) {
  const note = `${t("Diagnosed")}: ${causeName(file.cause)} (${file.causation === "supported" ? t("supported") : t("uncertain")})`;
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await client.request(`/api/chat/${encodeURIComponent(file.chat_id)}/turns/${encodeURIComponent(file.message_id)}/pin`,
      { method: "POST", body: { expect: "better", note, set } });
    showToast(set === "unseen" ? t("Pinned as an unseen case") : t("Pinned to your regression suite"));
  } catch (error) {
    buttons.forEach((button) => { button.disabled = false; });
    showToast(error.message, { error: true });
  }
}

/** The "diagnosis" card (turn_views.js lazy cards). */
export async function fillCard(box, file, client) {
  await loadPageCatalog("replay");
  const supported = file.causation === "supported";
  box.append(
    el("p", {}, [el("strong", { text: `${t("Likely cause")}: ${causeName(file.cause)}` }),
      el("span.muted", { text: ` · ${supported ? t("supported by the evidence") : t("uncertain: the evidence does not settle it")}` })]),
  );
  if (file.request) box.append(el("p.muted", { text: `${t("Turn {n}", { n: file.turn })}: ${file.request}` }));
  if ((file.evidence || []).length) box.append(el("div.impact-items", {}, file.evidence.map((line) => el("code", { text: line }))));
  if ((file.also || []).length) {
    box.append(el("p.muted", { text: `${t("Also evidence of")}: ${file.also.map(causeName).join(", ")}` }));
  }
  if (!file.chat_id || !file.message_id) return;
  box.append(el("p.muted", { text: t("Keep this turn as a case of the lab? It passes once a replay does better than this failure.") }));
  const buttons = [];
  buttons.push(
    el("button.choice-chip.primary", { text: t("Pin as a regression case"), onclick: () => pin(client, file, "regression", buttons) }),
    el("button.choice-chip", { text: t("Pin as an unseen case"), onclick: () => pin(client, file, "unseen", buttons) }),
  );
  box.append(el("div.choice-chips", {}, buttons));
}
