/**
 * Review on demand with several reviewers ("/review-branch", "/security-review"): the engine's review panel
 * (POST /api/editor/review-diff with target / ref / reviewers, engine/coding/strategies/review_panel.py) shown in a dialog.
 *
 * The findings arrive re-checked and ranked by severity, each with the reviewers that named it and whether the
 * re-check confirmed it; the ones the re-check refuted are listed apart. "Apply the fix" sends the engine's fix
 * message to the chat as a normal request: the change goes through the usual edits, permissions and restore points.
 * A finding of a branch that is not checked out has no fix message (the agent would edit another version).
 * With the adversarial vote (engine/agents/review/adversarial.py) a finding shows how many verifiers upheld or refuted
 * it and the failure scenario of the ones that upheld it.
 * The review_changes tool's chat card (kind "review") is the same view (renderReviewCard).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

/** "#12" / "!12" / "12" -> a pull request; any other text is a branch name; empty -> the uncommitted changes. */
export function reviewTarget(text) {
  const value = String(text || "").trim();
  if (!value) return { target: "working_tree" };
  if (/^[#!]?\d+$/.test(value)) return { target: "pr", ref: value.replace(/^[#!]/, "") };
  return { target: "branch", ref: value };
}

function location(finding) {
  if (!finding.file) return finding.evidence || "";
  const name = finding.file.split(/[\\/]/).pop();
  return finding.line ? `${name}:${finding.line}` : name;
}

/** The adversarial vote of a finding (agent.review_adversarial), else the re-check's word. */
function verifiedText(finding) {
  const votes = finding.votes || {};
  if (votes.verifiers) {
    return votes.refuted > votes.upheld
      ? t("refuted by {count} of {total} verifiers", { count: votes.refuted, total: votes.verifiers })
      : t("upheld by {count} of {total} verifiers", { count: votes.upheld, total: votes.verifiers });
  }
  return finding.verification === "confirmed" ? t("confirmed") : t("not checked");
}

function findingRow(finding, onApply, close) {
  const children = [
    el(`span.severity-badge.severity-${finding.severity}`, { text: t(finding.severity) }),
    el("span.verification-finding-text", { text: finding.message }),
    el("code.verification-location", { text: location(finding) }),
    el("span.verification-note.muted", { text: `${(finding.reviewers || []).join(", ")} · ${verifiedText(finding)}` }),
  ];
  if (finding.failure_scenario) {
    children.push(el("span.verification-note.muted", { text: t("Fails when: {scenario}", { scenario: finding.failure_scenario }) }));
  }
  if (finding.fix_prompt && onApply) {
    children.push(el("button.choice-chip", { text: t("Apply the fix"), onclick: () => { close(); onApply(finding.fix_prompt); } }));
  }
  return el("div.verification-finding", {}, children);
}

/**
 * The engine's review result drawn into `container` (the dialog of the slash commands and the chat card of the
 * review_changes tool show the same thing). onApply(text) sends a fix message; null = no "Apply the fix" buttons.
 */
export function fillReview(container, result, onApply, close) {
  const target = result.target || {};
  container.append(el("p.muted", { text: t("{target} · {model} · {seconds} s", {
    target: target.label || "", model: result.model || "?", seconds: result.seconds ?? "?" }) }));
  if (target.note) container.append(el("p.muted", { text: target.note }));
  if (!result.ran) {
    container.append(el("p", { text: result.summary || result.error || t("Nothing to review.") }));
    return;
  }
  if (result.error) container.append(el("p.muted", { text: result.error }));
  const findings = result.findings || [];
  container.append(findings.length
    ? el("div", {}, findings.map((finding) => findingRow(finding, onApply, close)))
    : el("p", { text: t("The reviewers found nothing to report.") }));
  if (findings.length && !target.on_disk) {
    container.append(el("p.muted", { text: t("Check out the reviewed branch to fix its findings.") }));
  }
  const dismissed = result.dismissed || [];
  if (dismissed.length) {
    container.append(el("details", {}, [
      el("summary", { text: t("Not confirmed by the re-check ({count})", { count: dismissed.length }) }),
      ...dismissed.map((finding) => findingRow(finding, null, close)),
    ]));
  }
  const notRun = result.security?.not_run || [];
  if (notRun.length) {
    container.append(el("p.muted", { text: t("Security tools not run: {list}", {
      list: notRun.map((item) => `${item.what} (${item.why})`).join("; ") }) }));
  }
}

/** The chat card of the review_changes tool (kind "review"): "Apply the fix" sends the fix message to the chat. */
export function renderReviewCard(file, onChoice) {
  const card = el("div.scratch-card.review-card", {});
  fillReview(card, file, onChoice ? (text) => onChoice(text) : null, () => {});
  return card;
}

/**
 * Opens the dialog and runs the review. options: { conversationId, body: {target, ref, base, reviewers}, title,
 * onApply(text) }. Returns the engine's result (null on error).
 */
export async function openReviewDialog(client, { conversationId, body, title, onApply }) {
  const dialog = openDialog({ title, wide: true });
  const waiting = el("p.muted", { text: t("The reviewers are reading the changes: this can take a few minutes.") });
  dialog.body.append(waiting);
  let result;
  try {
    result = await client.reviewDiff({ conversation_id: conversationId, ...body });
  } catch (error) {
    waiting.textContent = t("The review could not run: {error}", { error: error.message });
    return null;
  }
  waiting.remove();
  fillReview(dialog.body, result, onApply, dialog.close);
  return result;
}
