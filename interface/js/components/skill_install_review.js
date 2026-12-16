/**
 * The safety review of a skill before it is installed or imported (engine/memory/skill_editor/install_review.py):
 * what the engine found in its text and scripts (read, never run), each point with its file, line, excerpt and why
 * it matters. With findings the owner decides: Accept (only after ticking "I have read") or Refuse; the install then
 * carries the review's digest, so what was accepted is exactly what is written.
 *
 *   const panel = reviewPanel(found.review, onChange);   // panel.node, panel.accepted(), panel.needed, panel.digest
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { issueText } from "./skill_editor.js";

const KIND_LABELS = {
  prompt: () => t("Instructions in the text"),
  hidden: () => t("Hidden content"),
  code: () => t("Code"),
  binary: () => t("Unreadable file"),
};

function findingItem(finding) {
  const where = finding.line ? t("{file}, line {line}", { file: finding.file, line: finding.line }) : finding.file;
  return el(`li.skill-review-item.${finding.severity === "high" ? "high" : "medium"}`, {}, [
    el("div.skill-review-head", {}, [
      el("span.skill-review-severity", { text: finding.severity === "high" ? t("Serious") : t("To know") }),
      el("span.skill-review-kind", { text: (KIND_LABELS[finding.kind] || (() => finding.kind))() }),
      el("span.skill-review-where", { text: where }),
    ]),
    el("div.skill-review-why", { text: issueText(finding) }),   // translated from its key and params
    finding.excerpt ? el("pre.skill-review-excerpt", { text: finding.excerpt }) : null,
  ]);
}

/** The review as a panel; onChange() is called when the owner ticks or unticks the acceptance. */
export function reviewPanel(review, onChange = () => {}) {
  const findings = review?.findings || [];
  if (!review) return { node: null, needed: false, accepted: () => true, digest: "" };
  if (!findings.length) {
    return {
      node: el("p.skill-review-clean", { text: t("Safety check: nothing suspicious in the text or in the scripts (they were read, never run).") }),
      needed: false, accepted: () => true, digest: review.digest || "",
    };
  }
  const box = el("input", { type: "checkbox" });
  box.addEventListener("change", () => onChange());
  const count = (review.high || 0) + (review.medium || 0);
  const node = el("div.skill-review", { role: "group", "aria-label": t("Safety check") }, [
    el("p.skill-review-title", { text: t("Safety check: {count} points to read before installing", { count }) }),
    el("p.skill-editor-note", { text: t("The files were read, never run. Read each point: if something looks wrong, refuse and nothing is written.") }),
    el("ul.skill-review-list", {}, findings.map(findingItem)),
    review.more ? el("p.skill-editor-hint", { text: t("… and {count} more", { count: review.more }) }) : null,
    el("label.skill-review-accept", {}, [box, el("span", { text: t("I have read these points and I accept this skill and its code") })]),
  ]);
  return { node, needed: true, accepted: () => box.checked, digest: review.digest || "" };
}
