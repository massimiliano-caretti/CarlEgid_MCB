/**
 * "What is missing and how to resume" (launch report point 6, engine/agents/review/resume_report.py): the section of
 * a coding turn that ended without finishing, in the delivery report card and on the Run page (run_view.js).
 *
 *   renderResumeSection(resume, { send, download })
 *       why the turn did not finish, the requirements not met, the todo items left, the last failing test or
 *       command, the actions that were not allowed and those whose outcome is unknown; the next step: the exact
 *       message to send (Continue sends it in the same chat, only on the chat's last turn; Copy puts it on the
 *       clipboard) and Download task state (handoff) when the run has a record.
 *   STATUS_LABELS   the labels of the run statuses (also the Run page's)
 */

import { mark, t } from "../i18n/index.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export const STATUS_LABELS = {
  running: mark("running"), finished: mark("finished"), step_limit: mark("step limit reached"),
  user_stop: mark("stopped by the user"), stuck: mark("stopped: no progress"), strategy_stop: mark("stopped: strategy resets did not help"),
  question: mark("waiting for the user's answer"), error: mark("error"), crash: mark("interrupted by a crash"),
  interrupted: mark("interrupted by a shutdown"), imported: mark("imported task state"), unknown: mark("unknown"),
};
const REASON_LABELS = {
  ...STATUS_LABELS, tests_failing: mark("tests still fail after the last change"),
  requirements_unmet: mark("requirements not met"), permission_denied: mark("an action was not allowed"),
};
const STEP_HINTS = {
  continue: mark("Continue sends this message in this chat; you can also copy it, change it and send it yourself."),
  resume: mark("Continue resumes the interrupted task from its saved state."),
  allow_and_continue: mark("CarlEgid will ask again for the actions you did not allow: allow them this time, or change the permission mode."),
};

/** The URL opener of the task-state handoff file of a recorded run (null when the run has no record). */
export function taskStateDownload(client, conversationId, runId) {
  if (!client || !conversationId || !runId || String(runId).startsWith("msg-")) return null;
  return () => window.open(client.withToken(client.url(`/api/runs/${conversationId}/run/${encodeURIComponent(runId)}/task-state`)), "_blank");
}

function group(title, items) {
  return items.length ? [el("div.run-state-title", { text: title }), el("ul.run-list", {}, items)] : [];
}

/**
 * @param {object|null} resume  the "resume" section of a delivery report or of a Run view (null: the turn completed)
 * @param {{send?: (text: string) => void, download?: Function|null}} actions
 */
export function renderResumeSection(resume, { send = null, download = null } = {}) {
  if (!resume) return null;
  const failing = resume.failing;
  const message = resume.next_step?.message || "";
  const rows = [
    el("div.verification-row.warn", { text: t("The turn did not finish: {reason}", { reason: t(REASON_LABELS[resume.reason] || resume.reason || "") }) }),
    resume.detail ? el("div.muted.verification-quote", { text: resume.detail }) : null,
    ...group(t("Requirements not met"), (resume.requirements || []).map((item) => el("li", {
      text: `${item.id}. ${item.text}${item.status === "unmet" ? "" : ` (${t("not checked")})`}` }))),
    ...group(t("Todo items left"), (resume.todos || []).map((item) => el("li", { text: item.text }))),
    ...(failing ? group(failing.kind === "test" ? t("Last failing test run") : t("Last failing command"), [
      el("li", {}, [failing.command ? el("code", { text: failing.command }) : null,
        ...(failing.failing || []).map((name) => el("div", {}, [el("code", { text: name })])),
        failing.output ? el("pre.run-output", { text: failing.output }) : null])]) : []),
    ...group(t("Actions that were not allowed"), (resume.denied || []).map((item) => el("li", {}, [
      el("code", { text: `${item.tool} ${item.arguments || ""}`.trim() })]))),
    ...group(t("Actions whose outcome is unknown (the engine stopped while they ran)"), (resume.pending || []).map((item) => el("li", {}, [
      el("code", { text: `${item.tool} ${item.arguments || ""}`.trim() })]))),
  ];
  if (message) {
    const canSend = Boolean(send) && resume.latest !== false;
    rows.push(el("div.run-state-title", { text: t("Next step") }), el("pre.run-command", { text: message }),
      el("div.verification-row.muted", { text: canSend ? t(STEP_HINTS[resume.next_step.action] || STEP_HINTS.continue)
        : t("This is not the last turn of the chat: copy the message if it still applies.") }));
    const proceed = canSend ? el("button.button.small.primary", { text: t("Continue"), title: message }) : null;
    proceed?.addEventListener("click", () => { proceed.disabled = true; send(message); });
    rows.push(el("div.resume-actions", {}, [
      proceed,
      el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(message); showToast(t("Copied")); } }),
      download ? el("button.button.small", { text: t("Download task state"),
        title: t("Handoff: another session can import it and continue the task"), onclick: () => download() }) : null,
    ]));
  }
  return el("div.verification-section.resume-section", {}, [
    el("div.verification-section-title", { text: t("What is missing and how to resume") }), ...rows.filter(Boolean)]);
}
