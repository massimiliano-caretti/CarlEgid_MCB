// @ts-check
/**
 * What the API monitor page shows of a snapshot (api_monitor_page.js; engine/api/compat/monitor.py): numbers and short
 * labels only, never a prompt or an answer (the engine keeps none).
 *
 *   summaryLine(snapshot)              kept / size / since the start, or why the monitor is off
 *   groupTable(rows, lifetime)         per endpoint and model: requests, errors, first token and total (p50 / p95 of
 *                                      the kept window, or the means since the start), tokens in / out
 *   recordTable(records, filter)       the last requests newest first, filtered by endpoint and errors only
 *   endpointsOf(snapshot)              the endpoints seen, for the filter
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** "840 ms", "2.4 s", "1 min 05 s"; "" for none. */
export function duration(ms) {
  if (typeof ms !== "number" || !isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, "0")} s`;
}

const pair = (a, b) => (a === null || a === undefined ? "" : `${duration(a)} / ${duration(b)}`);
const tokens = (input, output) => (input || output ? `${input || 0} / ${output || 0}` : "");
const isError = (record) => record.status >= 400 || Boolean(record.error);

function table(headers, rows, className) {
  return el("div.api-monitor-scroll", {}, [el(`table.api-monitor-table.${className}`, {}, [
    el("thead", {}, [el("tr", {}, headers.map((label) => el("th", { scope: "col", text: label })))]),
    el("tbody", {}, rows),
  ])]);
}

export function summaryLine(snapshot) {
  if (!snapshot?.enabled) return t("The monitor is off: set integrations.openai_api.monitor_size above 0");
  const since = new Date((snapshot.since || 0) * 1000).toLocaleString();
  return t("{kept} of the last {size} requests kept, {total} since {since}",
    { kept: snapshot.kept, size: snapshot.size, total: snapshot.total, since });
}

export function groupTable(rows, lifetime) {
  if (!rows?.length) return el("p.api-monitor-empty", { text: t("No /v1 request yet") });
  const headers = [t("Endpoint"), t("Model"), t("Requests"), t("Errors"),
    lifetime ? t("First token (mean)") : t("First token p50 / p95"), lifetime ? t("Total (mean)") : t("Total p50 / p95"),
    t("Tokens in / out")];
  return table(headers, rows.map((row) => el(`tr${row.errors ? ".has-errors" : ""}`, {}, [
    el("td.api-monitor-endpoint", { text: row.endpoint }), el("td", { text: row.model || "-" }),
    el("td.number", { text: String(row.count) }), el("td.number", { text: String(row.errors) }),
    el("td.number", { text: lifetime ? duration(row.ttft_mean_ms) : pair(row.ttft_p50_ms, row.ttft_p95_ms) }),
    el("td.number", { text: lifetime ? duration(row.total_mean_ms) : pair(row.total_p50_ms, row.total_p95_ms) }),
    el("td.number", { text: tokens(row.prompt_tokens, row.completion_tokens) }),
  ])), "api-monitor-groups");
}

/** @param {any[]} records @param {{endpoint?: string, errorsOnly?: boolean}} filter */
export function recordTable(records, { endpoint = "", errorsOnly = false } = {}) {
  const shown = (records || []).filter((r) => (!endpoint || r.endpoint === endpoint) && (!errorsOnly || isError(r)));
  if (!shown.length) return el("p.api-monitor-empty", { text: t("No /v1 request yet") });
  const headers = [t("Time"), t("Endpoint"), t("Model"), t("Client"), t("Caller"), t("Status"), t("First token"),
    t("Total"), t("Tokens in / out"), t("Error")];
  return table(headers, shown.map((r) => el(`tr${isError(r) ? ".has-errors" : ""}`, {}, [
    el("td", { text: new Date(r.started * 1000).toLocaleTimeString() }),
    el("td.api-monitor-endpoint", {}, [r.endpoint, r.stream ? el("span.api-monitor-badge", { text: t("stream") }) : null]),
    el("td", { text: r.model || "-" }), el("td", { text: r.client || "-" }), el("td", { text: r.caller || "" }),
    el(`td.number.status-${Math.floor((r.status || 0) / 100)}xx`, { text: String(r.status || "") }),
    el("td.number", { text: duration(r.ttft_ms) }), el("td.number", { text: duration(r.total_ms) }),
    el("td.number", { text: tokens(r.prompt_tokens, r.completion_tokens) }),
    el("td.api-monitor-error", { text: r.error || "" }),
  ])), "api-monitor-records");
}

export function endpointsOf(snapshot) {
  const seen = new Set([...(snapshot?.records || []), ...(snapshot?.lifetime || [])].map((r) => r.endpoint));
  return [...seen].filter(Boolean).sort();
}
