/**
 * "git" chat card: one step of the issue -> branch -> commits -> PR -> CI -> review flow
 * (engine/tools/git/git/ and forge_tools.py, attachment kind "git", no file).
 *
 * Shape: { kind: "git", action, repo, repo_name, branch?, base?, commits?, remote?, commits_pushed?, pr?, checks?,
 *          status?, round?, max_rounds?, issue?, open_threads?, resolved_threads?, stashed?, tests?, method?,
 *          commit?, evidence?, base_sha?, ci? }
 * PC-8.15: commit = the commit the PR proposes / the checks ran on; evidence = how the recorded tests are tied to
 * it (exact | by_time | changed | failed | unknown | not_run); a check's origin = introduced | pre_existing |
 * unknown when compared with the base branch (integrations.forge.ci_fix_loop).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { isSafeHttpUrl } from "../utils/markdown.js";

const TITLES = {
  issue: () => t("Issue"),
  branch: () => t("Branch created"),
  commit: () => t("Commits"),
  push: () => t("Branch pushed"),
  pr: () => t("Pull request"),
  pr_edit: () => t("Pull request updated"),
  comment: () => t("Comment posted"),
  reply: () => t("Reply posted"),
  resolve: () => t("Thread resolved"),
  merge: () => t("Merged"),
  evidence: () => t("Evidence posted"),
  ready: () => t("Ready for review"),
  ci: () => t("CI checks"),
  review: () => t("Review comments"),
};
const STATE_MARK = { pass: "✓", fail: "✗", pending: "…", skipped: "–", cancelled: "–" };
const EVIDENCE = {
  exact: [".git-ok", () => t("The passing tests ran on exactly this commit")],
  by_time: [".git-ok", () => t("No file of this commit changed after the passing tests")],
  changed: [".git-warning", () => t("This commit differs from what the passing tests ran on")],
  failed: [".git-warning", () => t("The last recorded test run failed")],
  unknown: [".muted", () => t("The recorded tests are not tied to this commit")],
};
const ORIGIN = {
  introduced: () => t("brought by this change"),
  pre_existing: () => t("already failing on the base"),
  unknown: () => t("not compared"),
};

function evidenceLine(card) {
  const [tone, label] = EVIDENCE[card.evidence] || [];
  if (!card.commit && !label) return null;
  return el(`div.git-card-line${tone || ".muted"}`, {}, [
    card.commit ? el("code", { text: card.commit }) : null,
    label ? el("span", { text: label() }) : null,
  ]);
}

function link(url, text) {
  return isSafeHttpUrl(url || "")
    ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text })
    : el("span", { text });
}

function prLine(card) {
  const pr = card.pr || {};
  if (!pr.number) return null;
  const label = `#${pr.number}${pr.title ? ` ${pr.title}` : ""}`;
  return el("div.git-card-line", {}, [
    link(pr.url, label),
    pr.draft ? el("span.git-badge", { text: t("Draft") }) : null,
  ]);
}

function body(card) {
  const rows = [];
  if (card.action === "issue" && card.issue) {
    rows.push(el("div.git-card-line", {}, [link(card.issue.url, `#${card.issue.number} ${card.issue.title || ""}`),
      card.issue.state ? el("span.git-badge", { text: card.issue.state }) : null]));
  }
  if (card.branch) {
    rows.push(el("div.git-card-line", {}, [el("code", { text: card.branch }),
      card.base ? el("span.muted", { text: t("from {base}", { base: card.base }) }) : null,
      card.remote ? el("span.muted", { text: `→ ${card.remote}` }) : null]));
  }
  if ((card.stashed || []).length) {
    rows.push(el("div.git-card-line.muted", { text: t("{count} unrelated changes stashed", { count: card.stashed.length }) }));
  }
  for (const commit of card.commits || []) {
    rows.push(el("div.git-card-line", {}, [el("code", { text: commit.sha }), el("span", { text: commit.message }),
      el("span.muted", { text: t("{count} files", { count: (commit.files || []).length }) })]));
  }
  const pr = prLine(card);
  if (pr) rows.push(pr);
  if (card.action === "pr" && card.tests === "not_run") {
    rows.push(el("div.git-card-line.git-warning", { text: t("No recorded test run: the description says so.") }));
  }
  if (card.action === "pr" || card.action === "evidence") {
    const line = evidenceLine(card);
    if (line) rows.push(line);
  }
  if (card.action === "ci") {
    const checks = card.checks || [];
    if (card.commit) {
      rows.push(el("div.git-card-line.muted", { text: card.base_sha
        ? t("Checks of {commit}, compared with {base} at {base_sha}", card)
        : t("Checks of {commit}", card) }));
    }
    rows.push(el("div.git-checks", {}, checks.map((check) => el(`div.git-check.${check.state}`, {}, [
      el("span.git-check-mark", { text: STATE_MARK[check.state] || "?" }), link(check.link, check.name),
      ORIGIN[check.origin] ? el(`span.git-badge.git-origin-${check.origin}`, { text: ORIGIN[check.origin]() }) : null,
    ]))));
    if (card.round) {
      rows.push(el("div.git-card-line.muted", { text: t("CI fix round {round} of {max}", { round: card.round, max: card.max_rounds }) }));
    }
  }
  if (card.action === "review") {
    rows.push(el("div.git-card-line", { text: t("{open} open, {resolved} resolved", {
      open: card.open_threads || 0, resolved: card.resolved_threads || 0 }) }));
  }
  return rows;
}

/** Element of the card for a "git" chat attachment. */
export function renderGitCard(card) {
  const title = (TITLES[card.action] || (() => card.action))();
  const status = card.action === "ci" ? card.status : "";
  return el("div.git-card", {}, [
    el("div.git-card-header", {}, [
      el("span.git-card-icon", { text: "⎇" }),
      el("strong", { text: title }),
      el("span.muted", { text: card.repo_name || "" }),
      status ? el(`span.git-status.${status}`, { text: status }) : null,
    ]),
    ...body(card),
  ]);
}
