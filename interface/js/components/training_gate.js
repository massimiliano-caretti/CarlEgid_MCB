// @ts-check
/**
 * PC-5.3, the evaluation gate of the Training page (engine/api/routes/system/training_gate.py): after a run, the base
 * and the tuned model answer the same held-out prompts plus one benchmark, a judge compares each pair in both orders,
 * and the verdict decides whether the run's export and Hub publishing are offered.
 *
 *   gateBadge(summary, job)     the run row's chip: the verdict and the win rate, or the gate running
 *   lockReason(lock)            why the export waits (the export dialog shows it with "Export anyway…")
 *   resultCard(record)          the verdict at a glance: the banner, the win bar with its interval, the benchmark
 *                               before / after, the models, then the samples judged (side by side, the winner marked)
 *   openGate(client, run, done) the dialog: the result, the gate running (phase, progress, Stop), and a new gate (the
 *                               three models, the prompts, the benchmark; "Serve the run through PyTorch" when the
 *                               tuned model is not in the list yet; Start asks first with what would run)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const POLL_MS = 2000;
const part = (value) => encodeURIComponent(String(value));
export const VERDICT_WORDS = { better: mark("Better than the base"), "not better": mark("Not better than the base"),
  inconclusive: mark("Inconclusive") };
const VERDICT_ICONS = { better: "✓", "not better": "✗", inconclusive: "≈" };
export const REASONS = {
  better: mark("The judge preferred the tuned model significantly more often, and the benchmark did not drop."),
  worse_arena: mark("The judge preferred the base model significantly more often."),
  worse_benchmark: mark("The tuned model lost ground on the benchmark."),
  too_few: mark("Too few decisive comparisons to tell: use more prompts."),
  benchmark_missing: mark("The benchmark could not be measured."),
  no_gain: mark("The tuned model did not win more comparisons than the base."),
  not_significant: mark("Ahead, but not by enough to be sure: use more prompts."),
  no_gate: mark("No evaluation gate yet: run it to unlock the export."),
};
const PHASES = [["base", mark("Base")], ["tuned", mark("Tuned")], ["judge", mark("Judge")]];
const pct = (value) => (typeof value === "number" ? `${Math.round(value * 100)}%` : "-");
const slug = (verdict) => String(verdict).replace(" ", "-");

export const gateApi = {
  gates: (client) => client.request("/api/training/gates"),
  catalog: (client) => client.request("/api/training/gate/catalog"),
  view: (client, handle) => client.request(`/api/training/runs/${part(handle)}/gate`),
  start: (client, handle, body) => client.request(`/api/training/runs/${part(handle)}/gate`, { method: "POST", body }),
  stop: (client) => client.request("/api/training/gate/stop", { method: "POST" }),
  serve: (client, name, path) => client.request("/api/steering/models", { method: "PUT", body: { name, path } }),
};

/** A run row's export lock from its gate summary (the engine checks it again: 423). @param {any} summary */
export function lockOf(summary) {
  if (summary?.status === "finished" && summary.verdict === "better") {
    return { allowed: true, verdict: "better", code: "better" };
  }
  const verdict = summary?.status === "finished" ? summary.verdict || null : null;
  return { allowed: false, verdict, code: verdict ? summary.code || "not_better" : "no_gate" };
}

/** Why the export waits ("" when it is offered). @param {any} lock */
export function lockReason(lock) {
  if (!lock || lock.allowed) return "";
  return t(REASONS[lock.code] || (lock.verdict ? VERDICT_WORDS[lock.verdict] : REASONS.no_gate) || lock.code);
}

/** The run row's chip. @param {any} summary @param {any} [job] */
export function gateBadge(summary, job) {
  if (job?.running) return el("span.gate-chip.running", { text: t("Gate {done}/{total}", job) });
  if (!summary?.verdict) return null;
  const rate = typeof summary.win_rate === "number" ? ` · ${pct(summary.win_rate)}` : "";
  const words = t(VERDICT_WORDS[summary.verdict] || summary.verdict);
  const icon = VERDICT_ICONS[summary.verdict] || "";
  return el(`span.gate-chip.verdict-${slug(summary.verdict)}`, { text: `${icon} ${words}${rate}` });
}

/** The win bar: tuned wins, ties, base wins; under it the 95% interval of the tuned share of the decisive pairs. */
function winBar(arena) {
  const judged = arena.judged || 0;
  const counts = [arena.won || 0, arena.ties || 0, arena.lost || 0];
  const bar = el("div.gate-bar", { role: "img", "aria-label": t("{won} won, {ties} ties, {lost} lost",
    { won: counts[0], ties: counts[1], lost: counts[2] }) }, [
    el("span.gate-bar-won", { title: t("Tuned wins: {count}", { count: counts[0] }) }),
    el("span.gate-bar-tie", { title: t("Ties: {count}", { count: counts[1] }) }),
    el("span.gate-bar-lost", { title: t("Base wins: {count}", { count: counts[2] }) })]);
  const grow = () => /** @type {any[]} */ (Array.from(bar.children)).forEach((node, index) => {
    node.style.width = judged ? `${(100 * counts[index]) / judged}%` : "0%";
  });
  (globalThis.requestAnimationFrame || ((fn) => fn(0)))(grow);      // grows from zero: the eye follows the split
  const low = arena.share_lo, high = arena.share_hi;
  const interval = typeof low === "number" ? el("div.gate-interval", { title: t("95% interval of the tuned share") }, [
    el("span.gate-interval-range", { style: `left:${low * 100}%;width:${(high - low) * 100}%` }),
    el("span.gate-interval-mid")]) : null;
  return el("div.gate-arena", {}, [
    el("div.gate-legend", {}, [el("span.won", { text: t("Tuned {count}", { count: counts[0] }) }),
      el("span.tie", { text: t("Ties {count}", { count: counts[1] }) }),
      el("span.lost", { text: t("Base {count}", { count: counts[2] }) })]),
    bar, interval,
    el("p.gate-numbers", { text: t(
      "Win rate {rate} · 95% interval {lo}–{hi} of the decisive pairs · sign test p {p}",
      { rate: pct(arena.win_rate), lo: pct(low), hi: pct(high), p: arena.sign_p ?? "-" }) }),
    arena.unjudged ? el("p.gate-note", { text: t("{count} pairs left out: the judge's answer could not be read",
      { count: arena.unjudged }) }) : null,
  ]);
}

function benchmarkTile(bench) {
  if (!bench?.chosen) return el("div.gate-tile.muted", { text: t("No benchmark chosen") });
  if (!bench.cases) {
    return el("div.gate-tile.muted", { text: t("Benchmark {name}: not measured", { name: bench.name }) });
  }
  const delta = bench.delta_points || 0;
  const trend = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
  return el("div.gate-tile", {}, [
    el("span.gate-tile-label", { text: t("Benchmark {name}", { name: bench.name }) }),
    el("span.gate-tile-value", { text: `${bench.base_passed}/${bench.cases} → ${bench.tuned_passed}/${bench.cases}`,
    }),
    el(`span.gate-delta.${trend}`, { text: t("{delta} points · p {p}",
      { delta: `${delta > 0 ? "+" : ""}${delta}`, p: bench.mcnemar_p ?? "-" }) }),
  ]);
}

function sampleView(sample) {
  const side = (who, text) => el(`div.gate-answer${sample.winner === who ? ".winner" : ""}`, {}, [
    el("span.gate-answer-who", { text: who === "tuned" ? t("Tuned") : t("Base") }), el("p", { text: text || "-" })]);
  const reasons = (sample.votes || []).map((vote) => vote.reason).filter(Boolean);
  const sign = sample.winner === "tuned" ? "▲" : sample.winner === "base" ? "▼" : "=";
  return el("details.gate-sample", {}, [
    el("summary", {}, [el(`span.gate-sample-mark.${sample.winner || "none"}`, { text: sign }),
      el("span", { text: String(sample.prompt).slice(0, 140) })]),
    el("p.gate-prompt", { text: sample.prompt }),
    el("div.gate-answers", {}, [side("base", sample.base), side("tuned", sample.tuned)]),
    reasons.length ? el("p.gate-note", { text: t("Judge: {reasons}", { reasons: reasons.join(" / ") }) }) : null,
  ]);
}

/** The verdict at a glance. @param {any} record */
export function resultCard(record) {
  if (!record) return el("p.training-empty", { text: t(REASONS.no_gate) });
  if (record.status !== "finished") {
    return el("p.gate-note", { text: t("The last gate was stopped before its verdict.") });
  }
  const verdict = record.verdict || "inconclusive";
  const models = record.models || {};
  const samples = record.samples || [];
  return el(`div.gate-card.verdict-${slug(verdict)}`, {}, [
    el("div.gate-hero", {}, [
      el("span.gate-hero-icon", { text: VERDICT_ICONS[verdict] || "?", "aria-hidden": "true" }),
      el("div.gate-hero-text", {}, [el("strong", { text: t(VERDICT_WORDS[verdict] || verdict) }),
        el("span", { text: t(REASONS[record.code] || record.why || "") })]),
      el("span.gate-hero-number", { text: pct(record.arena?.win_rate), title: t("Win rate (ties count half)") })]),
    winBar(record.arena || {}),
    el("div.gate-tiles", {}, [benchmarkTile(record.benchmark),
      el("div.gate-tile", {}, [el("span.gate-tile-label", { text: t("Models") }),
        el("span.gate-tile-models", { text: t("{base} vs {tuned}, judged by {judge}",
          { base: models.base, tuned: models.tuned, judge: models.judge }) })])]),
    el("details.gate-samples", {}, [el("summary", { text: t("Samples judged ({count})", { count: samples.length }) }),
      ...samples.map(sampleView)]),
  ]);
}

/** The gate running: its phases, its progress, Stop. @param {any} job @param {() => void} onStop */
export function progressView(job, onStop) {
  const index = PHASES.findIndex(([id]) => id === job.phase);
  const phases = PHASES.map(([id, label], position) => el(
    `span.gate-phase${position < index ? ".done" : ""}${id === job.phase ? ".now" : ""}`, { text: t(label) }));
  return el("div.gate-progress", {}, [
    el("div.gate-phases", {}, phases),
    el("div.gate-meter", {}, [el("span", { style: `width:${job.total ? (100 * job.done) / job.total : 0}%` })]),
    el("p.gate-note", { text: job.waiting_chat ? t("Waiting for the chat turn to end: the chat always goes first")
      : t("{done} of {total} answers", { done: job.done, total: job.total }) }),
    job.running ? el("button.button.small", { type: "button", text: t("Stop the gate"), onclick: onStop }) : null,
    job.error ? el("p.training-verdict.refused", { text: job.error }) : null,
  ]);
}

const pick = (name, options, chosen) => el("select.training-input", { name }, options.map(([value, text]) =>
  el("option", { value, text, selected: value === chosen })));
const field = (label, control) => el("label.training-field", {}, [
  el("span.training-field-label", { text: label }), control]);

/**
 * The form of a new gate.
 * @param {any} client @param {any} run @param {any} view @param {any} catalog
 * @param {() => void} reload
 */
function setupForm(client, run, view, catalog, reload) {
  const models = (catalog.models || []).map((m) => [m.name, `${m.name}${m.source === "steered" ? " · PyTorch" : ""}`]);
  const choices = [["", "-"], ...models];
  const base = pick("base_model", choices, view.defaults.base);
  const tuned = pick("tuned_model", choices, view.defaults.tuned);
  const judge = pick("judge_model", choices, view.defaults.judge || catalog.settings.judge);
  const source = pick("source", [["holdout", t("Frozen evaluation set ({count})", { count: view.sources.holdout })],
    ["eval", t("The run's eval split ({count})", { count: view.sources.eval })]],
  view.sources.holdout ? "holdout" : "eval");
  const benches = (catalog.benchmarks || []).map((b) => [b.id,
    t("{name} ({count} cases)", { name: b.id, count: b.cases })]);
  const benchmark = pick("benchmark", [["", t("None")], ...benches], catalog.settings.benchmark);
  const prompts = el("input.training-input", { type: "number", name: "prompts", min: 1, max: 200,
    value: String(catalog.settings.prompts || 24) });
  const serveIt = async () => {
    try {
      await gateApi.serve(client, run.handle, view.adapter_path);
      if (view.base_folder) await gateApi.serve(client, `${run.handle}-base`, view.base_folder);
      showToast(t("Added to the model list"));
    } catch (error) { showToast(error.message, { error: true }); }
    reload();
  };
  const serve = view.has_adapter && !view.defaults.tuned ? el("button.button.small", { type: "button",
    text: t("Serve the run through PyTorch"), onclick: serveIt,
    title: t("Adds the run's adapter and its base folder to the model list (no export): both answer the same way"),
  }) : null;
  const begin = async () => {
    const request = { base_model: base.value, tuned_model: tuned.value, judge_model: judge.value, source: source.value,
      benchmark: benchmark.value, prompts: Number(prompts.value) || 24 };
    try { await gateApi.start(client, run.handle, request); } catch (error) {
      if (error.status !== 428) { showToast(error.message, { error: true }); return; }
      const what = String(error.message).replace(/^confirm first: /, "");
      if (!await confirmDialog(t("Start the evaluation gate?"), what, t("Start"))) return;
      try { await gateApi.start(client, run.handle, { ...request, confirm: true }); } catch (failure) {
        showToast(failure.message, { error: true });
        return;
      }
    }
    showToast(t("Evaluation gate started"));
    reload();
  };
  return [el("summary", { text: view.record ? t("Run the gate again") : t("Run the gate") }),
    el("p.training-field-hint", {}, [
      t("Both models answer the same held-out prompts; a third model judges each pair twice, swapped."), " ",
      t("The export unlocks only when the tuned model is better.")]),
    el("div.training-grid", {}, [field(t("Base model to beat"), base), field(t("Tuned model"), tuned),
      field(t("Judge"), judge), field(t("Prompts from"), source),
      field(t("How many prompts"), prompts), field(t("Benchmark"), benchmark)]),
    el("div.training-buttons", {}, [serve,
      el("button.button.primary", { type: "button", text: t("Start the gate"), onclick: begin })])];
}

/** @param {any} client @param {any} run @param {() => void} [onChange] */
export async function openGate(client, run, onChange) {
  const title = t("Evaluation gate: {run}", { run: run.handle });
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title, wide: true }));
  const resultBox = el("div.gate-result");
  const liveBox = el("div.gate-live");
  const setupBox = /** @type {HTMLDetailsElement} */ (el("details.gate-setup"));
  body.append(resultBox, liveBox, setupBox);
  let timer = null;
  const load = async () => {
    clearTimeout(timer);
    let view, catalog;
    try {
      [view, catalog] = await Promise.all([gateApi.view(client, run.handle), gateApi.catalog(client)]);
    } catch (error) {
      resultBox.replaceChildren(el("p.training-verdict.refused", { text: error.message }));
      return;
    }
    resultBox.replaceChildren(resultCard(view.record));
    liveBox.replaceChildren(...(view.job ? [progressView(view.job, stop)] : []));
    if (view.job?.running && body.isConnected) timer = setTimeout(load, POLL_MS);
    else if (view.job) onChange?.();
    setupBox.open = !view.record && !view.job?.running;
    setupBox.replaceChildren(...setupForm(client, run, view, catalog, load));
  };
  const stop = async () => {
    try { await gateApi.stop(client); } catch (error) { showToast(error.message, { error: true }); }
    load();
  };
  const done = () => { clearTimeout(timer); close(); };
  footer.append(el("button.button", { type: "button", text: t("Close"), onclick: done }));
  await load();
}
