/**
 * Reviews on demand with several reviewers (correctness, security, simplification):
 *  - "CarlEgid: Review a branch or pull request": asks for a branch name or "#12" (a PR / MR number);
 *  - "CarlEgid: Security review of my changes": the uncommitted changes, the security reviewer plus the security tools.
 *
 * Engine: POST /api/editor/review-diff with target / ref / reviewers (capability "review_panel",
 * engine/coding/strategies/review_panel.py). The findings come back re-checked and ranked by severity; those of the checked-out
 * code go to the Problems panel. A quick pick lists them: choosing one offers "Apply the fix", which sends the
 * engine's fix message to the CarlEgid chat as a normal request, so the change goes through the usual edits,
 * permissions and restore points. Nothing is changed by the review itself.
 */

"use strict";

const vscode = require("vscode");

const SEVERITY_ICON = { high: "$(error)", medium: "$(warning)", low: "$(info)" };

/** "#12" / "!12" / "12" -> a pull request; anything else is a branch name. */
function targetFor(text) {
  const value = String(text || "").trim();
  if (/^[#!]?\d+$/.test(value)) return { target: "pr", ref: value.replace(/^[#!]/, "") };
  return { target: "branch", ref: value };
}

async function runPanel(app, problems, body, title) {
  const t = app.t;
  const root = app.workspaceFolder();
  if (!root) {
    vscode.window.showWarningMessage(t("Open a folder first: the review needs a git repository."));
    return null;
  }
  if (!(await app.client.has("review_panel"))) {
    vscode.window.showWarningMessage(t("This CarlEgid engine does not offer the review on demand: update CarlEgid."));
    return null;
  }
  try {
    return await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title, cancellable: false },
      () => app.client.request("/api/editor/review-diff", { method: "POST",
        body: { conversation_id: app.conversationId, path: root, ...body } }),
    );
  } catch (error) {
    vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: error.message }));
    return null;
  }
}

/** The ranked findings in a quick pick; the chosen one can be fixed through the chat. */
async function showFindings(app, problems, result, sendRequest) {
  const t = app.t;
  const findings = result.findings || [];
  if (!result.ran) {
    vscode.window.showInformationMessage(result.summary || result.error || t("Nothing to review."));
    return result;
  }
  if (result.target?.on_disk) problems.show(result.diagnostics || []);
  if (!findings.length) {
    vscode.window.showInformationMessage(t("CarlEgid found nothing to report in your changes ({model}, {seconds} s).",
      { model: result.model || "?", seconds: result.seconds ?? "?" }));
    return result;
  }
  const items = findings.map((finding) => ({
    label: `${SEVERITY_ICON[finding.severity] || ""} ${finding.message}`.trim(),
    description: finding.file ? `${finding.file.split(/[\\/]/).pop()}:${finding.line || ""}` : finding.evidence || "",
    detail: `${(finding.reviewers || []).join(", ")} · ${finding.verification === "confirmed" ? t("confirmed") : t("not checked")}`,
    finding,
  }));
  const picked = await vscode.window.showQuickPick(items, {
    title: t("CarlEgid review of the {target}: {count} findings", { target: result.target?.label || "", count: findings.length }),
    placeHolder: t("Choose a finding to fix it"),
    matchOnDescription: true,
  });
  if (!picked) return result;
  if (!picked.finding.fix_prompt) {
    vscode.window.showInformationMessage(t("Check out the reviewed branch to fix its findings."));
    return result;
  }
  const apply = t("Apply the fix");
  const choice = await vscode.window.showInformationMessage(picked.finding.message, apply);
  if (choice === apply) await sendRequest(picked.finding.fix_prompt);
  return result;
}

async function reviewBranch(app, problems, sendRequest) {
  const t = app.t;
  const text = await vscode.window.showInputBox({
    prompt: t("Branch to review (against the main branch), or the number of a pull request (#12)"),
    placeHolder: t("e.g. feature/login or #12"),
  });
  if (!text || !text.trim()) return null;
  const result = await runPanel(app, problems, targetFor(text),
    t("CarlEgid reviewers are reviewing {ref}…", { ref: text.trim() }));
  return result ? showFindings(app, problems, result, sendRequest) : null;
}

async function securityReview(app, problems, sendRequest) {
  const t = app.t;
  const result = await runPanel(app, problems, { target: "working_tree", reviewers: ["security"] },
    t("CarlEgid is checking the security of your changes…"));
  return result ? showFindings(app, problems, result, sendRequest) : null;
}

module.exports = { reviewBranch, securityReview, showFindings, targetFor };
