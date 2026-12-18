// @ts-check
/**
 * The evaluation lab (LAB-1; engine/api/routes/system/eval_lab.py, docs/LAB.md): a section of the Model Arena page,
 * owner only. Fetched once the page is drawn (never blocking it), and again after an action; nothing at start-up.
 *
 *   headline   verified correct solutions per hour, the same model on the same cases, its change since the previous
 *              comparable run, and the runs over time as bars (one per run, tallest = best)
 *   gate       the last release gate: passed or blocked, the lost cases, how many need a live run; "Run the gate
 *              now" (POST /api/lab/gate: a child process with the scripted model, a few seconds, no model)
 *   offers     the replays that did better than their original: kept as conquered cases only by a click (as a
 *              regression case, or as an unseen one: EV-9)
 *   cases      the conquered cases: deterministic (the gate runs them) or needing a live run, with their set
 *              (development / regression / unseen: an unseen case comes without its title) and their last result
 *   A/B        the newest verdicts of scripts/eval/lab_ab.py (keep / reject / no gain / inconclusive, and why a run
 *              was not decided: its pre-registration or cases changed, or it did not finish)
 *   idle runs  the switch, shown read only: OFF until the owner confirms it (lab.idle_runs)
 *
 * Words carry the meaning, never colour alone; the bars have a text alternative.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const part = (value) => encodeURIComponent(String(value));
const MAX_BARS = 30;

export const labApi = {
  view: (client) => client.request("/api/lab"),
  gate: (client) => client.request("/api/lab/gate", { method: "POST", body: {} }),
  pin: (client, replayId, set = "regression") => client.request(`/api/lab/offers/${part(replayId)}/pin`, { method: "POST", body: { expect: "not_worse", set } }),
  dismiss: (client, replayId) => client.request(`/api/lab/offers/${part(replayId)}`, { method: "DELETE" }),
};

const DECISIONS = { keep: () => t("Keep"), reject: () => t("Reject"), no_gain: () => t("No gain"), inconclusive: () => t("Not decided") };
const SKIPS = { tool_missing: () => t("tool missing"), no_baseline: () => t("no baseline") };
const SETS = { development: () => t("Development"), regression: () => t("Regression"), unseen: () => t("Unseen") };
const PROBLEMS = { plan_missing: () => t("its pre-registration is missing"), plan_changed: () => t("its pre-registration changed during the run"),
  cases_changed: () => t("its cases changed during the run"), incomplete: () => t("the run did not finish") };
const setText = (name) => (SETS[name] || SETS.regression)();
/** A case's name in the lists: an unseen case's title never reaches the page (EV-9), its id stands in. */
const caseName = (row, id) => (row.hidden || (!row.title && row.set === "unseen") ? t("Unseen case {id}", { id }) : row.title || id);

/** The headline number and the runs over time. */
export function headlineView(metric) {
  const head = metric?.headline;
  if (!head) return el("p.lab-empty", { text: t("No suite run yet: pin conquered cases from a replay and run your regression suite") });
  const value = head.verified_per_hour ?? 0;
  const delta = head.delta === null || head.delta === undefined ? "" : `${head.delta >= 0 ? "▲ +" : "▼ "}${head.delta}`;
  const points = (metric.series || []).filter((p) => p.model === head.model && p.task_set === head.task_set).slice(-MAX_BARS);
  const top = Math.max(1, ...points.map((p) => p.verified_per_hour || 0));
  const bars = el("div.lab-bars", { role: "img", "aria-label": t("Verified solutions per hour, run by run: {values}",
    { values: points.map((p) => p.verified_per_hour ?? 0).join(", ") }) },
  points.map((p) => el("span.lab-bar", { title: `${p.at}: ${p.verified_per_hour ?? 0}`,
    style: `height: ${Math.max(4, Math.round(((p.verified_per_hour || 0) / top) * 100))}%` })));
  return el("div.lab-headline", {}, [
    el("div.lab-figure", {}, [el("span.lab-number", { text: String(value) }),
      el("span.lab-unit", { text: t("verified correct solutions per hour") })]),
    el("p.lab-sub", { text: t("Same model, same cases, no regressions: {model}, {verified} of {cases} verified, {regressions} regressions",
      { model: head.model, verified: head.verified, cases: head.cases, regressions: head.regressions }) }),
    delta ? el("p.lab-delta", { text: t("{delta} since the previous comparable run", { delta }) }) : null,
    points.length > 1 ? bars : null]);
}

/** The last release gate and the button that runs it. */
export function gateView(gate, running, onRun) {
  const state = !gate ? t("Never run yet") : gate.ok ? t("Gate passed") : t("Gate blocked");
  const button = el("button.button", { type: "button", text: running ? t("Gate running...") : t("Run the gate now"), disabled: running, onclick: onRun });
  const rows = [el("div.lab-gate-head", {}, [el(`span.lab-pill.${!gate ? "none" : gate.ok ? "ok" : "blocked"}`, { text: state }), button])];
  if (gate) {
    const d = gate.deterministic || {};
    rows.push(el("p.lab-sub", { text: t("{passed} of {cases} deterministic cases passed, in {seconds} s", { passed: d.passed ?? 0, cases: d.cases ?? 0, seconds: gate.seconds }) }));
    for (const lost of gate.lost || []) rows.push(el("p.lab-lost", { text: t("Lost: {title}", { title: caseName(lost, lost.case_id) }) + (lost.error ? ` (${lost.error})` : "") }));
    const live = (gate.needs_live_run || []).length;
    if (live) rows.push(el("p.lab-sub", { text: t("{count} model-dependent cases need a live run (they never block)", { count: live }) }));
  }
  return el("div.lab-gate", {}, rows);
}

function lastText(last) {
  if (!last) return "–";
  if (last.skipped) return (SKIPS[last.skipped] || (() => last.skipped))();
  return last.passed ? t("passed") : t("failed");
}

/** The conquered cases. */
export function casesView(ledger) {
  if (!ledger?.length) return el("p.lab-empty", { text: t("Nothing yet") });
  const head = el("tr", {}, [t("Case"), t("Kind"), t("Set"), t("Last result")].map((name) => el("th", { scope: "col", text: name })));
  return el("table.lab-table", {}, [el("thead", {}, [head]), el("tbody", {}, ledger.map((row) => el("tr", {}, [
    el("th", { scope: "row", text: caseName(row, row.id) }),
    el("td", {}, [el(`span.lab-chip.${row.deterministic ? "det" : "live"}`, { text: row.deterministic ? t("Deterministic") : t("Needs a live run") })]),
    el("td", { text: setText(row.set) }),
    el("td", { text: lastText(row.last) })])))]);
}

/** The newest A/B verdicts. */
export function abView(verdicts) {
  if (!verdicts?.length) return el("p.lab-empty", { text: t("Nothing yet") });
  const why = (v) => [
    ...((v.unseen_lost || []).length ? [t("{count} unseen cases lost", { count: v.unseen_lost.length })] : []),
    ...(v.problems || []).map((code) => (PROBLEMS[code] || (() => code))())];
  return el("ul.lab-list", {}, verdicts.map((v) => el("li", {}, [
    el(`span.lab-chip.${v.decision === "keep" ? "det" : "live"}`, { text: (DECISIONS[v.decision] || (() => v.decision))() }),
    el("code", { text: ` ${v.switch}: ${JSON.stringify(v.off)} → ${JSON.stringify(v.on)}` }),
    why(v).length ? el("span.lab-sub", { text: ` (${why(v).join("; ")})` }) : null])));
}

/** The idle runs' switch: read only, off until the owner confirms it. */
export function idleView(idle) {
  const box = el("input", { type: "checkbox", disabled: true, checked: Boolean(idle?.enabled) });
  return el("div.lab-idle", {}, [
    el("label.arena-check", {}, [box, el("span", { text: t("Unattended runs while the computer is idle") })]),
    el("p.lab-sub", { text: idle?.enabled
      ? t("On: {window}, at most {minutes} minutes a night; it stops at once when the chat is used", { window: idle.window, minutes: idle.max_minutes })
      : t("Off until the owner confirms it (setting lab.idle_runs)") })]);
}

/** The box: refresh() fetches the lab again (one request). */
export function labBox(client) {
  const element = el("div.lab", { "aria-live": "polite" });
  let running = false;
  const section = (title, body) => el("div.lab-part", {}, [el("h3.lab-title", { text: title }), body]);
  const draw = (view) => {
    const offers = (view.offers || []).map((offer) => el("li.lab-offer", {}, [
      el("span", { text: offer.title }),
      offer.fixed_failure ? el("span.lab-chip.det", { text: t("Fixed failure") }) : null,
      el("button.button.primary", { type: "button", text: t("Keep as a conquered case"), onclick: () => act(() => labApi.pin(client, offer.replay_id), t("Kept as a conquered case")) }),
      el("button.button", { type: "button", text: t("Keep as an unseen case"), title: t("A held-out case: development tools never see its content; only the gate and the A/B run it"),
        onclick: () => act(() => labApi.pin(client, offer.replay_id, "unseen"), t("Kept as an unseen case")) }),
      el("button.button", { type: "button", text: t("Dismiss"), onclick: () => act(() => labApi.dismiss(client, offer.replay_id)) })]));
    element.replaceChildren(...[
      headlineView(view.metric),
      section(t("Release gate"), gateView(view.gate, running || view.gate_running, runGate)),
      offers.length ? section(t("Better replays to keep"), el("ul.lab-list", {}, offers)) : null,
      section(t("Conquered cases"), casesView(view.ledger)),
      (view.problems || []).length ? el("p.lab-lost", { text: t("Unusable case files: {count}", { count: view.problems.length }) }) : null,
      section(t("A/B verdicts"), abView(view.ab)),
      idleView(view.idle)].filter(Boolean));
  };
  const refresh = async () => {
    try { draw(await labApi.view(client)); } catch (error) { element.replaceChildren(el("p.lab-empty", { text: error.message })); }
  };
  const act = async (call, done = "") => {
    try { await call(); if (done) showToast(done); } catch (error) { showToast(error.message, { error: true }); }
    await refresh();
  };
  const runGate = async () => {
    running = true;
    await refresh();
    try {
      const report = await labApi.gate(client);
      showToast(report.ok ? t("Release gate passed") : t("Release gate blocked: {count} lost cases", { count: (report.lost || []).length }), { error: !report.ok });
    } catch (error) { showToast(error.message, { error: true }); }
    running = false;
    await refresh();
  };
  return { element, refresh };
}
