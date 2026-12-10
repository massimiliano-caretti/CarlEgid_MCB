// @ts-check
/**
 * The Training page's export dialog (UNS-1, UNS-7): finetune_run export through POST /api/training/runs/{h}/export.
 *
 *   Source         the final adapter (default), the latest or best checkpoint, or any checkpoint by name, each with
 *                  its step, train / eval loss, size and time (GET /api/training/runs/{h}/checkpoints, read when the
 *                  dialog opens; without it only the final adapter is offered, as before)
 *   Route          the adapter on its Ollama base, merged into the base as GGUF, or (FEAT-16) merged and quantized
 *                  to NVFP4 for vLLM (a folder in the run, no Ollama model: Ollama base, name and GGUF options off)
 *   Quantisation   the types the installed llama-quantize lists (else the four of before), and the importance
 *                  matrix (merged route) over the run's training data or a local text file
 *   Plan / Run     "Plan the export" shows the plan (nothing runs); "Run the export" plans first, shows the plan in
 *                  the confirmation, and runs only after it
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { trainingApi } from "./training_api.js";
import { lockReason } from "./training_gate.js";

const QUANTS = ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"];         // offered when the engine does not list its own

const field = (label, control) => el("label.training-field", {}, [el("span.training-field-label", { text: label }), control]);
const loss = (value) => (typeof value === "number" ? value.toPrecision(4) : "-");

/** One source's label: its name, step, losses and size. @param {any} row */
export function sourceLabel(row) {
  const name = row.name === "final" ? t("Final adapter") : row.name;
  return t("{name}: step {step}, train loss {train}, eval loss {eval}, {size} MB",
    { name, step: row.step ?? "-", train: loss(row.train_loss), eval: loss(row.eval_loss), size: row.size_mb ?? "-" });
}

/** The source choices of a checkpoints answer (final first, then latest / best, then each checkpoint). @param {any} data */
export function sourceOptions(data) {
  const rows = data?.checkpoints || [];
  const saved = rows.filter((row) => row.name !== "final");
  const final = rows.find((row) => row.name === "final");
  const options = [{ value: "", text: final ? sourceLabel(final) : t("Final adapter") }];
  if (saved.length) options.push({ value: "latest", text: t("Latest checkpoint ({name})", { name: saved.at(-1).name }) });
  if (data?.best) options.push({ value: "best", text: t("Best by eval loss ({name})", { name: data.best }) });
  return options.concat(saved.slice().reverse().map((row) => ({ value: row.name, text: sourceLabel(row) })));
}

/** The plan as the dialog shows it before a run. @param {any} plan */
export function planSummary(plan) {
  const lines = [plan.route === "nvfp4" ? t("Route: {route}, folder {folder}", { route: plan.route, folder: plan.outputs?.nvfp4 || "-" })
    : t("Route: {route}, Ollama model {name}", { route: plan.route, name: plan.name })];
  if (plan.checkpoint) lines.push(t("From {name} (step {step})", { name: plan.checkpoint.name, step: plan.checkpoint.step ?? "-" }));
  if (typeof plan.disk_mb === "number") lines.push(t("Disk: about {gb} GB", { gb: (plan.disk_mb / 1024).toFixed(1) }));
  if (plan.ram_mb) lines.push(t("RAM for the merge: about {gb} GB", { gb: (plan.ram_mb / 1024).toFixed(1) }));
  const matrix = plan.imatrix;
  if (matrix) {
    lines.push(matrix.reused ? t("Importance matrix: reused from the cache")
      : t("Importance matrix: about {minutes} min, {layers} layers on the GPU, {threads} threads",
        { minutes: Math.max(1, Math.round((matrix.seconds_estimate || 0) / 60)), layers: matrix.ngl, threads: matrix.threads }));
  }
  lines.push(t("{count} steps", { count: (plan.commands || []).length }));
  return lines.join("\n");
}

/**
 * PC-5.3: the lock of the evaluation gate. Without a "better" verdict "Run the export" stays off, with the reason, the
 * way to the gate and "Export anyway…" (a confirmation, then the request says `anyway`); planning is never locked.
 * @param {any} lock @param {HTMLElement} runButton @param {() => void} [onGate]
 */
function gateLock(lock, runButton, onGate) {
  const state = { anyway: false };
  if (!lock || lock.allowed) return { box: null, state };
  runButton.setAttribute("disabled", "");
  const note = el("span", { text: lockReason(lock) });
  const anyway = el("button.button.small", { type: "button", text: t("Export anyway…") });
  anyway.addEventListener("click", async () => {
    const asked = t("The evaluation gate has not shown this run to be better than its base. Export it anyway?");
    if (!await confirmDialog(t("Export without a better verdict?"), asked, t("Export anyway"))) return;
    state.anyway = true;
    runButton.removeAttribute("disabled");
    note.textContent = t("Exporting anyway: your choice, past the evaluation gate.");
    anyway.remove();
  });
  const box = el("div.gate-lock", {}, [el("strong", { text: t("Locked by the evaluation gate") }), note,
    el("div.training-buttons", {}, [onGate ? el("button.button.small", { type: "button",
      text: t("Open the evaluation gate"), onclick: onGate }) : null, anyway])]);
  return { box, state };
}

/** @param {any} client @param {any} run @param {{lock?: any, onGate?: () => void}} [options] */
export function openExport(client, run, { lock = null, onGate } = {}) {
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Export {run} into Ollama", { run: run.handle }), wide: true }));
  const source = el("select.training-input", { name: "checkpoint" }, [el("option", { value: "", text: t("Final adapter") })]);
  const route = el("select.training-input", { name: "route" }, [el("option", { value: "adapter", text: t("Adapter on its Ollama base") }),
    el("option", { value: "merged", text: t("Merged into the base, as GGUF") }),
    el("option", { value: "nvfp4", text: t("Merged, NVFP4 for vLLM (4-bit, no Ollama)") })]);
  const base = el("input.training-input", { placeholder: t("Ollama model of the same base weights"), spellcheck: false });
  const name = el("input.training-input", { placeholder: t("Name of the new Ollama model"), spellcheck: false });
  const quantize = el("select.training-input", { name: "quantize" }, [el("option", { value: "", text: "-" }), ...QUANTS.map((q) => el("option", { value: q, text: q }))]);
  const imatrix = el("input", { type: "checkbox", name: "imatrix" });
  const calibration = el("select.training-input", { name: "calibration_source" }, [el("option", { value: "train", text: t("The run's training data") }),
    el("option", { value: "file", text: t("A local text file") })]);
  const calibrationFile = el("input.training-input", { name: "calibration", placeholder: t("Path of a local text file"), spellcheck: false });
  const hint = el("p.training-export-hint");
  const out = el("pre.training-export-out");
  let imatrixTypes = [];
  const sync = () => {
    const merged = route.value === "merged";
    base.disabled = name.disabled = route.value === "nvfp4";
    quantize.disabled = !merged;
    imatrix.disabled = !merged || !imatrixTypes.length;
    calibration.disabled = calibrationFile.disabled = imatrix.disabled || !imatrix.checked;
    calibrationFile.hidden = calibration.value !== "file";
  };
  [route, imatrix, calibration].forEach((control) => control.addEventListener("change", sync));
  sync();
  trainingApi.checkpoints(client, run.handle).then((data) => {
    source.replaceChildren(...sourceOptions(data).map((option) => el("option", option)));
    const offered = data?.export?.quantize?.length ? data.export.quantize : QUANTS;
    quantize.replaceChildren(el("option", { value: "", text: "-" }), ...offered.map((q) => el("option", { value: q, text: q })));
    imatrixTypes = data?.export?.imatrix ? data.export.imatrix_types || [] : [];
    hint.textContent = data?.export?.imatrix ? t("Importance matrix types: {types}", { types: imatrixTypes.join(", ") })
      : t("No importance matrix here: {missing} not found", { missing: (data?.export?.imatrix_missing || []).join(", ") || "llama.cpp" });
    if (!data?.best && data?.best_reason) hint.textContent += ` · ${data.best_reason}`;
    sync();
  }).catch((error) => { hint.textContent = error.message; });
  const runButton = el("button.button.primary", { text: t("Run the export"), onclick: () => runIt() });
  const gate = gateLock(lock, runButton, onGate && (() => { close(); onGate(); }));
  const request = (runIt) => ({ ...asked(runIt), ...(runIt && gate.state.anyway ? { anyway: true } : {}) });
  const asked = (runIt) => {
    const merged = route.value === "merged";
    const withMatrix = merged && imatrix.checked && !imatrix.disabled;
    const ollama = route.value !== "nvfp4";
    return { route: route.value, ollama_base: ollama ? base.value.trim() || null : null, name: ollama ? name.value.trim() || null : null,
      quantize: merged ? quantize.value || null : null, checkpoint: source.value || null, imatrix: withMatrix,
      calibration: withMatrix && calibration.value === "file" ? calibrationFile.value.trim() || null : null, run: runIt, confirm: runIt };
  };
  const show = (plan) => { out.textContent = [planSummary(plan), plan.modelfile, ...(plan.commands || []), ...(plan.notes || [])].filter(Boolean).join("\n\n"); };
  const planIt = async () => {
    try { show(await trainingApi.exportRun(client, run.handle, request(false))); } catch (error) { out.textContent = error.message; }
  };
  const runIt = async () => {
    let plan;
    try { plan = await trainingApi.exportRun(client, run.handle, request(false)); } catch (error) { out.textContent = error.message; return; }
    show(plan);
    const summary = planSummary(plan).replaceAll("\n", " · ");
    const what = plan.route === "nvfp4" ? t("It merges the model and writes an NVFP4 folder for vLLM (no Ollama model).")
      : t("It converts the model and runs ollama create.");
    if (!await confirmDialog(t("Run the export?"), `${what} ${summary}`, t("Run"))) return;
    try {
      show(await trainingApi.exportRun(client, run.handle, request(true)));
      showToast(t("Export started"));
    } catch (error) { out.textContent = error.message; }
  };
  body.append(...(gate.box ? [gate.box] : []), el("div.training-grid", {}, [
    field(t("Source"), source),
    field(t("Route"), route),
    field(t("Ollama base"), base),
    field(t("Name"), name),
    field(t("Quantisation"), quantize),
    el("label.training-field.training-check", {}, [imatrix, el("span.training-field-label", { text: t("Importance matrix (imatrix)") })]),
    field(t("Calibration text"), calibration),
    field(t("Calibration file"), calibrationFile),
  ]), hint, out);
  footer.append(el("button.button", { text: t("Close"), onclick: () => close() }),
    el("button.button", { text: t("Plan the export"), onclick: () => planIt() }), runButton);
}
