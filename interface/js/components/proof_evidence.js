/**
 * PC-8 part C: what the delivery shows beyond the tests (engine/coding/verification/delivery_evidence.py), as rows
 * of the Proof section of the delivery report and of the Run page:
 *
 *   proof.reproduction     PC-8.6: the bug's reproduction on the old and on the new code, or what blocked it
 *   proof.targeted_checks  PC-8.7: the checks on the callers and contracts the patch can break, per kind of change
 *   proof.tests_edited     PC-8.7: the existing tests the agent edited, and why in its own words
 *   proof.frontend_qa      PC-8.14: a frontend change's user path in the browser before and after it: the steps'
 *                          outcomes, console errors and the two screenshots
 *
 *   proofEvidenceRows(proof, { client })   rows for the Proof section ([] when the proof has none of them); the
 *                                          client turns the screenshots' file records into addresses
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

const PATH_SOURCES = {
  declared: mark("declared in CarlEgid.md"),
  derived: mark("taken from the change"),
  frontend_qa: mark("proposed by Frontend QA"),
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
    not_proven: ["warn", t("Reproduction: not proven fixed, the failing test did not run and pass after ({reason})",
      { reason: repro.not_run || "?" })],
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

function screenshot(file, client) {
  if (!file || !file.url || !client) return null;
  const url = client.fileUrl(file);
  const image = el("img.verification-screenshot",
    { src: url, alt: t("Screenshot of the app"), title: t("Open the screenshot") });
  image.addEventListener("click", () => window.open(url, "_blank", "noopener"));
  return image;
}

function stepText(step) {
  const detail = step.detail ? ` (${step.detail})` : "";
  return `${step.ok ? "✓" : "✗"} ${step.action} ${step.target || ""} ${step.text || ""}${detail}`;
}

function sideDetails(title, side, client) {
  if (!side) return null;
  const steps = (side.steps || []).map((step) => el(`li.${step.ok ? "ok" : "bad"}`, { text: stepText(step) }));
  const errors = [...(side.exceptions || []), ...(side.console_errors || [])];
  const problem = side.not_run || side.failure;
  return el("details.delivery-repo", {}, [
    el("summary", { text: title }),
    problem ? el("div.verification-row.muted", { text: problem }) : null,
    steps.length ? el("ul.verification-list", {}, steps) : null,
    errors.length
      ? el("div.verification-row.warn", { text: `${t("Console errors")}: ${errors.slice(0, 6).join(" · ")}` })
      : null,
    screenshot(side.screenshot, client),
  ]);
}

function frontendRows(qa, client) {
  if (!qa) return [];
  const notRun = el("div.verification-row.muted",
    { text: t("Browser check not run: {reason}", { reason: qa.not_run || "?" }) });
  if (qa.outcome === "not_run" && !qa.path) return [notRun];
  const failed = ((qa.after || {}).steps || []).find((step) => !step.ok);
  const detail = failed ? `${failed.action} ${failed.target || failed.text}: ${failed.detail}`
    : (qa.after || {}).failure || "?";
  const outcome = qa.outcome === "passed"
    ? el("div.verification-row.ok", { text: t("The path works after the change") })
    : qa.outcome === "failed"
      ? el("div.verification-row.bad", { text: t("The path fails after the change: {detail}", { detail }) })
      : notRun;
  const source = PATH_SOURCES[qa.source] ? t(PATH_SOURCES[qa.source]) : qa.source || "";
  return [
    el("div.verification-row",
      { text: t("User path in the browser ({source}): {path}", { source, path: qa.path || "" }) }),
    outcome,
    sideDetails(t("Before the change"), qa.before, client),
    sideDetails(t("After the change"), qa.after, client),
  ];
}

/**
 * @param {object|undefined} proof card.proof
 * @param {{client?: object}} context
 */
export function proofEvidenceRows(proof, context = {}) {
  if (!proof) return [];
  return [...reproductionRows(proof.reproduction), ...targetedRows(proof.targeted_checks),
    ...testsEditedRows(proof.tests_edited), ...frontendRows(proof.frontend_qa, context.client)];
}
