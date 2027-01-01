/**
 * The coding model proposal of Settings > Models and engines (engine/api/coding_model_proposal.py): a model the
 * coding bench measured on this computer that clearly beats the coding model in use, shown on the "coding" row with
 * both models' numbers on the same tasks, and Accept / Dismiss. Nothing changes until Accept, which writes
 * router.agent_model (a backup of settings.local.yaml first); Dismiss hides it until new bench results arrive.
 *
 *   POST /api/models-and-engines/coding-proposal/{id}/accept    the page again ({written, backup})
 *   POST /api/models-and-engines/coding-proposal/{id}/dismiss   the page again
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

/** "qwen3.5:9b: 11 of 28 tasks passed, 7 claimed done but failed, median 550 s per task" */
function sideText(side) {
  return t("{model}: {passed} of {tasks} tasks passed, {wrong} claimed done but failed, median {seconds} s per task", {
    model: side.model, passed: side.passed, tasks: side.tasks, wrong: side.false_done, seconds: Math.round(side.median_s) });
}

const gigabytes = (mb) => (mb / 1024).toFixed(1);

/**
 * The proposal's box for the coding row; `done(page)` draws the page the engine answers after Accept / Dismiss.
 * @param {any} proposal  the page's coding_proposal
 * @param {any} client
 * @param {(page: any) => Promise<void>} done
 */
export function codingProposalBox(proposal, client, done) {
  const act = async (action, button) => {
    button.disabled = true;
    try {
      const id = encodeURIComponent(String(proposal.id));
      const page = await client.request(`/api/models-and-engines/coding-proposal/${id}/${action}`, { method: "POST" });
      if (action === "accept") showToast(t("Coding model changed: {model}", { model: proposal.model }));
      await done(page);
    } catch (error) { button.disabled = false; showToast(error.message, { error: true }); }
  };
  const accept = el("button.button.small.primary", { text: t("Accept"), onclick: () => act("accept", accept) });
  const dismiss = el("button.button.small", { text: t("Dismiss"), onclick: () => act("dismiss", dismiss) });
  const dates = [...new Set([proposal.current.measured_at, proposal.candidate.measured_at].filter(Boolean))].join(", ");
  const fit = proposal.fit || {};
  return el("div.models-engines-proposal.models-engines-coding-proposal", {}, [
    el("p", { text: t("Measured on this computer: {model} solves more coding tasks than {current}.",
      { model: proposal.model, current: proposal.current.model }) }),
    el("p.muted", { text: sideText(proposal.candidate) }),
    el("p.muted", { text: sideText(proposal.current) }),
    el("p.muted", { text: t("Coding bench {suite} on the same {tasks} tasks, measured on {dates}.",
      { suite: proposal.suite, tasks: proposal.tasks, dates }) }),
    fit.needed_mb ? el("p.muted", { text: t("Fits this computer: about {needed} GB needed, {room} GB available (GPU and RAM).",
      { needed: gigabytes(fit.needed_mb), room: gigabytes(fit.gpu_mb + fit.ram_mb) }) }) : null,
    el("p.muted", { text: t("Accept makes it the coding model; a copy of the settings file is kept first.") }),
    el("div.row", {}, [accept, dismiss]),
  ].filter(Boolean));
}
