// @ts-check
/**
 * Merge of the chat's isolated runs from a run's card (SG-7, engine/agents/delegation/run_merge.py). A ready run whose
 * chat holds other ready runs for the same project offers "Merge with the other ready runs": after the usual
 * permission dialog the engine merges them one at a time (conflicts resolved keeping both changes, the touched files'
 * tests after each, a run that breaks them undone) and the card shows the report: merged, merged with resolved
 * conflicts (each file and how), left for you (why, with the conflict). One restore point undoes the whole merge.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** @type {Record<string, string>} */
const OUTCOME_LABELS = {
  merged: mark("merged"), merged_resolved: mark("merged, conflicts resolved"), left: mark("left for you"),
};
/** @type {Record<string, string>} the engine's words (engine/coding/run_merge/report.py), translated here */
const HOW_LABELS = {
  "applied as is": mark("applied as is"), "3-way merge (git)": mark("3-way merge (git)"),
  "3-way merge": mark("3-way merge"), "union of keys": mark("union of keys"), "union of lines": mark("union of lines"),
  "rebuilt by the project's command": mark("rebuilt by the project's command"),
  "resolved by the model, both intents kept": mark("resolved by the model, both intents kept"),
};

/**
 * @param {any} outcome one run of the report
 * @param {string} field "reason" | "note" | "tests"
 */
function engineText(outcome, field) {
  return outcome[field] ? tEngine(outcome[field], outcome[`${field}_key`], outcome[`${field}_params`]) : "";
}

/** @param {any} outcome */
function renderOutcome(outcome) {
  const files = (outcome.files || []).map((/** @type {any} */ file) => `${file.path}: ${t(HOW_LABELS[file.how] || file.how)}`);
  const tests = engineText(outcome, "tests");
  const note = engineText(outcome, "note");
  const reason = engineText(outcome, "reason");
  return el(`div.arena-attempt.arena-merge-run.${outcome.status}`, {}, [
    el("div.arena-attempt-head", {}, [
      el("span.arena-number", { text: String(outcome.task || "").slice(0, 140) }),
      el(`span.arena-badge${outcome.status === "left" ? ".left" : ""}`, {
        text: t(OUTCOME_LABELS[outcome.status] || outcome.status) }),
    ]),
    files.length ? el("div.arena-files.muted", { text: files.join(" · ") }) : null,
    tests ? el("div.arena-facts.muted", { text: t("Tests: {tests}", { tests }) }) : null,
    note ? el("p.muted", { text: note }) : null,
    reason ? el("p.arena-error", { text: reason }) : null,
    outcome.conflict ? el("pre.arena-diff", { text: outcome.conflict }) : null,
  ]);
}

/** @param {any} report the merge report (engine/coding/run_merge/report.py MergeReport.to_dict) */
export function renderMergeReport(report) {
  const outcomes = report?.outcomes || [];
  const merged = outcomes.filter((/** @type {any} */ outcome) => outcome.status !== "left").length;
  return el("div.arena-merge-report", {}, [
    el("strong", { text: t("Merge report") }),
    el("p.muted", { text: t("{merged} of {count} runs merged, one at a time", { merged, count: outcomes.length }) }),
    ...outcomes.map(renderOutcome),
    merged && report.checkpoint_id != null
      ? el("p.muted", { text: t("Restore point {checkpoint}: \"Undo changes\" reverts the whole merge.",
        { checkpoint: report.checkpoint_id }) })
      : null,
  ]);
}
