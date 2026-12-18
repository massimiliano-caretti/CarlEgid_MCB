/**
 * Run page of a turn (engine/api/routes/chat/runs.py) and the delivery report card (engine/agents/review/delivery.py).
 *
 *   openRunView(context, { conversationId, messageId | runId })
 *       timeline of the turn: model calls (context, tokens, duration, tokens/s, done_reason), tool calls
 *       (arguments, duration, outcome, output size), decisions (effort, routing, verification level, compactions,
 *       strategy resets, debugging stages, fix rounds and why), patches (diff per step), tests, errors and the stop
 *       reason; filters; export JSON; download the task state (handoff); Reproduce in a new chat.
 *       Old turns (before the run records) show what the conversation and the trace files still tell.
 *       Above the timeline, where the turn's time went (turn_phases_bar.js): waiting, prefill, decode, tools, overhead.
 *       A turn that did not finish: what is missing and how to resume (resume_section.js), Continue in the same chat.
 *       Its Proof section adds the delivery state (delivery_rows.js, PC-8.13): the checks to run again, the undo.
 *   renderDeliveryReport(card, context)   collapsible "Delivery report" under the final answer (EV-1: with the
 *       requested properties of a deliverable and their statuses, open when the result is partial); its repositories
 *       (renderRepositories, also the review dialog) each with branch, status and a diff one can comment line by line;
 *       with agent.delivery_tour the tour of the change (delivery_tour.js)
 *   openTraceDialog(client, conversation) per-chat trace mode (chat menu): default / off / errors / always
 *   importTaskStateDialog(client, onImported)  handoff: import a task state exported elsewhere
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { renderDiff } from "./arena_card.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { appState } from "../state/app_state.js";
import { renderResumeSection, STATUS_LABELS, taskStateDownload } from "./resume_section.js";
import { showToast } from "./toast.js";
import { renderTurnPhases } from "./turn_phases_bar.js";
import { environmentRows } from "./environment_record.js";
import { proofEvidenceRows } from "./proof_evidence.js";
import { deliveryRows, undoButton } from "./delivery_rows.js";
import { renderTour } from "./delivery_tour.js";

const FILTERS = [
  ["model_call", mark("Model calls")], ["tool", mark("Tools")], ["decision", mark("Decisions")],
  ["patch", mark("Patches")], ["test", mark("Tests")], ["error", mark("Errors")],
];
const TRACE_MODES = [
  ["default", mark("Same as the settings")], ["off", mark("Off")],
  ["errors", mark("Only turns with problems")], ["always", mark("Every turn")],
];

const number = (value) => (value === null || value === undefined ? "–" : Number(value).toLocaleString());
const seconds = (value) => (value === null || value === undefined ? "–" : `${Number(value).toFixed(1)} s`);

function timeOf(at) {
  if (!at) return "";
  try { return new Date(at * 1000).toLocaleTimeString(); } catch (_) { return ""; }
}

function eventRow(event) {
  const head = el("div.run-event-head", {}, [el("span.run-event-time.muted", { text: timeOf(event.at) })]);
  const body = [];
  if (event.kind === "model_call") {
    head.append(el("strong", { text: event.call_kind && event.call_kind !== "step" ? t("Model call ({kind})", { kind: event.call_kind }) : t("Model call") }),
      el("span.muted", { text: event.model || "" }));
    const facts = [
      event.num_ctx ? t("context {count}", { count: number(event.num_ctx) }) : null,
      event.prompt_tokens != null ? t("prompt {count} tokens", { count: number(event.prompt_tokens) }) : null,
      event.eval_tokens != null ? t("output {count} tokens", { count: number(event.eval_tokens) }) : null,
      event.duration_s != null ? seconds(event.duration_s) : null,
      event.tokens_per_s ? t("{rate} tokens/s", { rate: event.tokens_per_s }) : null,
      event.done_reason ? t("end: {reason}", { reason: event.done_reason }) : null,
      (event.tool_calls || []).length ? t("calls: {names}", { names: event.tool_calls.join(", ") }) : null,
    ].filter(Boolean);
    body.push(el("div.run-event-facts", { text: facts.join(" · ") }));
    if (event.error) body.push(el("div.run-event-error", { text: event.error }));
  } else if (event.kind === "tool") {
    head.append(el(`span.run-badge${event.ok === false ? ".bad" : ".ok"}`, { text: event.denied ? t("denied") : event.ok === false ? t("error") : t("ok") }),
      el("strong", { text: event.name || "" }),
      event.side_effect ? el("span.run-badge.warn", { text: t("side effect") }) : null,
      el("span.muted", { text: [event.duration_s != null ? seconds(event.duration_s) : "", event.output_chars != null ? t("{count} characters", { count: number(event.output_chars) }) : ""].filter(Boolean).join(" · ") }));
    if (event.arguments) body.push(el("code.run-args", { text: event.arguments }));
    if (event.output_head) body.push(el("pre.run-output", { text: event.output_head }));
  } else if (event.kind === "decision") {
    head.append(el(`span.run-badge${event.problem ? ".warn" : ""}`, { text: event.type || t("decision") }), el("span", { text: event.text || "" }));
    if ((event.reasons || []).length) body.push(el("ul.run-list", {}, event.reasons.map((reason) => el("li", { text: reason }))));
  } else if (event.kind === "patch") {
    head.append(el("strong", { text: t("Patch") }), el("code", { text: event.path || (event.files || []).join(", ") }),
      event.added != null ? el("span.run-diffstat", {}, [el("span.ok", { text: `+${event.added}` }), " ", el("span.bad", { text: `-${event.removed}` })]) : null);
    if (event.diff) body.push(el("details.run-diff", {}, [el("summary", { text: t("Show the diff") }), el("pre", { text: event.diff })]));
  } else if (event.kind === "test") {
    head.append(el(`span.run-badge${event.ok ? ".ok" : ".bad"}`, { text: event.ok ? t("passed") : t("failed") }),
      el("strong", { text: t("Tests ({source})", { source: event.source || "" }) }),
      el("span.muted", { text: t("{passed} passed, {failed} failing", { passed: number(event.passed), failed: number(event.failed) }) }));
    if (event.command) body.push(el("code.run-args", { text: event.command }));
    if ((event.failing || []).length) body.push(el("ul.run-list", {}, event.failing.map((item) => el("li", {}, [el("code", { text: item })]))));
  } else if (event.kind === "error") {
    head.append(el("span.run-badge.bad", { text: t("error") }), el("span", { text: event.text || "" }));
    if (event.stack) body.push(el("pre.run-output", { text: event.stack }));
  } else if (event.kind === "stop") {
    head.append(el("strong", { text: t("Stop: {reason}", { reason: t(STATUS_LABELS[event.status] || event.status || "") }) }),
      el("span.muted", { text: event.detail || "" }));
  }
  return el(`div.run-event.kind-${event.kind}`, { "data-kind": event.kind }, [head, ...body]);
}

function stateSection(state) {
  const rows = [];
  const requirements = state.requirements?.items || [];
  if (requirements.length) rows.push(el("div.run-state-title", { text: t("Requirements") }),
    el("ul.run-list", {}, requirements.map((item) => el("li", { text: `${item.id}. ${item.text} [${item.status}]` }))));
  if (state.debug?.active) rows.push(el("div.run-state-title", { text: t("Debugging stage: {stage}", { stage: state.debug.stage }) }),
    el("ul.run-list", {}, (state.debug.hypotheses || []).map((item) => el("li", { text: item }))));
  if (state.debug?.active && (state.debug.traces || []).length) rows.push(el("div.run-state-title", { text: t("Runtime traces") }),
    el("ul.run-list", {}, state.debug.traces.map((item) => el("li", {}, [el("code", { text: item.target || "" }),
      ` → ${item.outcome || ""}`, item.excerpt ? el("pre.run-output", { text: item.excerpt }) : null]))));
  const attempts = state.attempts?.attempts || [];
  if (attempts.length) rows.push(el("div.run-state-title", { text: t("Attempts") }),
    el("ul.run-list", {}, attempts.slice(-10).map((item) => el("li", { text: `${item.tool} ${item.target}${item.kind === "command" ? (item.ok ? " → OK" : ` → ${item.signature || "error"}`) : ""}` }))));
  const summaries = state.compaction?.summaries || [];
  if (summaries.length) rows.push(el("details.run-diff", {}, [el("summary", { text: t("Task-state summary (compaction)") }), el("pre", { text: summaries[summaries.length - 1] })]));
  const effects = state.side_effects || [];
  if (effects.length) rows.push(el("div.run-state-title", { text: t("Actions with side effects") }),
    el("ul.run-list", {}, effects.map((item) => el("li", {}, [el("code", { text: `${item.tool} ${item.arguments}` }), ` → ${item.ok ? t("ok") : t("error")}`]))));
  if ((state.files_changed || []).length) rows.push(el("div.run-state-title", { text: t("Files changed") }),
    el("ul.run-list", {}, state.files_changed.map((path) => el("li", {}, [el("code", { text: path })]))));
  return rows.length ? el("details.run-state", {}, [el("summary", { text: t("Saved task state") }), ...rows]) : null;
}

/**
 * @param {{client, onOpenCanvas?: Function, onOpenConversation?: Function, onSend?: (text: string) => void}} context
 * @param {{conversationId: string, messageId?: string, runId?: string}} target
 */
export async function openRunView(context, { conversationId, messageId, runId }) {
  const { client } = context;
  const { body, footer, close } = openDialog({ title: t("Run of the turn"), wide: true });
  body.append(el("p.muted", { text: t("Loading...") }));
  let data;
  try {
    data = await client.request(runId ? `/api/runs/${conversationId}/run/${encodeURIComponent(runId)}`
      : `/api/runs/${conversationId}/message/${encodeURIComponent(messageId)}`);
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.message }));
    return;
  }
  const run = data.run;
  const summary = data.summary || {};
  const header = el("div.run-header", {}, [
    el("div.run-request", { text: run.request || "" }),
    el("div.run-facts", {}, [
      el(`span.run-badge.status-${run.status}`, { text: t(STATUS_LABELS[run.status] || run.status) }),
      run.model ? el("span", { text: run.model }) : null,
      run.options?.effort ? el("span", { text: t("effort {effort}", { effort: run.options.effort }) }) : null,
      el("span", { text: t("{calls} model calls, {tools} tool calls ({errors} errors)", { calls: summary.model_calls || 0, tools: summary.tool_calls || 0, errors: summary.tool_errors || 0 }) }),
      summary.eval_tokens ? el("span", { text: t("{prompt} prompt / {output} output tokens", { prompt: number(summary.prompt_tokens), output: number(summary.eval_tokens) }) }) : null,
      run.stop_detail ? el("span.muted", { text: run.stop_detail }) : null,
    ]),
    ...(data.notes || []).map((note) => el("div.run-note.muted", { text: note })),
  ]);
  const active = new Set(FILTERS.map(([kind]) => kind).concat(["stop"]));
  const list = el("div.run-timeline");
  const draw = () => {
    const events = (data.timeline || []).filter((event) => active.has(event.kind));
    list.replaceChildren(...(events.length ? events.map(eventRow) : [el("p.muted", { text: t("Nothing recorded for these filters") })]));
  };
  const filters = el("div.run-filters", {}, FILTERS.map(([kind, label]) => {
    const box = el("input", { type: "checkbox", checked: true });
    box.addEventListener("change", () => { if (box.checked) active.add(kind); else active.delete(kind); draw(); });
    const count = (data.timeline || []).filter((event) => event.kind === kind).length;
    return el("label.run-filter", {}, [box, ` ${t(label)} (${count})`]);
  }));
  draw();
  const proof = data.proof || data.delivery ? cardSection(t("Proof"), [...proofRows(data.proof, { client, conversationId }),
    ...deliveryRows(data.delivery, { state: false }),       // PC-8.13: what to run again, the same lines in VS Code and the CLI
    undoButton({ client, conversationId, checkpoint: data.delivery?.undo?.checkpoint })]) : null;    // checked again by this read
  const resume = renderResumeSection(data.resume, { send: context.onSend ? (text) => { close(); context.onSend(text); } : null,
    download: run.source === "store" ? taskStateDownload(client, conversationId, run.id) : null });
  body.replaceChildren(...[header, resume, renderTurnPhases(data.phases), proof, stateSection(data.state || {}), filters, list].filter(Boolean));

  const download = (path) => window.open(client.withToken(client.url(path)), "_blank");
  footer.append(
    el("button.button", { text: t("Export JSON"), onclick: () => download(`/api/runs/${conversationId}/run/${encodeURIComponent(run.id)}/export`) }),
    el("button.button", { text: t("Diagnostic bundle"), title: t("Run, timeline, state and cards with the secrets masked: attach it to a bug report"),
      onclick: () => download(`/api/runs/${conversationId}/run/${encodeURIComponent(run.id)}/bundle`) }),
    run.source === "store" ? el("button.button", {
      text: t("Download task state"), title: t("Handoff: another session can import it and continue the task"),
      onclick: () => download(`/api/runs/${conversationId}/run/${encodeURIComponent(run.id)}/task-state`),
    }) : null,
    el("button.button.primary", { text: t("Reproduce"), title: t("Run the same request again in a new chat with the same model, options and effort"), onclick: async () => {
      let restore = false;
      if (run.checkpoint) {
        restore = await confirmDialog(t("Reproduce"), t("Restore the project files to how they were before this run? This undoes the changes made by this turn and the following ones. Choose Cancel to reproduce on the current files."), t("Restore and reproduce"), true);
      }
      try {
        const result = await client.request(`/api/runs/${conversationId}/run/${encodeURIComponent(run.id)}/reproduce`, { method: "POST", body: { restore_files: restore } });
        (result.warnings || []).forEach((warning) => showToast(warning));
        close();
        if (context.onOpenConversation) context.onOpenConversation(result.conversation_id);
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } }),
  );
}

// ---------------------------------------------------------------------------
// Delivery report card
// ---------------------------------------------------------------------------

const TEST_STATUS = {
  passed: [".ok", mark("tests pass after the last change")], failed: [".bad", mark("tests fail after the last change")],
  stale: [".warn", mark("files changed after the last test run")], not_run: [".warn", mark("no tests were run in this turn")],
  targeted: [".warn", mark("targeted tests pass after the last change (full suite not run)")],
};
const LIMIT_LABELS = {
  requirement_unmet: mark("Requirement not met"), requirement_unchecked: mark("Requirement not checked"),
  tests_not_run: mark("Tests were not run"), tests_stale: mark("Files changed after the last test run"),
  tests_targeted: mark("Only targeted tests ran after the last change, not the full suite"),
  finding_unverified: mark("Review finding not confirmed by the re-check"), finding_open: mark("Review finding still open"),
  skipped: mark("Not verified"), todo: mark("Todo item not finished"), uncovered: mark("Changed lines no test executed"),
  assumption: mark("Assumption made"),
};
const CHECK_LABELS = {
  static: mark("Static checks: {count} new problems"), regressions: mark("Regressions: {count}"),
  findings: mark("Confirmed review findings: {count}"), findings_unverified: mark("Unverified review findings: {count}"),
  findings_low: mark("Minor review findings: {count}"), app: mark("App check in the browser: {count} problems"),
};

/**
 * One collapsible diff per repository (engine/coding/workspace/repo_changes.py sections): name, branch, status, files
 * and the diff, whose lines take inline comments (review_comments.js).
 * @param {object[]} repos
 */
export function renderRepositories(repos) {
  if (!repos?.length) return [];
  const rows = repos.map((repo) => {
    const status = repo.status ? t("{staged} staged, {modified} modified, {untracked} untracked", repo.status) : "";
    const facts = [repo.git === false ? t("not a git repository") : repo.branch ? t("branch {branch}", { branch: repo.branch }) : "",
      status, repo.files ? t("{count} files", { count: repo.files.length }) : "",
      repo.added != null ? `+${repo.added} −${repo.removed || 0}` : ""].filter(Boolean).join(" · ");
    return el("details.delivery-repo", { open: repos.length === 1 }, [
      el("summary", {}, [el("strong", { text: repo.name || repo.root }), " ", el("span.muted", { text: facts })]),
      el("div.muted", { text: repo.root || "" }),
      renderDiff(repo.diff || "", { commentable: { prefix: repo.prefix || "" } }),
      repo.truncated ? el("div.muted", { text: t("Diff cut: open the files to see the rest.") }) : null,
    ]);
  });
  return [el("div.verification-row.muted", { text: t("Click a line to comment on it; the comments go with your next message.") }), ...rows];
}

/**
 * CA-3: the proof of the turn and whether the files are still the ones the checks ran on. Only a proof the Run API
 * checked again when it was read (rechecked) may say "as they are now"; the chat card's copy is the delivery's.
 */
function proofRows(proof, environment = {}) {
  if (!proof) return [];
  const tree = String(proof.tree || "").replace(/^(git|files):/, "").slice(0, 10);
  const unknown = proof.rechecked && proof.delivered_state === "current"
    ? t("The checks matched the files at delivery; whether they still do cannot be told now")
    : t("Which files the checks ran on cannot be told for this folder");
  const state = proof.state === "current"
    ? el("div.verification-row.ok", { text: proof.rechecked
      ? t("The checks ran on the files as they are now ({tree})", { tree })
      : t("At delivery the checks ran on these files ({tree}): Run details checks them again now", { tree }) })
    : proof.state === "stale"
      ? el("div.verification-row.warn", { text: t("The files changed after the checks: run the tests again before accepting") })
      : el("div.verification-row.muted", { text: unknown });
  const redGreen = proof.red_green || {};
  return [state,
    ...(proof.commands || []).filter((row) => row.after_last_edit).map((row) => el(`div.verification-row${row.exit_code === 0 && !row.failed ? ".ok" : row.failed || row.timed_out ? ".bad" : ""}`, {}, [
      el("code", { text: row.command }), " ",
      el("span.muted", { text: t("exit {code} · {passed} passed, {failed} failing", { code: row.exit_code ?? "?", passed: row.passed, failed: row.failed }) })])),
    (redGreen.proven || []).length ? el("div.verification-row.ok", { text: t("Failed before the change, passes now: {tests}", { tests: redGreen.proven.join(", ") }) }) : null,
    (redGreen.ineffective || []).length ? el("div.verification-row.warn", { text: t("Passes on the old code too (proves nothing): {tests}", { tests: redGreen.ineffective.join(", ") }) }) : null,
    (proof.regressions || []).length ? el("div.verification-row.bad", { text: t("Broken by this change: {tests}", { tests: proof.regressions.join(", ") }) }) : null,
    (proof.pre_existing || []).length ? el("div.verification-row.muted", { text: t("Already failing before: {tests}", { tests: proof.pre_existing.join(", ") }) }) : null,
    ...environmentRows(proof.environment, environment),        // PC-8.11: where this green ran, and running it again
    ...proofEvidenceRows(proof, environment),                  // PC-8 part C: reproduction, targeted checks, QA
  ];
}

function cardSection(title, children) {
  const items = children.filter(Boolean);
  return items.length ? el("div.verification-section", {}, [el("div.verification-section-title", { text: title }), ...items]) : null;
}

/**
 * @param {object} card attachment of kind "delivery_report"
 * @param {{client?, onOpenCanvas?: Function, onOpenRun?: Function, onChoice?: (text: string) => void}} context
 */
export function renderDeliveryReport(card, context = {}) {
  const files = card.files || [];
  const added = files.reduce((sum, file) => sum + (file.added || 0), 0);
  const removed = files.reduce((sum, file) => sum + (file.removed || 0), 0);
  const tests = card.tests || {};
  const [tone, testLabel] = TEST_STATUS[tests.status === "passed" && tests.scope === "targeted" ? "targeted" : tests.status] || TEST_STATUS.not_run;
  // EV-1: the requested properties of a deliverable, the same lines as the Run view, VS Code and the terminal
  const properties = card.goal?.properties?.length
    ? deliveryRows({ properties: card.goal.properties, outcome: card.goal.outcome, files }, { state: false }) : [];
  const outcome = properties[0];
  const details = el("details.verification-card.delivery-report", { open: (Boolean(card.resume) && !files.length) || card.goal?.outcome === "partial" });
  details.append(el("summary", {}, [
    icon(ICONS.file), el("strong", { text: t("Delivery report") }),
    card.resume ? el("span.run-badge.warn", { text: t("not finished") }) : null,
    outcome && !files.length ? el(`span.verification-summary${card.goal.outcome === "complete" ? ".ok" : card.goal.outcome === "partial" ? ".bad" : ".warn"}`, { text: outcome.textContent || "" })
      : el("span.verification-summary.muted", { text: `${t("{count} files", { count: files.length })} · +${added} −${removed} · ${t(testLabel)}` }),
  ]));
  const fileRow = (file) => {
    const label = `${file.path}${file.line ? `:${file.line}` : ""}`;
    const link = file.snippet && context.onOpenCanvas
      ? el("button.verification-location", { text: label, title: t("Show the code"), onclick: () => context.onOpenCanvas(file.snippet, file.language || "") })
      : el("code", { text: label });
    return el("div.verification-row.delivery-file", {}, [link, " ",
      file.added != null ? el("span.run-diffstat", {}, [el("span.ok", { text: `+${file.added}` }), " ", el("span.bad", { text: `−${file.removed}` })]) : null,
      file.new ? el("span.run-badge", { text: t("new") }) : null, file.deleted ? el("span.run-badge.bad", { text: t("deleted") }) : null]);
  };
  const undo = card.undo || {};
  details.append(el("div.verification-body", {}, [
    // Launch report point 6: a turn that did not finish says what is missing and how to go on
    renderResumeSection(card.resume, { send: context.onChoice || null,
      download: taskStateDownload(context.client, appState.get("currentConversationId"), card.run_id) }),
    cardSection(t("Goal"), [card.goal?.request ? el("div.verification-row", { text: card.goal.request }) : null,
      ...(card.goal?.requirements || []).map((item) => el(`div.verification-row${item.status === "met" ? ".ok" : item.status === "unmet" ? ".bad" : ".muted"}`, { text: `${item.id}. ${item.text}` })),
      ...properties]),
    cardSection(t("Files changed"), files.map(fileRow)),
    cardSection(t("Repositories"), renderRepositories(card.repos)),
    renderTour(card.tour),                     // GRK-02: the diff by dependency / kind, each step its hunks and tests
    cardSection(t("Key decisions"), (card.decisions || []).map((item) => el("div.verification-row", { text: item.text }))),
    cardSection(t("Tests"), [el(`div.verification-row${tone}`, { text: t(testLabel) }),
      ...(tests.runs || []).map((run) => el(`div.verification-row${run.ok ? ".ok" : ".bad"}`, {
        text: t("{source}: {passed} passed, {failed} failing", { source: run.source, passed: run.passed, failed: run.failed }),
      }))]),
    cardSection(t("Proof"), proofRows(card.proof, { client: context.client, conversationId: appState.get("currentConversationId") })),
    cardSection(t("Checks"), (card.checks || []).map((item) => el("div.verification-row", { text: t(CHECK_LABELS[item.kind] || item.kind, { count: item.count }), title: item.text || "" }))),
    cardSection(t("Known limits and unverified items"), (card.limits || []).map((item) => el("div.verification-row.warn", {}, [
      el("span", { text: t(LIMIT_LABELS[item.kind] || item.kind) }), item.text ? el("div.muted.verification-quote", { text: item.text }) : null]))),
    cardSection(t("How to undo"), [
      undo.checkpoint ? el("div.verification-row", { text: t("Restore point #{id}: use Undo on the chat, or ask CarlEgid to undo the changes", { id: undo.checkpoint }) }) : null,
      undoButton({ client: context.client, conversationId: appState.get("currentConversationId"), checkpoint: undo.checkpoint }),
      ...(undo.commands || []).map((command) => el("pre.run-command", { text: command })),
    ]),
    cardSection(t("How to try it"), (card.try || []).map((item) => el("pre.run-command", { text: item.command }))),
    card.run_id && context.onOpenRun ? el("button.button.small", { text: t("Run details"), onclick: () => context.onOpenRun({ runId: card.run_id }) }) : null,
    // Launch report point 6: accept only the wanted hunks / files right from the delivery (the turn's Changes panel)
    files.length && context.onOpenChanges ? el("button.button.small", { text: t("Review the changes"), title: t("Accept or reject every change of this turn"),
      onclick: () => context.onOpenChanges() }) : null,
  ].filter(Boolean)));
  return details;
}

// ---------------------------------------------------------------------------
// Chat menu: trace mode of the chat; handoff import
// ---------------------------------------------------------------------------

export async function openTraceDialog(client, conversation) {
  let current = { mode: null, default: "errors" };
  try { current = await client.request(`/api/runs/${conversation.id}/trace`); } catch (_) { /* default */ }
  const { body, footer, close } = openDialog({ title: t("Trace of this chat") });
  const select = el("select", {}, TRACE_MODES.map(([value, label]) => el("option", {
    value, text: value === "default" ? `${t(label)} (${current.default})` : t(label), selected: (current.mode || "default") === value,
  })));
  body.append(el("p.muted", { text: t("A trace records the exact requests sent to the model in each turn (for diagnosis). This setting overrides the global one for this chat only.") }),
    el("label.form-field", {}, [t("Trace mode"), select]));
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Save"), onclick: async () => {
      try {
        await client.request(`/api/runs/${conversation.id}/trace`, { method: "PUT", body: { mode: select.value } });
        close();
      } catch (error) { showToast(error.message, { error: true }); }
    },
  }));
}

export function importTaskStateDialog(client, onImported) {
  const { body, footer, close } = openDialog({ title: t("Import a task state") });
  const input = el("input", { type: "file", accept: "application/json,.json" });
  body.append(el("p.muted", { text: t("A task state exported from the Run page of another session: the task continues here with its requirements, attempts and progress.") }), input);
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Import"), onclick: async () => {
      const file = input.files?.[0];
      if (!file) return;
      try {
        const state = JSON.parse(await file.text());
        const result = await client.request("/api/runs/import", { method: "POST", body: { state } });
        close();
        if (onImported) onImported(result.conversation_id);
      } catch (error) { showToast(error.message, { error: true }); }
    },
  }));
}
