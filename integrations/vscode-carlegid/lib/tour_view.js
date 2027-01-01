/**
 * GRK-02: the tour of a change in the VS Code delivery card (lib/render.js renderDeliveryCard), from the engine's
 * report["tour"] (engine/agents/review/tour.py, agent.delivery_tour: off, no tour and an empty string here). The same
 * steps as the web card (interface/js/components/delivery_tour.js) and the terminal (carlegid_cli/tour.py):
 *
 *   tourHtml(tour, t)   "Tour of the change": base and head commit, a note when a newer delivery replaced it, then one
 *                       closed <details> step per group (native keyboard: Tab and Enter / Space) whose summary says
 *                       what it holds; opened, its hunks (each opens the file at its first line: data-action
 *                       "open-file"), the tests covering it with their state, its checks and exactly its diff
 *
 * Every value from the engine is escaped. Pure module: no VS Code and no DOM dependency (tested with `node --test`);
 * in the webview it is a plain script loaded before lib/render.js (window.CarlEgidTourView).
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  else root.CarlEgidTourView = api;
}(typeof self !== "undefined" ? self : this, () => {
  "use strict";

  const KINDS = { code: "Code", tests: "Tests", config: "Configuration", styles: "Styles", docs: "Documentation",
    data: "Data", other: "Other files" };
  const STATUS = { passed: "passes", failed: "fails", ran: "ran, outcome not told", stale: "ran before the last change",
    not_run: "not run" };
  const MARKS = { passed: "✓", failed: "✗", ran: "·", stale: "!", not_run: "○" };

  const fill = (text, params) => String(text).replace(/\{(\w+)\}/g,
    (match, name) => (params && name in params ? String(params[name]) : match));
  const esc = (value) => String(value === null || value === undefined ? "" : value).replace(/&/g, "&amp;")
    .replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const short = (value) => String(value || "").slice(0, 8);

  function hunkLabel(hunk) {
    const [start, count] = hunk.new || [0, 0];
    const end = start + Math.max(1, count) - 1;
    return `${hunk.file}:${end > start ? `${start}-${end}` : start}`;
  }

  function title(group, t) {
    const others = (group.files || []).length - 1;
    if (group.kind === "dependency") {
      return others === 1 ? t("{file} and 1 linked file", { file: group.anchor })
        : t("{file} and {count} linked files", { file: group.anchor, count: others });
    }
    return t("{kind} in {folder}", { kind: t(KINDS[group.file_kind] || KINDS.other), folder: group.folder || "." });
  }

  function facts(group, t) {
    const files = (group.files || []).length;
    const covered = (group.tests || []).length + (group.more_tests || 0);
    const failing = (group.tests || []).filter((row) => row.status === "failed").length;
    return [files === 1 ? t("1 file") : t("{count} files", { count: files }), `+${group.added || 0} −${group.removed || 0}`,
      covered ? (covered === 1 ? t("1 test covers it") : t("{count} tests cover it", { count: covered })) : t("no test covers it"),
      failing ? t("{count} failing", { count: failing }) : ""].filter(Boolean).join(" · ");
  }

  function diffHtml(diff) {
    return String(diff || "").split("\n").map((line) => {
      const kind = line.startsWith("+++") || line.startsWith("---") ? "file" : line.startsWith("@@") ? "hunk"
        : line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : "";
      return `<span class="diff-line ${kind}">${esc(line) || " "}</span>`;
    }).join("");
  }

  function stepHtml(group, index, t) {
    const hunks = (group.hunks || []).map((hunk) => `<li><button type="button" class="btn link" data-action="open-file"`
      + ` data-path="${esc(hunk.file)}" data-line="${esc((hunk.new || [1])[0])}">${esc(hunkLabel(hunk))}</button>`
      + `${hunk.symbol ? ` <code>${esc(hunk.symbol)}</code>` : ""} <span class="added">+${esc(hunk.added)}</span>`
      + ` <span class="removed">−${esc(hunk.removed)}</span></li>`).join("");
    const tests = (group.tests || []).map((row) => `<li class="test-${esc(row.status)}">${MARKS[row.status] || "·"}`
      + ` <code>${esc(row.test)}</code> ${esc(t(STATUS[row.status] || STATUS.not_run))}`
      + `${row.reason ? ` <span class="muted">(${esc(row.reason)})</span>` : ""}</li>`).join("");
    const checks = (group.checks || []).map((check) => `<li>${esc(check.file)}${check.line ? `:${esc(check.line)}` : ""}`
      + ` ${esc(check.text)}</li>`).join("");
    return `<details class="tour-group" data-group="${esc(group.id)}"><summary><span class="tour-step">${index + 1}</span>`
      + ` <strong>${esc(title(group, t))}</strong> <span class="muted">${esc(facts(group, t))}</span></summary>`
      + `<div class="tour-body"><div class="section-title">${esc(t("Hunks"))}</div><ul class="files">${hunks}</ul>`
      + `<div class="section-title">${esc(t("Tests covering it"))}</div>`
      + (tests ? `<ul class="files">${tests}</ul>` : `<p class="warning">${esc(t("No test covers these files"))}</p>`)
      + (group.more_tests ? `<p class="muted">${esc(t("and {count} more tests", { count: group.more_tests }))}</p>` : "")
      + (checks ? `<ul class="files">${checks}</ul>` : "")
      + `<pre class="diff">${diffHtml(group.diff)}</pre></div></details>`;
  }

  /** The tour's HTML ("" without a tour or without groups). */
  function tourHtml(tour, translate) {
    const t = typeof translate === "function" ? translate : fill;
    const groups = tour && Array.isArray(tour.groups) ? tour.groups : [];
    if (!groups.length) return "";
    const repos = (tour.repos || []).filter((repo) => repo.git);
    const commits = repos.map((repo) => `${repos.length > 1 ? `${esc(repo.name)}: ` : ""}`
      + `${esc(repo.base ? t("base {base}", { base: short(repo.base) }) : t("base unknown"))} → `
      + `${esc(t("head {head}", { head: short(repo.head) || "–" }))}`).join("; ");
    const by = tour.superseded_by;
    const replaced = by ? `<p class="warning">${esc(short(by.head) ? t("A newer delivery replaced this tour (head {head})",
      { head: short(by.head) }) : t("A newer delivery replaced this tour"))}</p>` : "";
    return `<details class="delivery-tour${by ? " superseded" : ""}" data-tour-id="${esc(tour.id)}">`
      + `<summary>${esc(t("Tour of the change"))} <span class="muted">${esc(t("{count} steps", { count: groups.length }))}</span></summary>`
      + replaced + (commits ? `<p class="muted">${commits}</p>` : "")
      + groups.map((group, index) => stepHtml(group, index, t)).join("")
      + (tour.truncated ? `<p class="muted">${esc(t("The tour shows part of the change: the diff was cut."))}</p>` : "")
      + "</details>";
  }

  return { tourHtml, hunkLabel, KINDS, STATUS };
}));
