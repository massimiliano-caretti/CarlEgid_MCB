// @ts-check
/**
 * GRK-02: the tour of a change inside the delivery report card (components/run_view.js renderDeliveryReport), from
 * the engine's report["tour"] (engine/agents/review/tour.py, agent.delivery_tour: off, no tour and nothing here).
 *
 *   renderTour(tour)   the section "Tour of the change": base and head commit, then one closed step per group
 *                      (linked files first, then the other files by kind and folder). A step's summary says what it
 *                      holds (files, +/-, how many tests cover it, failing ones); opening it builds, once, its hunks
 *                      (each one scrolls the diff to itself), the tests covering it with their state, its checks and
 *                      exactly its diff (lines take inline comments like the repositories' diff). Previous / Next walk
 *                      the steps one at a time; arrow keys, Home and End move between the steps' summaries.
 *                      A tour a newer delivery replaced says so (and by which head); the newer card marks the
 *                      earlier ones on the open page at once (its "supersedes").
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { renderDiff } from "./arena_card.js";

const KIND_LABELS = /** @type {Record<string, string>} */ ({
  code: mark("Code"), tests: mark("Tests"), config: mark("Configuration"), styles: mark("Styles"),
  docs: mark("Documentation"), data: mark("Data"), other: mark("Other files"),
});
const STATUS_LABELS = /** @type {Record<string, string>} */ ({
  passed: mark("passes"), failed: mark("fails"), ran: mark("ran, outcome not told"),
  stale: mark("ran before the last change"), not_run: mark("not run"),
});
const STATUS_TONES = /** @type {Record<string, string>} */ ({ passed: "ok", failed: "bad", ran: "muted", stale: "warn", not_run: "warn" });

/** @param {any} value */
const short = (value) => String(value || "").slice(0, 8);

/** "path:12-18" of a hunk (its lines in the new file; a hunk that only removes lines: where they were). */
export function hunkLabel(/** @type {any} */ hunk) {
  const [start, count] = hunk.new || [0, 0];
  const end = start + Math.max(1, count) - 1;
  return `${hunk.file}:${end > start ? `${start}-${end}` : start}`;
}

/** The step's title: the file the others depend on, or the kind of files and their folder. */
export function groupTitle(/** @type {any} */ group) {
  const others = (group.files || []).length - 1;
  if (group.kind === "dependency") {
    return others === 1 ? t("{file} and 1 linked file", { file: group.anchor })
      : t("{file} and {count} linked files", { file: group.anchor, count: others });
  }
  return t("{kind} in {folder}", { kind: t(KIND_LABELS[group.file_kind] || KIND_LABELS.other), folder: group.folder || "." });
}

function groupFacts(/** @type {any} */ group) {
  const tests = group.tests || [];
  const failing = tests.filter((/** @type {any} */ row) => row.status === "failed").length;
  const covered = tests.length + (group.more_tests || 0);
  return [
    (group.files || []).length === 1 ? t("1 file") : t("{count} files", { count: (group.files || []).length }),
    `+${group.added || 0} −${group.removed || 0}`,
    covered ? (covered === 1 ? t("1 test covers it") : t("{count} tests cover it", { count: covered })) : t("no test covers it"),
    failing ? t("{count} failing", { count: failing }) : "",
  ].filter(Boolean).join(" · ");
}

/** The opened step: hunks, tests, checks and the step's own diff. */
function groupBody(/** @type {any} */ group) {
  const diff = renderDiff(group.diff || "", { commentable: { prefix: "" } });
  const starts = () => [...diff.children].filter((/** @type {any} */ line) => String(line.className).includes("hunk"));
  const hunks = (group.hunks || []).map((/** @type {any} */ hunk, /** @type {number} */ index) => el("li", {}, [
    el("button.verification-location", {
      text: hunkLabel(hunk), title: t("Show this hunk in the diff below"),
      onclick: () => {
        const start = /** @type {any} */ (starts()[index]);
        if (!start) return;
        start.setAttribute("tabindex", "-1");
        start.classList.add("tour-focus");
        start.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
        start.focus?.();
        setTimeout(() => start.classList.remove("tour-focus"), 1600);
      },
    }), " ",
    hunk.symbol ? el("code.muted", { text: hunk.symbol }) : null, " ",
    el("span.run-diffstat", {}, [el("span.ok", { text: `+${hunk.added}` }), " ", el("span.bad", { text: `−${hunk.removed}` })]),
  ]));
  const tests = (group.tests || []).map((/** @type {any} */ row) => el(`li.${STATUS_TONES[row.status] || "muted"}`, {}, [
    el("code", { text: row.test }), " ", el("span", { text: t(STATUS_LABELS[row.status] || STATUS_LABELS.not_run) }),
    row.reason ? el("div.muted.verification-quote", { text: row.reason }) : null,
  ]));
  const links = (group.links || []).map((/** @type {any} */ link) => el("li.muted", {
    text: link.via === "call" ? t("{from} calls {name} of {to}", link) : t("{from} imports {to}", link) }));
  return el("div.tour-body", {}, [
    links.length ? el("ul.tour-links", { "aria-label": t("How the files are linked") }, links) : null,
    el("div.verification-section-title", { text: t("Hunks") }),
    el("ul.tour-hunks", {}, hunks),
    el("div.verification-section-title", { text: t("Tests covering it") }),
    tests.length ? el("ul.tour-tests", {}, tests) : el("div.verification-row.warn", { text: t("No test covers these files") }),
    group.more_tests ? el("div.muted", { text: t("and {count} more tests", { count: group.more_tests }) }) : null,
    ...(group.checks || []).map((/** @type {any} */ check) => el(`div.verification-row.${check.kind === "finding" ? "bad" : "warn"}`, {
      text: `${check.file}${check.line ? `:${check.line}` : ""} ${check.text}` })),
    diff,
    group.truncated ? el("div.muted", { text: t("Diff cut: open the files to see the rest.") }) : null,
  ]);
}

/** @param {HTMLElement} root @param {any} by */
function markSuperseded(root, by) {
  if (root.querySelector(".tour-superseded")) return;
  root.classList.add("superseded");
  const head = short(by?.head);
  root.insertBefore(el("div.verification-row.warn.tour-superseded", { role: "status",
    text: head ? t("A newer delivery replaced this tour (head {head})", { head }) : t("A newer delivery replaced this tour") }),
  root.children[1] || null);
}

/**
 * @param {any} tour report["tour"]
 * @returns {HTMLElement | null}
 */
export function renderTour(tour) {
  const groups = Array.isArray(tour?.groups) ? tour.groups : [];
  if (!groups.length) return null;
  const root = el("div.verification-section.delivery-tour", { "data-tour-id": tour.id || "" });
  const counter = el("span.muted.tour-counter", { "aria-live": "polite" });
  /** @type {HTMLDetailsElement[]} */
  const steps = [];
  let current = -1;
  const show = (/** @type {number} */ index) => {
    current = Math.max(0, Math.min(steps.length - 1, index));
    steps.forEach((step, n) => { step.open = n === current; });
    counter.textContent = t("Step {n} of {total}", { n: current + 1, total: steps.length });
    /** @type {any} */ (steps[current].firstChild)?.focus?.();
  };
  groups.forEach((/** @type {any} */ group, /** @type {number} */ index) => {
    const summary = el("summary", {}, [el("span.tour-step", { text: String(index + 1) }), " ",
      el("strong", { text: groupTitle(group) }), " ", el("span.muted", { text: groupFacts(group) })]);
    const step = /** @type {HTMLDetailsElement} */ (el("details.delivery-repo.tour-group", { "data-group": group.id }, [summary]));
    let built = false;
    step.addEventListener("toggle", () => {
      if (step.open && !built) { built = true; step.append(groupBody(group)); }
      if (step.open) {
        current = index;
        counter.textContent = t("Step {n} of {total}", { n: index + 1, total: steps.length });
      }
    });
    steps.push(step);
  });
  const list = el("div.tour-steps", { role: "group", "aria-label": t("Tour of the change"),
    onkeydown: (/** @type {KeyboardEvent} */ event) => {
      const at = steps.findIndex((step) => step.firstChild === event.target);
      if (at < 0) return;
      const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: steps.length - 1 }[event.key];
      if (to === undefined || to < 0 || to >= steps.length) return;
      event.preventDefault();
      /** @type {any} */ (steps[to].firstChild)?.focus?.();
    } }, steps);
  const repos = (tour.repos || []).filter((/** @type {any} */ repo) => repo.git);
  root.append(
    el("div.verification-section-title", { text: t("Tour of the change") }),
    ...repos.map((/** @type {any} */ repo) => el("div.verification-row.muted.tour-commits", {
      text: `${repos.length > 1 ? `${repo.name}: ` : ""}${repo.base ? t("base {base}", { base: short(repo.base) }) : t("base unknown")} → ${t("head {head}", { head: short(repo.head) || "–" })}`,
    })),
    el("div.tour-nav", {}, [
      el("button.button.small", { text: t("Previous"), onclick: () => show(current - 1) }),
      el("button.button.small", { text: t("Next"), onclick: () => show(current + 1) }), " ", counter]),
    list,
  );
  if (tour.truncated) root.append(el("div.muted", { text: t("The tour shows part of the change: the diff was cut.") }));
  if (tour.superseded_by) markSuperseded(root, tour.superseded_by);
  const replaced = Array.isArray(tour.supersedes) ? tour.supersedes : [];
  if (replaced.length && typeof document.querySelectorAll === "function") {
    setTimeout(() => replaced.forEach((/** @type {string} */ id) => document.querySelectorAll(`[data-tour-id="${CSS.escape(id)}"]`)
      .forEach((node) => markSuperseded(/** @type {HTMLElement} */ (node), { id: tour.id, head: repos[0]?.head }))), 0);
  }
  return root;
}
