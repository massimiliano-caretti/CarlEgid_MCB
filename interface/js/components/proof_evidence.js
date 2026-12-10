/**
 * PC-8 part C: what the delivery shows beyond the tests (engine/coding/verification/delivery_evidence.py), as rows
 * of the Proof section of the delivery report and of the Run page:
 *
 *   proof.reproduction   PC-8.6: the bug's reproduction on the old and on the new code, or what blocked it
 *
 *   proofEvidenceRows(proof, { client })   rows for the Proof section ([] when the proof has none of them)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const BLOCKER_LABELS = {
  data: mark("missing data"),
  platform: mark("another platform"),
  timing: mark("timing"),
  service: mark("a service that cannot be reached"),
};

function outputDetails(title, text) {
  if (!text) return null;
  return el("details.delivery-repo", {}, [el("summary", { text: title }), el("pre.run-command", { text })]);
}

function reproductionRows(repro) {
  if (!repro || !repro.verdict) return [];
  const test = repro.test || "";
  const before = repro.before || {};
  const after = repro.after || {};
  const blockers = repro.blockers || [];
  const kinds = [...new Set(blockers.map((item) => (BLOCKER_LABELS[item.kind] ? t(BLOCKER_LABELS[item.kind]) : "")))]
    .filter(Boolean);
  const verdict = {
    fixed: ["ok", t("Reproduction: fails before the change, passes after ({test})", { test })],
    not_fixed: ["bad", t("Reproduction: still fails after the change ({test})", { test })],
    not_reproduced: ["warn",
      t("Reproduction: passes on the old code too, the bug was not reproduced ({test})", { test })],
    wrong_failure: ["warn", t("Reproduction: fails on the old code for another reason ({reason})",
      { reason: before.reason || "?" })],
    blocked: ["warn", t("Not reproduced here, it depends on: {blockers}",
      { blockers: kinds.join(", ") || blockers.map((item) => item.text).join("; ") })],
    not_run: ["muted", t("Reproduction not run: {reason}", { reason: repro.not_run || "?" })],
  }[repro.verdict];
  if (!verdict) return [];
  return [
    el(`div.verification-row.${verdict[0]}`, { text: verdict[1] }),
    ...blockers.slice(0, 6).map((item) => el("div.verification-row.muted.verification-quote", { text: item.text })),
    repro.observed && repro.verdict !== "fixed"
      ? el("div.verification-row.muted", { text: t("Observed: {text}", { text: repro.observed }) }) : null,
    outputDetails(t("Before the change"), before.failure),
    outputDetails(t("After the change"), after.failure),
  ];
}

/**
 * @param {object|undefined} proof card.proof
 * @param {{client?: object}} _context
 */
export function proofEvidenceRows(proof, _context = {}) {
  if (!proof) return [];
  return [...reproductionRows(proof.reproduction)];
}
