// @ts-check
/**
 * The live metrics page's "Requests" group (metrics_page.js): the model calls running now (and the chat turns with
 * their context fill), then the newest calls, one row each, with a drill-down: the call's time as a waterfall
 * (waiting for the GPU, loading, reading the prompt, writing) and every number its engine reported. Only numbers:
 * CarlEgid never keeps a prompt or an answer for this page (the API monitor keeps none either).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { phaseText } from "./activity_line.js";
import { meter, waterfall } from "./metrics_charts.js";
import { NO_VALUE, clock, count, duration, explain, judge, known, rate, share } from "./metrics_format.js";
import { clientName, engineName, group, nextId, table } from "./metrics_view.js";

const STATUS = { ok: ["✓", "ok"], error: ["✕", "bad"], stopped: ["■", "watch"] };
const STATUS_WORDS = { ok: () => t("Done"), error: () => t("Failed"), stopped: () => t("Stopped") };

/** A call's outcome as icon + word. @param {any} status */
function statusCell(status) {
  const [icon, state] = STATUS[status] || ["·", "none"];
  return el(`span.metrics-status.state-${state}`, {}, [el("span", { "aria-hidden": "true", text: icon }),
    STATUS_WORDS[status]?.() || String(status || NO_VALUE)]);
}

/** @param {any} value */
const ms = (value) => duration(value);

/** A cloud call's cost as the engine counted it ("-" when none). @param {any} row */
const cost = (row) => (typeof row.cost === "number" ? `${row.cost.toFixed(4)} ${row.currency || ""}`.trim() : "-");

/** The model, and a cloud mark (icon + word) when the call left this computer. @param {any} row */
function modelCell(row) {
  const name = el("span.metrics-model", { text: row.model || "-", title: row.model || "" });
  if (!row.remote) return name;
  const tip = typeof row.cost === "number" ? t("This call left this computer (cost {cost}).", { cost: cost(row) })
    : t("This call left this computer.");
  return el("span.metrics-model-cell", {}, [name, el("span.metrics-remote", { "data-tip": tip }, [
    el("span", { "aria-hidden": "true", text: "☁" }), el("span", { text: t("cloud") }),
    el("span.visually-hidden", { text: tip })])]);
}

/** Every number of one call, in plain words. @param {any} row */
function details(row) {
  const items = [
    [t("Started"), clock(row.started)], [t("Asked by"), clientName(row.client)], [t("Model"), row.model || "-"],
    [t("Engine"), engineName(row.engine)], [t("Streamed"), row.stream ? t("yes") : t("no")],
    [t("Prompt tokens"), count(row.prompt_tokens)], [t("Reused from the cache"), count(row.cached_tokens)],
    [t("New tokens read"), count(row.fresh_tokens)], [t("Tokens written"), count(row.generated_tokens)],
    [t("Waiting for the GPU"), ms(row.queue_ms)], [t("Loading the model"), ms(row.load_ms)],
    [t("First token after"), ms(row.ttft_ms)], [t("Reading the prompt"), ms(row.prompt_ms)],
    [t("Writing"), ms(row.decode_ms)], [t("Whole call"), ms(row.e2e_ms)], [t("Between tokens"), ms(row.itl_ms)],
    [t("Writing speed"), rate(row.tokens_per_s)], [t("Prompt reading speed"), rate(row.prompt_tokens_per_s)],
    [t("Drafter"), row.drafter || t("none")], [t("Drafted tokens"), count(row.draft_tokens)],
    [t("Accepted tokens"), count(row.accepted_tokens)], [t("Acceptance"), share(row.acceptance)],
    [t("Context window"), count(row.context)], [t("Context used"), share(row.context_fill, 1)],
    [t("Left this computer"), row.remote ? t("yes") : t("no")], [t("Cost"), cost(row)],
  ];
  const notes = [];
  if (row.decode_measured) notes.push(t("The engine did not report its writing time: CarlEgid measured it."));
  if (row.error) notes.push(t("Error: {error}", { error: row.error }));
  return el("div.metrics-detail", {}, [
    waterfall(row, ms),
    el("dl.metrics-detail-list", {}, items.flatMap(([name, value]) => [el("dt", { text: name }),
      el("dd", { text: value })])),
    ...notes.map((note) => el("p.metrics-detail-note", { text: note }))]);
}

/** The phase of a running chat turn in words, as the chat's activity line says it ("waiting_gpu" was shown raw). */
function turnPhase(row) {
  if (typeof row.waiting_model_s === "number") return `${t("Waiting for the model")} ${duration(row.waiting_model_s * 1000)}`;
  if (!row.phase) return t("starting");
  const { template, params } = phaseText({ phase: row.phase, tool: row.tool });
  return t(template, params || {}).replace(/…$/, "");
}

/** One running call or chat turn, as a line. @param {any} row @param {boolean} turn */
function runningLine(row, turn) {
  const fill = turn && row.num_ctx ? (row.context_used || 0) / row.num_ctx : null;
  const bar = meter(t("Context used"));
  const judged = judge("kv", fill);
  bar.update(fill, judged.state, known(fill) ? t("{used} of {total} tokens", { used: count(row.context_used),
    total: count(row.num_ctx) }) : NO_VALUE);
  const phase = turn ? (row.waiting_slot ? t("waiting for a turn slot") : turnPhase(row))
    : row.phase === "waiting" ? t("waiting for the first token") : t("writing");
  const speed = turn ? row.step_tokens_per_s ?? row.tokens_per_s : row.tokens_per_s;
  return el("li.metrics-running-row", {}, [
    el("span.metrics-running-dot", { "aria-hidden": "true" }),
    el("span.metrics-running-model", { text: row.model || NO_VALUE }),
    el("span.metrics-running-meta", { text: [turn ? t("chat turn") : clientName(row.client), phase,
      rate(speed), duration((row.elapsed_s || 0) * 1000)].join(" · ") }),
    turn && row.num_ctx ? el("span.metrics-running-context", { "data-tip": explain("contextFill") }, [bar.node,
      el("span", { text: t("context {share}", { share: share(fill) }) })]) : null]);
}

/** "Requests": running now, the newest calls with their drill-down, the filters. */
export function buildRequests() {
  const view = { engine: "", problems: false, open: new Set() };
  let snapshot = null;
  const running = el("ul.metrics-running", { "aria-label": t("Running now") });
  const runningEmpty = el("p.metrics-empty", { text: t("Nothing is running.") });
  const waiting = el("p.metrics-waiting");
  const engines = el("select.metrics-select", { "aria-label": t("Engine"),
    onchange: () => { view.engine = engines.value; draw(); } });
  const problems = el("label.metrics-check", {}, [el("input", { type: "checkbox", onchange: (event) => {
    view.problems = Boolean(event.target.checked); draw(); } }), t("Problems only")]);
  const note = el("p.metrics-note");

  /** The first cell: the button that opens the call's details. @param {any} row */
  const opener = (row) => el("button.metrics-open", { type: "button", "data-id": String(row.id),
    "aria-expanded": String(view.open.has(row.id)), "aria-label": t("Details of the call at {time}",
      { time: clock(row.started) }), onclick: () => {
      if (view.open.has(row.id)) view.open.delete(row.id); else view.open.add(row.id);
      draw(true);
    } }, [el("span.metrics-open-icon", { "aria-hidden": "true", text: "›" }), clock(row.started)]);
  const calls = table([
    { label: t("Time"), cell: opener },
    { label: t("Asked by"), cell: (row) => clientName(row.client) },
    { label: t("Model"), cell: modelCell },
    { label: t("Engine"), cell: (row) => engineName(row.engine) },
    { label: t("Prompt"), tip: explain("promptTokens"), cell: (row) => count(row.prompt_tokens), number: true },
    { label: t("Reused"), tip: explain("hits"), cell: (row) => count(row.cached_tokens), number: true },
    { label: t("Written"), tip: explain("generated"), cell: (row) => count(row.generated_tokens), number: true },
    { label: t("Waited"), tip: explain("queue"), cell: (row) => ms(row.queue_ms), number: true },
    { label: t("Load"), tip: explain("load"), cell: (row) => ms(row.load_ms), number: true },
    { label: t("First token"), tip: explain("ttft"), cell: (row) => ms(row.ttft_ms), number: true },
    { label: t("Writing"), tip: explain("decode"), cell: (row) => ms(row.decode_ms), number: true },
    { label: t("Speed"), tip: explain("turnSpeed"), cell: (row) => rate(row.tokens_per_s), number: true },
    { label: t("Status"), cell: (row) => statusCell(row.status) },
  ], { caption: t("The newest model calls"), empty: t("No model call since the engine started") });

  /** @param {boolean} [force] */
  function draw(force = false) {
    const records = snapshot?.inference?.records || [];
    const names = [...new Set(records.map((row) => String(row.engine || "")))].sort();
    if (view.engine && !names.includes(view.engine)) names.push(view.engine);
    const options = JSON.stringify(names);
    if (engines.dataset.options !== options) {
      engines.dataset.options = options;
      engines.replaceChildren(el("option", { value: "", text: t("Every engine") }),
        ...names.map((name) => el("option", { value: name, text: engineName(name) })));
      engines.value = view.engine;
    }
    const shown = records.filter((row) => (!view.engine || row.engine === view.engine)
      && (!view.problems || row.status !== "ok"));
    const key = JSON.stringify([shown.map((row) => row.id), [...view.open]]);
    const focused = /** @type {HTMLElement | null} */ (document.activeElement);
    const focusId = focused?.classList?.contains("metrics-open") ? focused.getAttribute("data-id") : null;
    calls.update(shown, force ? `${key}:${Date.now()}` : key);
    for (const button of Array.from(calls.body.querySelectorAll(".metrics-open"))) {
      const id = Number(button.getAttribute("data-id"));
      if (!view.open.has(id) || button.closest("tr")?.nextElementSibling?.classList?.contains("metrics-detail-row")) {
        continue;
      }
      const row = shown.find((item) => item.id === id);
      const detailId = nextId("metrics-call");
      button.setAttribute("aria-controls", detailId);
      button.closest("tr")?.after(el("tr.metrics-detail-row", { id: detailId }, [el("td", { colspan: "13" },
        [details(row)])]));
    }
    if (focusId) /** @type {HTMLElement | null} */ (calls.body.querySelector(`[data-id="${focusId}"]`))?.focus();
  }

  const node = group("metrics-requests", t("Requests"), t(
    "Model calls running now and the newest ones. Only numbers are kept, in memory: never a prompt or an answer."), [
      el("h3.metrics-subtitle", { text: t("Running now") }), running, runningEmpty, waiting,
      el("div.metrics-subhead", {}, [el("h3.metrics-subtitle", { text: t("Newest calls") }),
        el("div.metrics-filters", {}, [engines, problems])]), calls.node, note]);

  /** @param {any} snap */
  function update(snap) {
    snapshot = snap;
    const calls_ = snap.inference?.running || [];
    const turns = snap.monitor?.turns?.running || [];
    const rows = [...turns.map((row) => runningLine(row, true)), ...calls_.map((row) => runningLine(row, false))];
    running.replaceChildren(...rows);
    runningEmpty.hidden = rows.length > 0;
    const wait = snap.inference?.waiting || {};
    waiting.hidden = !wait.total;
    waiting.textContent = t("Waiting for a turn slot: {turns} · waiting for the GPU: {gpu}",
      { turns: count(wait.turn_slots ?? 0), gpu: count(wait.gpu_admission ?? 0) });
    const api = snap.api_monitor || {};
    note.textContent = api.enabled
      ? t(
        "The API monitor is on ({total} /v1 requests so far): API requests sent straight to an engine count here too.",
        { total: count(api.total) })
      : t("The API monitor is off: API requests sent straight to an engine are not counted here.");
    draw();
  }
  return { node, update };
}
