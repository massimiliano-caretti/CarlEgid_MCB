// @ts-check
/**
 * The integrated patch of a project on the agents board (PC-8 A1), drawn by the projects panel
 * (agents_map_projects.js): its state, its integration checks and the decision on it.
 *
 *   ready      a diff is available; the line under it says whether the project's tests ran on exactly that
 *              combination (engine/agents/projects/checks.py): verified, partial (only failures the base has too),
 *              failed (a new failure), not verified (no tests, zero run, a timeout, off, stopped), or checking now
 *   runs       each run of the checks: combined change, base, the recorded reproduction on both (red -> green)
 *   apply      "Apply…" only on a verified patch; any other one is "Apply unverified…", whose dialog says so before
 *              anything is written ({confirm, unverified: true}); "Run the checks again" when they are not running
 *   stale      the checks no longer hold (a rebase, the base pinned again, an applied file edited since: the
 *              project's "proof", checks.recheck): which files and which checks to run again
 *   conflicts  listed, never combined; two tasks that changed the same file get "Rebase and retry"
 *   outcome    on the card: what the recorded evidence supports (engine/agents/projects/outcome.py), from
 *              "reproduced and fixed" (a measured red -> green) down to "checks missing", "partial" and "failed";
 *              the evidence behind it in its tooltip
 *   base       the one snapshot every worker starts from (engine/agents/projects/base.py): its commit, the local
 *              changes it includes and how often it changed (each change is in the log); or that it is not pinned
 *   hunks      "Choose hunks…": only part of the patch, from the review's hunks (agents_map_hunks.js, PC-8.13); a
 *              part is always applied as unverified, and the line under the applied patch says how much of it
 *   undo       "Undo…" on an applied patch: back to its restore point, the patch ready again (agents_map_hunks.js)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { openHunks, undoPatch } from "./agents_map_hunks.js";

/** The later tasks of the patch's clashes, once each @param {any} patch @returns {string[]} */
export function rebaseTargets(patch) {
  const clashes = Array.isArray(patch?.clashes) ? patch.clashes : [];
  return [...new Set(clashes.map((/** @type {any} */ item) => String(item?.later || "")).filter(Boolean))];
}

/** The checks' state of a patch: verified | partial | failed | running | unverified @param {any} patch */
export function checksState(patch) {
  const state = String(patch?.checks?.state || "");
  return ["verified", "partial", "failed", "running"].includes(state) ? state : "unverified";
}

/** One line on the checks @param {any} patch */
export function checksLine(patch) {
  const why = String(patch?.checks?.why || "");
  const lines = {
    verified: t("Verified: the project's tests pass on exactly this combination"),
    partial: t("Partly verified: the only failures are ones the base has too"),
    failed: t("Not verified: a test fails on this combination that passes without it"),
    running: t("Checking: the project's tests run on exactly this combination"),
    unverified: t("Not verified: nothing proved this combination works"),
  };
  const line = lines[checksState(patch)];
  return why && checksState(patch) !== "running" ? `${line} (${why})` : line;
}

/** "combined change: 12 passed, 0 failing" per run @param {any} patch @returns {string[]} */
export function runLines(patch) {
  const names = { "combined change": t("combined change"), base: t("base"),
    "reproduction on the combined change": t("reproduction on the combined change"),
    "reproduction on the base": t("reproduction on the base") };
  const runs = Array.isArray(patch?.checks?.runs) ? patch.checks.runs : [];
  return runs.filter((/** @type {any} */ row) => row?.ran).map((/** @type {any} */ row) => [
    `${names[row.what] || row.what}:`,
    t("{passed} passed, {failing} failing", { passed: row.passed || 0,
      failing: (row.failed || 0) + (row.errors || 0) }),
    row.timed_out ? t("timed out") : ""].filter(Boolean).join(" "));
}

/** The outcome's words: "Plausible fix: why" ("" = nothing to judge yet) @param {any} project */
export function outcomeLine(project) {
  const found = project?.outcome || {};
  const labels = {
    reproduced_fixed: t("Reproduced and fixed"), plausible_fix: t("Plausible fix (not reproduced first)"),
    pre_existing_failures: t("Pre-existing test failures"), checks_missing: t("Checks missing (nothing proven)"),
    partial: t("Partial (not every task finished)"), failed: t("Failed"),
  };
  const label = labels[found.level];
  return label ? (found.why ? `${label}: ${found.why}` : label) : "";
}

/** @param {any} project */
export function outcomeView(project) {
  const line = outcomeLine(project);
  if (!line) return null;
  const evidence = Array.isArray(project.outcome.evidence) ? project.outcome.evidence : [];
  return el(`p.agp-outcome.${project.outcome.level}`, { role: "status", text: line,
    title: evidence.length ? `${t("Evidence")}: ${evidence.join("; ")}` : t("What the recorded evidence supports") });
}

/** The base line: what every worker starts from @param {any} detail @returns {string} */
export function baseLine(detail) {
  const base = detail?.integration?.base;
  if (!base || typeof base !== "object") return "";
  if (base.kind !== "git" || !base.commit) {
    return t("Not pinned: each worker copies the folder as it finds it ({why})", { why: base.note || "" });
  }
  const local = Array.isArray(base.local) ? base.local : [];
  const changes = Array.isArray(base.history) ? base.history.length : 0;
  return [t("Every worker starts from commit {commit}", { commit: String(base.commit).slice(0, 10) }),
    local.length ? t("local changes included: {files}", { files: local.slice(0, 6).join(", ")
      + (local.length > 6 ? ` +${local.length - 6}` : "") }) : t("no local changes"),
    changes ? t("the base changed {count} time(s): see the log", { count: changes }) : ""].filter(Boolean).join(" · ");
}

/** @param {any} detail */
export function baseView(detail) {
  const line = baseLine(detail);
  return line ? el("p.agb-facts.agp-base", { title: t("The snapshot every worker of this project starts from"),
    text: line }) : null;
}

/**
 * The patch section.
 * @param {any} detail
 * @param {{act: (id: string, action: string, body?: any) => any}} panel
 */
export function patchView(detail, panel) {
  const patch = detail.integration || {};
  if (!patch.status || patch.status === "none") return null;
  const files = (patch.files || []).map((/** @type {any} */ file) => el("span.agb-chip.agp-file", { text: file.path }));
  const lines = {
    ready: t("{count} file(s) ready: nothing reaches your folder before you apply", { count: patch.file_count || 0 }),
    conflict: t("Not combined: the tasks' changes conflict"), applied: t("Applied, with a restore point"),
    discarded: t("Discarded"), error: t("The patch could not be prepared"),
  };
  const state = checksState(patch);
  const ready = patch.status === "ready";
  const runs = ready ? runLines(patch) : [];
  const held = detail.proof || {};
  const stale = held.state === "stale";
  return el(`div.agp-patch.${patch.status}`, { role: "group", "aria-label": t("Integrated patch") }, [
    el("p.agp-patch-line", { text: lines[patch.status] || patch.status }),
    ready ? el(`p.agp-checks.${state}`, { text: checksLine(patch) }) : null,
    runs.length ? el("ul.agp-runs", {}, runs.map((line) => el("li", { text: line }))) : null,
    stale ? el("p.agp-checks.failed.agp-stale", { role: "status", text: t("The checks no longer hold: {why}",
      { why: [held.why, ...(held.changed || [])].filter(Boolean).join("; ") }) }) : null,
    stale && (held.rerun || []).length ? el("ul.agp-runs.agp-rerun", { "aria-label": t("Checks to run again") },
      held.rerun.map((/** @type {string} */ item) => el("li", { text: t("Run again: {check}", { check: item }) })))
      : null,
    patch.partial?.hunks ? el("p.agp-checks.unverified.agp-partial", {
      text: t("Applied in part: {hunks} of {total} hunks (unverified)",
        { hunks: patch.partial.hunks, total: patch.partial.of }) }) : null,
    files.length ? el("div.agb-chips", {}, files) : null,
    ...(patch.conflicts || []).map((/** @type {string} */ line) => el("p.agp-why", { text: line })),
    rebaseTargets(patch).length ? el("div.agb-actions", {}, rebaseTargets(patch).map((later) =>
      el("button.agm-button.primary", { type: "button", text: t("Rebase and retry {task}", { task: later }),
        title: t("Run {task} again on top of the other task's changes; the other tasks keep their results",
          { task: later }),
        onclick: () => panel.act(detail.id, `tasks/${later}/rebase`) }))) : null,
    ready ? el("div.agb-actions", {}, [
      state === "verified"
        ? el("button.agm-button.primary", { type: "button", text: t("Apply…"),
          onclick: () => applyPatch(detail, panel, false) })
        : el("button.agm-button.danger", { type: "button", text: t("Apply unverified…"),
          title: t("Nothing proved this combination works: you decide"),
          onclick: () => applyPatch(detail, panel, true) }),
      state !== "running" && !detail.running ? el("button.agm-button", { type: "button",
        text: t("Run the checks again"), onclick: () => panel.act(detail.id, "checks") }) : null,
      el("button.agm-button", { type: "button", text: t("Choose hunks…"),
        title: t("See the diff and apply only the hunks you choose"), onclick: () => openHunks(detail, panel) }),
      el("button.agm-button", { type: "button", text: t("Discard"), onclick: () => panel.act(detail.id, "discard") }),
    ]) : null,
    patch.status === "applied" && patch.checkpoint ? el("div.agb-actions", {}, [
      el("button.agm-button.danger", { type: "button", text: t("Undo…"),
        title: t("Put the files back as they were before the patch; the patch stays ready"),
        onclick: () => undoPatch(detail, panel) })]) : null,
  ]);
}

/**
 * Apply after the confirmation that names the files (and, unverified, says so first).
 * @param {any} detail @param {{act: (id: string, action: string, body?: any) => any}} panel @param {boolean} unverified
 */
export async function applyPatch(detail, panel, unverified) {
  const files = (detail.integration?.files || []).map((/** @type {any} */ file) => file.path).join(", ");
  const question = t("These files will be written into {folder}, with a restore point first: {files}",
    { folder: detail.folder || "", files });
  const yes = unverified
    ? await confirmDialog(t("Apply an UNVERIFIED patch"),
      `${checksLine(detail.integration)}. ${question}`, t("Apply unverified"))
    : await confirmDialog(t("Apply the integrated patch"), question, t("Apply"));
  if (yes) await panel.act(detail.id, "apply", unverified ? { confirm: true, unverified: true } : { confirm: true });
}
