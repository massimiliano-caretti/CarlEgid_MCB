/**
 * "git" chat card: one step of the issue -> branch -> commits -> PR -> CI -> review flow
 * (engine/tools/git/git/ and forge_tools.py, attachment kind "git", no file).
 *
 * Shape: { kind: "git", action, repo, repo_name, branch?, base?, commits?, remote?, commits_pushed?, pr?, checks?,
 *          status?, round?, max_rounds?, issue?, open_threads?, resolved_threads?, stashed?, tests?, method? }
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
  ci: () => t("CI checks"),
  review: () => t("Review comments"),
};
const STATE_MARK = { pass: "✓", fail: "✗", pending: "…", skipped: "–", cancelled: "–" };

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
  if (card.action === "ci") {
    const checks = card.checks || [];
    rows.push(el("div.git-checks", {}, checks.map((check) => el(`div.git-check.${check.state}`, {}, [
      el("span.git-check-mark", { text: STATE_MARK[check.state] || "?" }), link(check.link, check.name)]))));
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
