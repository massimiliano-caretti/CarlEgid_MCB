// @ts-check
/**
 * What the Synthetic data page shows of the engine's answers (data_builder_page.js): numbers and text.
 *
 *   reportView(report)     the validation: every problem (block, field, reason), or the run order with what each
 *                          block reads and is read by (the ordered view of the graph)
 *   previewView(preview)   the first rows: each block's value, the example made or why the row was dropped, and
 *                          the full run's estimate (rows, model calls, tokens, time, rows kept, overhead per row)
 *   runRows(runs, act)     the runs newest first: status, rows done / kept / dropped, tokens, ETA, the dataset made,
 *                          with stop / resume / "send to Training", and "Publish…" (FEAT-4) only when act.publish is
 *                          given (the page gives it once the Hugging Face upload token is on and stored)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { seconds } from "./data_builder_api.js";
import { KIND_WORDS } from "./data_builder_editor.js";

export const ACTIVE = ["queued", "running", "waiting"];
const RESUMABLE = ["stopped", "failed", "interrupted"];
export const STATUS_WORDS = { queued: mark("queued"), running: mark("making rows"), waiting: mark("waiting for the chat"),
  stopped: mark("stopped"), finished: mark("finished"), failed: mark("failed"), budget: mark("budget reached"),
  interrupted: mark("interrupted") };

const fact = (label, value) => (value === undefined || value === null || value === "" ? null
  : el("div.builder-fact", {}, [el("span.builder-fact-label", { text: label }), el("span.builder-fact-value", { text: String(value) })]));
const short = (value) => {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > 400 ? `${text.slice(0, 400)}…` : text;
};

/** The validation report. @param {any} report */
export function reportView(report) {
  if (!report) return el("p.builder-empty", { text: t("Not validated yet") });
  if (!report.ok) {
    return el("div.builder-report", {}, [
      el("p.builder-verdict.refused", { text: t("{count} problems to fix", { count: report.problems.length }) }),
      el("ul.builder-problems", {}, report.problems.map((p) => el("li", {}, [
        el("span.builder-problem-where", { text: [p.block, p.field].filter(Boolean).join(" · ") || t("recipe") }),
        el("span.builder-problem-text", { text: p.message })])))]);
  }
  const by = Object.fromEntries((report.blocks || []).map((block) => [block.id, block]));
  return el("div.builder-report", {}, [
    el("p.builder-verdict.ok", { text: t("The recipe is valid: {count} blocks in this order", { count: report.order.length }) }),
    el("ol.builder-order", {}, report.order.map((id) => {
      const block = by[id] || {};
      return el("li", {}, [el("span.builder-block-id", { text: id }), el("span.builder-block-kind", { text: t(KIND_WORDS[block.kind] || block.kind || "") }),
        block.reads?.length ? el("span.builder-block-reads", { text: t("reads {names}", { names: block.reads.join(", ") }) }) : null,
        block.read_by?.length ? el("span.builder-block-reads", { text: t("read by {names}", { names: block.read_by.join(", ") }) }) : null]);
    }))]);
}

/** The estimate of a full run from the preview's rows. @param {any} estimate */
export function estimateView(estimate) {
  if (!estimate) return null;
  return el("div.builder-facts", {}, [
    fact(t("Rows of the full run"), estimate.rows),
    fact(t("Model calls per row"), estimate.model_calls_per_row),
    fact(t("Tokens of the full run"), estimate.tokens ? `≈ ${estimate.tokens}` : ""),
    fact(t("Time of the full run"), estimate.seconds ? `≈ ${seconds(estimate.seconds)}` : ""),
    fact(t("Rows kept"), estimate.kept_share !== undefined ? `${Math.round(estimate.kept_share * 100)} %` : ""),
    fact(t("Overhead per row"), estimate.overhead_ms_per_row !== undefined ? `${estimate.overhead_ms_per_row} ms` : "")]);
}

/** The preview's rows. @param {any} preview */
export function previewView(preview) {
  if (!preview.rows?.length) return el("div", {}, [reportView(preview.report)]);
  const rows = preview.rows.map((row) => el(`div.builder-row${row.kept ? "" : ".dropped"}`, {}, [
    el("div.builder-row-head", { text: row.kept ? t("Row {index}: kept", { index: row.i })
      : t("Row {index}: dropped by {reason}", { index: row.i, reason: row.reason }) }),
    el("dl.builder-values", {}, Object.entries(row.values || {}).flatMap(([id, value]) => [el("dt", { text: id }), el("dd", { text: short(value) })])),
    row.record ? el("pre.builder-record", { text: short(JSON.stringify({ ...row.record, meta: undefined }, null, 1)) }) : null]));
  return el("div.builder-preview", {}, [
    preview.status === "failed" ? el("p.builder-verdict.refused", { text: preview.reason }) : null,
    estimateView(preview.estimate), ...rows]);
}

function progressText(progress) {
  if (!progress?.total) return "";
  const parts = [t("{done}/{total} rows, {kept} kept", { done: progress.done, total: progress.total, kept: progress.kept })];
  if (progress.tokens) parts.push(t("{tokens} tokens", { tokens: progress.tokens }));
  if (progress.eta_s) parts.push(t("about {time} left", { time: seconds(progress.eta_s) }));
  return parts.join(" · ");
}

/** The runs, newest first. @param {any[]} runs @param {any} act */
export function runRows(runs, act) {
  if (!runs.length) return [el("p.builder-empty", { text: t("No full run yet") })];
  return runs.map((run) => {
    const dropped = Object.entries(run.progress?.dropped || {}).map(([block, count]) => `${block} ${count}`).join(", ");
    const folder = run.dataset?.folder;
    return el(`div.builder-run.status-${run.status}`, {}, [
      el("div.builder-run-head", {}, [el("span.builder-run-name", { text: run.id }),
        el("span.builder-run-status", { text: t(STATUS_WORDS[run.status] || run.status) })]),
      el("div.builder-run-progress", { text: progressText(run.progress) }),
      dropped ? el("div.builder-run-note", { text: t("dropped: {list}", { list: dropped }) }) : null,
      run.reason ? el("div.builder-run-note", { text: run.reason }) : null,
      folder ? el("div.builder-run-note.builder-mono", { text: folder }) : null,
      el("div.builder-buttons", {}, [
        ACTIVE.includes(run.status) ? el("button.button.small", { type: "button", text: t("Stop the run"), onclick: () => act.stop(run.id) }) : null,
        RESUMABLE.includes(run.status) ? el("button.button.small", { type: "button", text: t("Resume the run"), onclick: () => act.resume(run.id) }) : null,
        folder ? el("button.button.small.primary", { type: "button", text: t("Send to Training"), onclick: () => act.train(folder) }) : null,
        folder && act.publish ? el("button.button.small", { type: "button", text: t("Publish to Hugging Face…"),
          title: t("To a Hugging Face dataset repository of yours, private by default"), onclick: () => act.publish(folder) }) : null])]);
  });
}
