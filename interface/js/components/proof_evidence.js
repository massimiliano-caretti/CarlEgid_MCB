/**
 * PC-8 part C: what the delivery shows beyond the tests (engine/coding/verification/delivery_evidence.py), as rows
 * of the Proof section of the delivery report and of the Run page:
 *
 *   proof.reproduction     PC-8.6: the bug's reproduction on the old and on the new code, or what blocked it
 *   proof.targeted_checks  PC-8.7: the checks on the callers and contracts the patch can break, per kind of change
 *   proof.tests_edited     PC-8.7: the existing tests the agent edited, and why in its own words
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

const KIND_LABELS = { api: mark("API"), migration: mark("migration"), refactor: mark("refactor") };
const CHECK_LABELS = {
  compatibility: mark("Callers and contracts"),
  callers_tests: mark("Tests of the callers"),
  permissions: mark("Permissions"),
  recovery: mark("Recovery"),
  old_data: mark("Old data"),
  behaviour: mark("Preserved behaviour"),
};
const CHECK_TONES = { passed: "ok", failed: "bad", warning: "warn", covered: "muted", not_run: "muted" };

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

function checkStatus(row) {
  if (row.status === "passed") return row.count ? `${t("passed")} (${row.count})` : t("passed");
  if (row.status === "failed") return t("failed");
  if (row.status === "warning") return t("changed, no caller in the project breaks");
  if (row.status === "covered") return t("already run by the verification");
  return t("Not checked: {reason}", { reason: row.reason || t("not run") });
}

function targetedRows(result) {
  if (!result || !(result.checks || []).length) return [];
  const kinds = (result.kinds || []).map((kind) => (KIND_LABELS[kind] ? t(KIND_LABELS[kind]) : kind));
  const title = kinds.length ? `${t("Targeted checks")} (${kinds.join(", ")})` : t("Targeted checks");
  return [
    el("div.verification-row", { text: title }),
    ...result.checks.map((row) => el(`div.verification-row.${CHECK_TONES[row.status] || "muted"}`, {}, [
      el("strong", { text: t(CHECK_LABELS[row.check] || row.check) }), " ", el("span", { text: checkStatus(row) }),
      (row.items || []).length && row.status !== "passed"
        ? el("div.muted.verification-quote", { text: row.items.slice(0, 6).join(" · ") }) : null,
    ])),
  ];
}

function testsEditedRows(rows) {
  return (rows || []).map((row) => el(`div.verification-row.${row.reason || row.requested ? "muted" : "warn"}`, {}, [
    el("span", { text: t("Existing test edited: {file}", { file: row.file }) }),
    (row.tests || []).length ? el("code", { text: ` ${row.tests.join(", ")}` }) : null,
    el("div.muted.verification-quote", {
      text: row.reason
        ? (row.reason_source === "asked" ? t("Why, when asked: {reason}", { reason: row.reason })
          : t("Why: {reason}", { reason: row.reason }))
        : row.requested ? t("The request asked to change the tests") : t("No reason given by the agent"),
    }),
  ]));
}

/**
 * @param {object|undefined} proof card.proof
 * @param {{client?: object}} _context
 */
export function proofEvidenceRows(proof, _context = {}) {
  if (!proof) return [];
  return [...reproductionRows(proof.reproduction), ...targetedRows(proof.targeted_checks),
    ...testsEditedRows(proof.tests_edited)];
}
