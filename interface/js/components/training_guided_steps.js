// @ts-check
/**
 * PC-5.4, the five steps of the guided path (training_guided.js draws the stepper and keeps the model). Each step
 * gives {body, primary, secondary}: what it shows, its ONE primary action, the quieter ones. Everything it shows or
 * does is the Training page's own: the plan's view (training_runs.js planView), the Devices choice
 * (training_devices.js), the gate's verdict card and progress (training_gate.js), the export dialog
 * (training_export.js), the charts and the logs; only the data step has calls of its own (training_guided.py).
 *
 *   dataStep     pick a folder or file, or drop one; "Check the data" (the importer's dry run, nothing written);
 *                "Prepare it for training" (a NEW folder); the examples to read, then "I have read these examples"
 *   planStep     the base model (the one suggested for this computer marked), the Devices, "Check the plan"
 *   runStep      "Start the training" (a confirmation first), the queue, live progress, Stop, Resume, charts, logs
 *   gateStep     the gate's verdict card, its progress, "Run the gate" (its dialog asks first)
 *   exportStep   per the verdict: "Export into Ollama" and "Publish it to Hugging Face", or why it waits and
 *                "Export anyway…" (the export dialog's own confirmation)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { duration } from "./training_api.js";
import { lockReason, progressView, resultCard } from "./training_gate.js";
import { planView } from "./training_runs.js";
import { LEVELS, isActive, problemView } from "./training_guided_state.js";

const button = (text, onclick, kind = "") => el(`button.button${kind}`, { type: "button", text, onclick });
const primaryButton = (text, onclick, busy = false) => el("button.button.primary.guided-primary",
  { type: "button", text, onclick, disabled: busy, "aria-busy": busy ? "true" : null });
const note = (text, kind = "") => el(`p.guided-note${kind}`, { text });
const fact = (label, value) => (value === undefined || value === null || value === "" ? null
  : el("div.training-fact", {}, [el("span.training-fact-label", { text: label }),
    el("span.training-fact-value", { text: String(value) })]));
const rowsText = (train, validation) => t("{train} train / {validation} validation rows",
  { train: train ?? 0, validation: validation ?? 0 });

// ---------------------------------------------------------------------------------------------- 1 data

function problemsList(check) {
  const problems = check.problems || [];
  if (!problems.length) return note(t("No problem found: the data looks ready."), ".ok");
  return el("ul.guided-problems", {}, problems.map((problem) => {
    const view = problemView(problem);
    return el(`li.guided-problem.level-${view.level}`, {}, [
      el("span.guided-problem-level", { text: t(LEVELS[view.level] || view.level) }),
      el("span.guided-problem-text", { text: view.text }),
      view.details ? el("span.guided-problem-details", { text: view.details }) : null,
      view.fix ? el("span.guided-problem-fix", { text: view.fix }) : null]);
  }));
}

function checkFacts(check) {
  const tokens = check.tokens || {};
  return el("div.training-facts", {}, [
    fact(t("Format"), check.format?.detected),
    fact(t("Examples"), t("{kept} usable of {read}", { kept: check.rows?.kept ?? 0, read: check.rows?.read ?? 0 })),
    fact(t("Tokens per example"), tokens.median !== undefined
      ? t("median {median}, longest {max}", { median: Math.round(tokens.median), max: tokens.max }) : null)]);
}

function dropZone(act, busy) {
  const input = /** @type {HTMLInputElement} */ (el("input", { type: "file", hidden: true,
    accept: ".jsonl,.ndjson,.json,.csv,.tsv,.parquet,.txt,.md,.pdf,.docx",
    onchange: () => { const file = input.files?.[0]; input.value = ""; if (file) act.upload(file); } }));
  const zone = el("button.guided-drop", { type: "button", disabled: busy,
    onclick: () => input.click(), "aria-label": t("Drop a dataset file here, or choose one") }, [
    el("span.guided-drop-icon", { text: "⤓", "aria-hidden": "true" }),
    el("span", { text: busy ? t("Preparing…") : t("Drop a dataset file here, or choose one") })]);
  zone.addEventListener("dragover", (event) => { event.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (event) => {
    event.preventDefault();
    zone.classList.remove("over");
    const file = event.dataTransfer?.files?.[0];
    if (file && !busy) act.upload(file);
  });
  return el("div.guided-drop-box", {}, [zone, input]);
}

/** @param {any} ctx {catalog, m, act} */
export function dataStep({ catalog, m, act }) {
  if (m.run) {
    return { body: [note(t("Trained on {path}", { path: m.data || "?" }))], primary: null, secondary: [] };
  }
  const busy = Boolean(m.busy);
  const list = el("datalist#guided-datasets", {}, (catalog.datasets || []).filter((item) => item.clips === undefined)
    .map((item) => el("option", { value: item.path,
      label: `${item.name} · ${rowsText(item.train, item.validation)}` })));
  const path = /** @type {HTMLInputElement} */ (el("input.training-input.training-path", { name: "guided-data",
    list: "guided-datasets", value: m.data, spellcheck: false, autocomplete: "off",
    placeholder: t("Folder path"), "aria-label": t("Dataset folder or file") }));
  path.addEventListener("change", () => act.setData(path.value.trim()));
  const facts = m.facts;
  const body = [el("label.training-field", {}, [el("span.training-field-label", { text: t("Dataset folder or file") }),
    path, list]), dropZone(act, m.busy === "upload")];
  if (facts && !facts.exists) body.push(note(t("Nothing found at this path."), ".refused"));
  if (facts?.exists) {
    body.push(el("div.training-facts", {}, [fact(t("Dataset"), facts.name),
      fact(t("Training folder"), facts.ready ? rowsText(facts.train, facts.validation) : t("Not yet")),
      fact(t("Examples read"), facts.ready ? (facts.sample_read ? t("Confirmed") : t("Not yet")) : null)]));
  }
  if (m.check) body.push(checkFacts(m.check), problemsList(m.check));
  if (m.prepared) body.push(note(t("Prepared: {folder}", { folder: m.prepared }), ".ok"));
  const needsPrepare = facts?.exists && (!facts.ready || !facts.manifest);
  const toRead = facts?.ready && facts.manifest && !facts.sample_read;
  if (toRead && facts.sample) {
    body.push(el("details.guided-sample", { open: true }, [
      el("summary", { text: t("Examples to read before training") }),
      el("pre.guided-sample-text", { text: facts.sample })]));
  }
  const checking = m.busy === "check";
  const checkLabel = checking ? t("Checking…") : t("Check the data");
  const checkFirst = facts?.exists && !m.check && !m.prepared;      // a folder just prepared was checked by it
  let primary = null;
  if (checkFirst) primary = primaryButton(checkLabel, act.check, busy);
  else if (needsPrepare) {
    primary = primaryButton(m.busy === "prepare" ? t("Preparing…") : t("Prepare it for training"), act.prepare, busy);
  } else if (toRead) primary = primaryButton(t("I have read these examples"), act.readSample, busy);
  else if (facts?.exists) primary = primaryButton(t("Next: the plan"), () => act.goto(1));
  const secondary = facts?.exists && !checkFirst ? [button(checkLabel, act.check)] : [];
  if (facts?.ready && facts.manifest && !needsPrepare && (m.check?.problems || []).some((p) => p.fix === "prepare")) {
    secondary.push(button(t("Prepare a clean copy"), act.prepare));
  }
  return { body, primary, secondary };
}

// ---------------------------------------------------------------------------------------------- 2 plan

/** @param {any} ctx {catalog, m, act, devices, suggestion} */
export function planStep({ catalog, m, act, devices, suggestion }) {
  if (m.run) {
    return { body: [note(t("Base model: {path}", { path: m.base || "?" }))], primary: null, secondary: [] };
  }
  const list = el("datalist#guided-models", {}, (catalog.models || []).map((item) => el("option", { value: item.path,
    label: [item.name, item.size_gb !== undefined ? `${item.size_gb} GB` : ""].filter(Boolean).join(" · ") })));
  const base = /** @type {HTMLInputElement} */ (el("input.training-input.training-path", { name: "guided-base",
    list: "guided-models", value: m.base, spellcheck: false, autocomplete: "off", placeholder: t("Folder path"),
    "aria-label": t("Base model folder") }));
  base.addEventListener("change", () => act.setBase(base.value.trim()));
  const suggested = suggestion?.model;
  const chip = suggested ? el("div.guided-suggestion", {}, [
    el("span.guided-suggestion-badge", { text: t("Suggested for this computer") }),
    el("strong", { text: suggested.name }), el("span.guided-suggestion-why", { text: suggestion.reason }),
    m.base === suggested.path ? null : button(t("Use it"), () => act.setBase(suggested.path), ".small")])
    : note(t("No local model folder found: type its path"));
  const devicesForm = el("form.guided-devices", { onsubmit: (event) => event.preventDefault() }, [
    el("span.training-field-label", { text: t("Devices") }), devices.element]);
  const stale = m.plan && !m.planFresh;
  const body = [chip, el("label.training-field", {}, [el("span.training-field-label", { text: t("Base model folder") }),
    base, list]), devicesForm];
  if (m.busy === "plan") body.push(note(t("Planning...")));
  else if (m.planError) body.push(note(m.planError, ".refused"));
  else if (m.plan) body.push(el(`div.guided-plan${stale ? ".stale" : ""}`, {}, [planView(m.plan)]));
  const ok = m.plan?.plan?.ok && m.planFresh;
  const primary = ok ? primaryButton(t("Next: start the training"), () => act.goto(2))
    : primaryButton(t("Check the plan"), act.checkPlan, !m.base || m.busy === "plan");
  return { body, primary, secondary: [ok ? button(t("Check the plan"), act.checkPlan) : null,
    button(t("Open all settings"), act.full)] };
}

// ---------------------------------------------------------------------------------------------- 3 run

function progressBar(row) {
  const total = Number(row.total_steps) || 0;
  const step = Number(row.step) || 0;
  const share = total ? Math.min(1, step / total) : 0;
  return el("div.guided-run-meter", { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(total || 100),
    "aria-valuenow": String(total ? step : 0), "aria-label": t("Training progress") }, [
    el("span", { style: `width:${(share * 100).toFixed(1)}%` })]);
}

/** @param {any} ctx {m, act} */
export function runStep({ m, act }) {
  const row = m.row;
  if (m.queued) {
    const entry = (m.queue || []).find((item) => item.id === m.queued);
    return { body: [note(t("Waiting in the queue: it starts when the GPU is free.")),
      entry?.reason ? note(entry.reason) : null], primary: null,
    secondary: [button(t("Remove from the queue"), act.unqueue)] };
  }
  if (!m.run) {
    const plan = m.plan?.plan || {};
    const hours = m.plan?.report?.speed?.hours;
    return { body: [el("div.training-facts", {}, [fact(t("Method"), String(plan.method || "").toUpperCase()),
      fact(t("VRAM"), plan.estimated_mb ? `${Math.round(plan.estimated_mb)} MB` : null),
      fact(t("Duration"), hours ? t("about {hours} h", { hours }) : null)]),
    note(t("Nothing starts until you confirm. The GPU stays yours: a chat turn that needs it pauses the training."))],
    primary: primaryButton(m.busy === "start" ? t("Starting…") : t("Start the training"), act.start, Boolean(m.busy)),
    secondary: [] };
  }
  if (!row) return { body: [note(t("Looking for {run}…", { run: m.run }))], primary: null, secondary: [] };
  const active = isActive(row);
  const eta = duration(row.eta_s);
  const body = [el("div.guided-run-head", {}, [el("span.training-run-name", { text: row.handle }),
    el(`span.guided-run-status.status-${row.status}`, { text: t(row.status) })]),
  progressBar(row),
  el("div.training-facts", {}, [
    fact(t("Step"), row.total_steps ? `${row.step ?? 0} / ${row.total_steps}` : row.step),
    fact(t("Loss"), typeof row.loss === "number" ? row.loss.toPrecision(4) : null),
    fact(t("Time left"), active ? eta : null),
    fact(t("Speed"), row.tokens_per_s ? `${Math.round(row.tokens_per_s)} tok/s` : null),
    fact(t("Energy"), typeof row.energy_wh === "number" ? `${row.energy_wh.toFixed(1)} Wh` : null)]),
  row.reason ? note(row.reason) : null,
  row.stop_requested && active ? note(t("Stop asked: at the next step")) : null];
  const watch = [button(t("Charts"), () => act.charts(active)), button(t("Open logs"), act.logs)];
  if (active) {
    return { body, primary: null,
      secondary: [row.stop_requested ? null : button(t("Stop"), act.stop, ".guided-stop"), ...watch] };
  }
  if (row.status === "finished") {
    return { body, primary: primaryButton(t("Next: the evaluation gate"), () => act.goto(3)), secondary: watch };
  }
  return { body, primary: row.resumable ? primaryButton(t("Resume"), act.resume) : null,
    secondary: [...watch, button(t("Start a new path"), act.newPath)] };
}

// ---------------------------------------------------------------------------------------------- 4 gate

/** @param {any} ctx {m, act} */
export function gateStep({ m, act }) {
  const view = m.gate;
  if (m.row?.status !== "finished") return { body: [], primary: null, secondary: [] };
  if (!view) return { body: [note(t("Reading the gate…"))], primary: null, secondary: [] };
  const running = view.job?.running;
  const body = [running ? progressView(view.job, act.stopGate) : null, resultCard(view.record)];
  if (running) return { body, primary: null, secondary: [] };
  const judged = view.record?.status === "finished";
  return { body,
    primary: judged ? primaryButton(t("Next: export"), () => act.goto(4)) : primaryButton(t("Run the gate"), act.gate),
    secondary: judged ? [button(t("Run the gate again"), act.gate)] : [] };
}

// ---------------------------------------------------------------------------------------------- 5 export

/** @param {any} ctx {m, act} */
export function exportStep({ m, act }) {
  const view = m.gate;
  if (view?.record?.status !== "finished") return { body: [], primary: null, secondary: [] };
  const exported = m.row?.export;
  const body = [];
  if (exported?.status === "finished") {
    body.push(el("div.guided-finish", { role: "status" }, [
      el("span.guided-finish-mark", { text: "✓", "aria-hidden": "true" }),
      el("div", {}, [el("strong", { text: t("Your model is ready") }),
        el("span", { text: exported.name ? t("In Ollama as {name}", { name: exported.name }) : t("Exported") })])]));
  } else if (exported?.status === "running") {
    body.push(note(t("The export is running…")));
  } else if (exported?.status === "failed") {
    body.push(note(t("The last export failed: open the export to see why."), ".refused"));
  }
  const allowed = Boolean(view.lock?.allowed);
  if (!allowed) {
    body.push(el("div.gate-lock", {}, [el("strong", { text: t("Locked by the evaluation gate") }),
      el("span", { text: lockReason(view.lock) }),
      el("span", { text: t("To improve it: more or cleaner examples, another epoch, or more prompts in the gate.") }),
    ]));
  }
  const publish = view.adapter_path ? button(t("Publish it to Hugging Face"), act.publish) : null;
  if (exported?.status === "finished") {
    return { body, primary: null, secondary: [button(t("Export again"), act.exportRun), publish,
      button(t("Start a new path"), act.newPath)] };
  }
  if (allowed) {
    return { body, primary: primaryButton(t("Export into Ollama"), act.exportRun, exported?.status === "running"),
      secondary: [publish] };
  }
  return { body, primary: null, secondary: [button(t("Export anyway…"), act.exportRun), publish] };
}
