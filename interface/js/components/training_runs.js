// @ts-check
/**
 * What the Training page shows of the engine's answers (training_page.js): numbers and text only (the live charts
 * are UNS-2, on hold: their place is kept empty).
 *
 *   planView(data)        finetune_read plan: method, device, window, batch x accumulation, rank / alpha, learning
 *                         rate, memory against the budget, disk, time, the notes (the "fit:" suggestions first), why
 *                         it cannot run, what to install, the sample still unread
 *   runRows(runs, act, gates)  the runs newest first: status, step / total, loss, ETA, tokens/s, checkpoints, and
 *                         the actions each one allows (stop, resume, details, use its configuration, open its
 *                         training logs, the live charts of training_charts.js, export); PC-5.3: a chat model's
 *                         finished run shows its evaluation gate's verdict (training_gate.js) and "Evaluation gate"
 *   queueRows(queue, act) the queued starts with their state and reason, each removable
 * The export dialog is training_export.js (UNS-7: checkpoint, quantisation, importance matrix, plan preview).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { duration } from "./training_api.js";
import { gateBadge } from "./training_gate.js";
import { KIND_LABELS } from "./training_kinds.js";
import { loggingNote } from "./training_logs.js";

const ACTIVE = ["waiting", "running", "paused"];
// The run and queue states as the engine names them (run_files.py, run_queue.py), shown through t(state)
export const STATE_WORDS = [mark("waiting"), mark("running"), mark("paused"), mark("finished"), mark("stopped"),
  mark("failed"), mark("refused"), mark("resumable"), mark("starting"), mark("held")];

const fact = (label, value) => (value === undefined || value === null || value === "" ? null
  : el("div.training-fact", {}, [el("span.training-fact-label", { text: label }), el("span.training-fact-value", { text: String(value) })]));
const mb = (value) => (typeof value === "number" ? `${Math.round(value)} MB` : "");

// ---------------------------------------------------------------------------------------------- the plan

/** @param {any} data the structured result of finetune_read plan */
export function planView(data) {
  const plan = data?.plan || {};
  const report = data?.report || {};
  const dataset = data?.dataset || {};
  const notes = [...(plan.notes || [])].sort((a, b) => Number(!String(a).startsWith("fit:")) - Number(!String(b).startsWith("fit:")));
  const head = plan.ok
    ? el("p.training-verdict.ok", { text: t("The plan can run: {method} on {device} ({dtype})",
      { method: String(plan.method || "").toUpperCase(), device: plan.device, dtype: plan.dtype }) })
    : el("p.training-verdict.refused", { text: t("It cannot run: {reason}", { reason: plan.reason || "?" }) });
  const hours = report.speed?.hours ? t("about {hours} h ({steps} steps)", { hours: report.speed.hours, steps: report.speed.total_steps }) : "";
  return el("div.training-plan", {}, [
    head,
    el("div.training-facts", {}, [
      fact(t("Examples"), t("{train} train / {validation} validation rows", { train: dataset.train ?? 0, validation: dataset.validation ?? 0 })),
      fact(t("Tokens per example"), plan.seq_len || null),
      fact(t("Batch x accumulation"), plan.batch_size ? `${plan.batch_size} x ${plan.grad_accum}` : null),
      fact(t("Rank / alpha"), plan.lora_rank ? `${plan.lora_rank} / ${plan.lora_alpha}` : null),
      fact(t("Learning rate"), plan.learning_rate),
      fact(t("Epochs"), plan.epochs),
      fact(t("VRAM"), plan.estimated_mb ? `${mb(plan.estimated_mb)} / ${mb(plan.budget_mb)}` : null),
      fact(t("Disk"), plan.estimated_disk_mb ? `${(plan.estimated_disk_mb / 1024).toFixed(1)} GB` : null),
      fact(t("Duration"), hours),
      fact(t("Backend"), plan.backend ? `${plan.backend}${plan.optim ? ` · ${plan.optim}` : ""}` : null),
    ]),
    data?.sample_unread ? el("p.training-warning", { text: data.sample_unread }) : null,
    ...(report.warnings || []).map((text) => el("p.training-warning", { text })),
    notes.length ? el("ul.training-notes", {}, notes.map((note) => el(`li${String(note).startsWith("fit:") ? ".fit" : ""}`, { text: note }))) : null,
    (plan.install || []).length ? el("pre.training-install", { text: plan.install.join("\n") }) : null,
    loggingNote(data?.logging),
  ]);
}

// ---------------------------------------------------------------------------------------------- the runs

function progressText(run) {
  const parts = [];
  if (run.step !== undefined && run.step !== null) parts.push(t("step {step}", { step: run.total_steps ? `${run.step}/${run.total_steps}` : run.step }));
  if (typeof run.loss === "number") parts.push(t("loss {loss}", { loss: run.loss.toPrecision(4) }));
  if (run.tokens_per_s) parts.push(`${Math.round(run.tokens_per_s)} tok/s`);
  const eta = duration(run.eta_s);
  if (eta && ACTIVE.includes(run.status)) parts.push(t("ETA {time}", { time: eta }));
  if (typeof run.energy_wh === "number") parts.push(`${run.energy_wh.toFixed(1)} Wh`);
  return parts.join(" · ");
}

/**
 * @param {any[]} runs
 * @param {{stop: (h: string) => void, resume: (h: string) => void, details: (h: string) => void,
 *          useConfig: (h: string) => void, logs: (h: string) => void, charts: (h: string, active: boolean) => void,
 *          exportRun: (run: any) => void, gate?: (run: any) => void}} act
 * @param {any} [gates] GET /api/training/gates: {gates: {handle: summary}, job}
 */
export function runRows(runs, act, gates = null) {
  if (!runs.length) return [el("p.training-empty", { text: t("No fine-tuning run yet") })];
  return runs.map((run) => {
    const active = ACTIVE.includes(run.status);
    const checkpoints = (run.checkpoints || []).length;
    const gated = (!run.kind || run.kind === "lora") && run.status === "finished" && Boolean(act.gate);
    const job = gates?.job?.run === run.handle ? gates.job : null;
    return el(`div.training-run.status-${run.status}`, {}, [
      el("div.training-run-head", {}, [el("span.training-run-name", { text: run.handle }),
        run.kind && run.kind !== "lora" ? el("span.training-run-kind", { text: t(KIND_LABELS[run.kind] || run.kind) }) : null,
        el("span.training-run-status", { text: t(run.status) }),
        gated ? gateBadge(gates?.gates?.[run.handle], job) : null]),
      el("div.training-run-progress", { text: progressText(run) }),
      run.reason ? el("div.training-run-reason", { text: run.reason }) : null,
      el("div.training-run-meta", { text: checkpoints
        ? t("{count} checkpoints, last {name}", { count: checkpoints, name: run.latest_checkpoint || "?" }) : t("No checkpoint yet") }),
      el("div.training-run-actions", {}, [
        active && !run.stop_requested ? el("button.button.small", { type: "button", text: t("Stop"), title: t("A checkpoint first, then the GPU is freed"), onclick: () => act.stop(run.handle) }) : null,
        run.stop_requested && active ? el("span.training-run-note", { text: t("Stop asked: at the next step") }) : null,
        run.resumable ? el("button.button.small", { type: "button", text: t("Resume"), onclick: () => act.resume(run.handle) }) : null,
        el("button.button.small", { type: "button", text: t("Details"), onclick: () => act.details(run.handle) }),
        el("button.button.small", { type: "button", text: t("Charts"), title: t("Loss, speed and GPU, live"), onclick: () => act.charts(run.handle, active) }),
        el("button.button.small", { type: "button", text: t("Use its configuration"), onclick: () => act.useConfig(run.handle) }),
        el("button.button.small", { type: "button", text: t("Open logs"), onclick: () => act.logs(run.handle) }),
        gated ? el("button.button.small.gate-open", { type: "button", text: t("Evaluation gate"),
          onclick: () => act.gate?.(run),
          title: t("Base vs tuned on held-out prompts, judged pairwise, plus a benchmark") }) : null,
        run.status === "finished" || (!active && checkpoints) ? el("button.button.small", { type: "button", text: t("Export"), onclick: () => act.exportRun(run) }) : null,
      ]),
    ]);
  });
}

/** @param {any[]} queue @param {(id: string) => void} remove */
export function queueRows(queue, remove) {
  return queue.map((entry) => el(`div.training-queued.state-${entry.state}`, {}, [
    el("span.training-run-name", { text: entry.name || String(entry.base_model || "").split("/").pop() || entry.id }),
    el("span.training-run-status", { text: t(entry.state) }),
    entry.reason ? el("span.training-run-reason", { text: entry.reason }) : null,
    el("button.button.small", { type: "button", text: t("Remove from the queue"), onclick: () => remove(entry.id) }),
  ]));
}

/** The status of one run in a dialog (finetune_read status, with its result files). */
export function openDetails(data) {
  const { body } = openDialog(/** @type {any} */ ({ title: data.handle || t("Details"), wide: true }));
  body.append(el("div.training-facts", {}, [
    fact(t("Status"), t(data.status || "")), fact(t("Progress"), data.progress),
    fact(t("VRAM"), data.memory_mb ? [mb(data.memory_mb.peak_vram), mb(data.memory_mb.estimated)].filter(Boolean).join(" / ") : null),
    fact(t("Checkpoints"), (data.checkpoints || []).join(", ")),
  ]), el("ul.training-notes", {}, (data.results || []).map((link) => el("li", { text: `${link.name || link.kind}: ${String(link.uri || "").replace(/^file:\/\//, "")}` }))));
}
