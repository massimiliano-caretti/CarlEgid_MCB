// @ts-check
/**
 * PC-5.2: the Devices section of the Training page (training_form.js): where a run trains, chosen at a glance.
 *
 *   This GPU                    one process, the run as always (the default; nothing is sent, the plan of before)
 *   All GPUs on this computer   one process per GPU: DDP (each GPU a whole copy, the batch split) or FSDP (the
 *                               weights sharded); offered from two GPUs
 *   Several computers           one node per computer (mlresearch.training_machines), the first starts the run;
 *                               the others run the command the plan shows
 *
 * What this computer has comes with GET /api/training/catalog "devices" (engine/llm/training/devices.py: nvidia-smi,
 * never torch). A choice that cannot run stays visible, dimmed, with the reason in plain words: what is missing and
 * where to add it. Only a choice that differs from the default is sent (devices, strategy), so a run left alone is
 * the run of before.
 */

import { mark, t } from "../i18n/index.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const MODES = {
  this_gpu: { icon: "▣", label: mark("This GPU"), help: mark("One process on one GPU: the run as always.") },
  all_gpus: { icon: "▣▣", label: mark("All GPUs on this computer"),
    help: mark("One process per GPU, the work shared between them.") },
  machines: { icon: "⇄", label: mark("Several computers"),
    help: mark("One node per computer, joined over your network.") },
};
const REASONS = {
  no_gpu: mark("No NVIDIA GPU found here: the plan decides (another GPU or the processor)."),
  one_gpu: mark("Only one GPU on this computer: this needs two or more."),
  no_machines: mark(
    "List the computers first: mlresearch.training_machines in config/settings.local.yaml (address and port of each)."),
  one_machine: mark("Only one computer listed: add the others to mlresearch.training_machines."),
  this_machine_unknown: mark("Set this computer's position in mlresearch.training_this_machine."),
  machine_refused: mark("A computer entry was refused: {problems}"),
};
const STRATEGIES = {
  ddp: [mark("DDP"), mark("Each GPU holds the whole model; the batch is split. The usual choice.")],
  fsdp: [mark("FSDP"),
    mark("The weights are sharded over the GPUs: for a model too big for one. LoRA on a 16-bit base.")],
};

/** The GPUs found, as one line: "1 GPU · RTX 4060 · 8 GB". @param {any} found */
function hardwareLine(found) {
  const gpus = found.gpus || [];
  if (!gpus.length) {
    return el("p.training-devices-found.none", { text: t("No GPU found by nvidia-smi on this computer") });
  }
  const size = (/** @type {any} */ gpu) => (gpu.total_mb ? `${Math.round(gpu.total_mb / 1024)} GB` : "");
  const names = gpus.map((gpu) => [gpu.name, size(gpu)].filter(Boolean).join(" · "));
  const count = el("span.training-devices-count", { text: t("GPUs found: {count}", { count: gpus.length }) });
  return el("p.training-devices-found", {}, [count,
    ...names.map((name) => el("span.training-devices-chip", { text: name }))]);
}

/**
 * The section. found: the catalog's "devices" ({} with an older engine: only This GPU). onChange: the plan shown is
 * then out of date.
 * @param {any} found @param {() => void} onChange
 */
export function devicesSection(found = {}, onChange = () => {}) {
  const modes = new Map((found.modes || [{ id: "this_gpu", available: true }]).map((mode) => [mode.id, mode]));
  const fallback = modes.get(found.default)?.available ? found.default : "this_gpu";
  const settingStrategy = found.strategy === "fsdp" ? "fsdp" : "ddp";            // auto = DDP
  let chosen = fallback;
  let strategy = settingStrategy;

  const cards = Object.entries(MODES).map(([id, words]) => {
    const mode = modes.get(id) || { id, available: false, reason: id === "this_gpu" ? "" : "one_gpu" };
    const problems = (found.problems || []).join("; ");
    const reason = mode.reason ? t(REASONS[mode.reason] || mode.reason, { problems }) : "";
    const input = el("input.training-device-radio", { type: "radio", name: "training-devices", value: id,
      disabled: !mode.available, "aria-describedby": `training-device-${id}-help` });
    const card = el(`label.training-device-card${mode.available ? "" : ".unavailable"}`, { "data-mode": id,
      title: mode.available ? "" : reason }, [
      input,
      el("span.training-device-icon", { text: words.icon, "aria-hidden": "true" }),
      el("span.training-device-text", {}, [
        el("span.training-device-label", {}, [t(words.label),
          id === fallback ? el("span.training-device-badge", { text: t("Default") }) : null]),
        el(`span.training-device-help#training-device-${id}-help`,
          { text: mode.available ? t(words.help) : reason })]),
    ]);
    input.addEventListener("change", () => { chosen = id; render(); onChange(); });
    return { id, card, input };
  });

  const strategyInputs = Object.entries(STRATEGIES).map(([id, [label, help]]) => {
    const input = el("input", { type: "radio", name: "training-strategy", value: id });
    input.addEventListener("change", () => { strategy = id; onChange(); });
    return { id, input, line: el("label.training-strategy", {}, [input, el("span", {}, [
      el("strong", { text: t(label) }), " ", el("span.training-field-hint", { text: t(help) })])]) };
  });
  const share = t("How the GPUs share the work");
  const strategyBox = el("div.training-device-detail", { role: "radiogroup", "aria-label": share }, [
    el("span.training-field-label", { text: share }), ...strategyInputs.map((item) => item.line)]);

  const machineRows = (found.machines || []).map((machine) => el("li.training-machine", {}, [
    el("span.training-machine-address", { text: `${machine.address}:${machine.port}` }),
    machine.main ? el("span.training-device-badge", { text: t("Starts the run") }) : null,
    machine.this ? el("span.training-device-badge.here", { text: t("This computer") }) : null]));
  const machinesBox = el("div.training-device-detail", {}, [
    el("ul.training-machines", {}, machineRows),
    el("p.training-field-hint", { text: t(
      "Start the run on the first computer; each other computer then runs the command the plan shows, with its own copy of the model and the data.") }),
    el("p.training-field-hint.training-devices-tested", { text: t(
      "Tested here only with processes on one computer's processor: the first run on real GPUs or computers is still to come.") })]);
  const planned = el("div.training-device-planned", { hidden: true, "aria-live": "polite" });

  const render = () => {
    for (const { id, card, input } of cards) {
      input.checked = id === chosen;
      card.classList[id === chosen ? "add" : "remove"]("selected");
    }
    for (const { id, input } of strategyInputs) input.checked = id === strategy;
    strategyBox.hidden = chosen !== "all_gpus";
    machinesBox.hidden = chosen !== "machines";
    planned.hidden = true;
  };
  render();

  const element = el("div.training-devices", {}, [hardwareLine(found),
    el("div.training-device-cards", { role: "radiogroup", "aria-label": t("Devices") }, cards.map((item) => item.card)),
    strategyBox, machinesBox, planned]);

  return {
    element,
    /** Only what differs from the default ({}: the run of before). */
    values() {
      const args = {};
      if (chosen !== fallback) args.devices = chosen;
      if (chosen === "all_gpus" && (strategy !== settingStrategy || chosen !== fallback)) {
        args.devices = chosen;
        args.strategy = strategy;
      }
      return args;
    },
    /** @param {any} args a saved configuration's (absent: the default) */
    fill(args = {}) {
      chosen = modes.get(args.devices)?.available ? args.devices : fallback;
      strategy = args.strategy === "fsdp" || args.strategy === "ddp" ? args.strategy : settingStrategy;
      render();
    },
    /** After "Check the plan": the layout planned, and the command for the other computers. @param {any} result */
    showPlan(result) {
      const plan = result?.plan || {};
      const world = Number(plan.world_size || 1);
      const layout = plan.distributed || {};
      if (world < 2 && !result?.join) { planned.hidden = true; return; }
      const kind = layout.strategy === "fsdp" ? t("FSDP") : t("DDP");
      const here = layout.nproc_per_node || 1;
      const summary = Number(layout.nodes || 1) > 1
        ? t("Planned: {world} processes on {nodes} computers ({kind}), {here} here",
          { world, nodes: layout.nodes, kind, here })
        : t("Planned: {world} processes on this computer ({kind})", { world, kind });
      const lines = [el("p.training-device-summary", { text: summary })];
      if (result.join) {
        const command = String(result.join);
        lines.push(el("span.training-field-label", { text: t("On each other computer") }),
          el("div.training-device-command", {}, [el("code", { text: command }),
            el("button.button.small", { type: "button", text: t("Copy"), onclick: async () => {
              await copyToClipboard(command);
              showToast(t("Copied"));
            } })]));
      }
      planned.replaceChildren(...lines);
      planned.hidden = false;
    },
  };
}
