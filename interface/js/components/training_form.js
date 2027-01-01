// @ts-check
/**
 * The form of the Training page (training_page.js): the Model, Dataset and Parameters sections and the YAML
 * configuration. An empty field is the plan's own choice (shown as its placeholder): only what the owner sets is sent,
 * so a run without changes is the plan of before.
 *
 *   Model       a local Hugging Face folder: picked from the ones found on this computer, or any folder typed in
 *   Dataset     a folder with train.jsonl (and validation.jsonl), with its rows
 *   Parameters  run name, rank, epochs, max_seq, seed, the training logs (UNS-10, training_logs.js) and every
 *               hyperparameter of GET /api/training/catalog "fields"
 *   YAML        load a file, load a saved configuration, save under a name (replacing one only after a confirmation),
 *               download
 *   Type        UNS-28 (training_kinds.js): LoRA (the default: the form of before), an embedding model or a voice;
 *               a kind offers its own models and datasets and shows only the fields it uses
 *   Devices     PC-5.2 (training_devices.js): this GPU, every GPU of this computer (DDP / FSDP) or several computers;
 *               a LoRA (or vision) run only, sent only when it differs from the default
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { trainingApi } from "./training_api.js";
import { devicesSection } from "./training_devices.js";
import { choices, kindSection, labels, uses } from "./training_kinds.js";
import { LOG_FIELD } from "./training_logs.js";

const RUN_FIELDS = [
  { name: "name", kind: "text", label: mark("Run name"), placeholder: "lora_<model>" },
  { name: "rank", kind: "integer", label: mark("LoRA rank") },
  { name: "epochs", kind: "integer", label: mark("Epochs") },
  { name: "max_seq", kind: "integer", label: mark("Maximum tokens per example"), hint: mark("0 = chosen by the plan") },
  { name: "seed", kind: "integer", label: mark("Seed") },
  LOG_FIELD,
];
// The page's own words for the engine's fields (hyperparams.py FIELDS): [label, what the plan does without it]
const HYPER = {
  learning_rate: [mark("Peak learning rate"), "2e-4"],
  lora_alpha: [mark("LoRA alpha (scaling = alpha / rank)"), mark("2 x rank")],
  lora_dropout: [mark("Dropout on the LoRA input"), "0.05"],
  target_modules: [mark("Modules that get an adapter"), "all-linear"],
  use_dora: [mark("DoRA (more memory, slower steps)"), mark("off")],
  use_rslora: [mark("Rank-stabilised LoRA"), mark("off")],
  loftq: [mark("LoftQ initialisation (QLoRA only)"), mark("off")],
  quantization: [mark("Quantised base (QLoRA): 4-bit NF4 / FP4 or 8-bit"), mark("16-bit if it fits, else NF4 + double quantisation"),
    { nf4_dq: mark("NF4 + double quantisation (4-bit)"), nf4: mark("NF4 (4-bit)"),
      fp4_dq: mark("FP4 + double quantisation (4-bit)"), fp4: mark("FP4 (4-bit)"), int8: mark("8-bit (int8)") }],
  compute_dtype: [mark("Compute precision (no FP8 training: it needs FP8 tensor cores, compute capability 8.9 or later)"),
    mark("bf16 if the GPU has it, else fp16")],
  lora_init: [mark("Adapter initialisation from the base weights"), mark("peft's own (B = 0)"),
    { pissa: mark("PiSSA: top singular vectors (16-bit base only)"), olora: mark("OLoRA: QR factors (quantised base too)") }],
  lr_scheduler: [mark("Learning-rate schedule"), "cosine"],
  optimizer: [mark("Optimizer"), mark("the plan's")],
  warmup_ratio: [mark("Warm-up share of the steps"), "0.05"],
  gradient_accumulation: [mark("Gradient accumulation"), mark("16 examples per step")],
  weight_decay: [mark("Weight decay"), "0"],
  max_grad_norm: [mark("Gradient clipping (0 = none)"), "1.0"],
  layers: [mark("Only these layers (e.g. 20-27)"), mark("every layer")],
  objective: [mark("Objective: SFT, DPO / ORPO (pairs), KTO (good / bad), CPT (raw text), GRPO (checks)"), "sft"],
  dpo_beta: [mark("DPO / KTO beta"), "0.1"],
  full_finetune: [mark("Full fine-tuning: every weight, no adapter"), mark("off (LoRA)")],
};

const SPREAD_KINDS = ["lora", "vision"];             // PC-5.2: the kinds a run over several devices applies to

/** A labelled control in the form's grid. */
function row(label, control, hint = "") {
  return el("label.training-field", {}, [el("span.training-field-label", { text: label }), control,
    hint ? el("span.training-field-hint", { text: hint }) : null]);
}

/** The control of one field: number box, on / off / plan's choice, a choice, module names. */
function control(field) {
  if (field.kind === "boolean") {
    return el("select.training-input", { name: field.name }, [el("option", { value: "", text: t("Plan's choice") }),
      el("option", { value: "true", text: t("On") }), el("option", { value: "false", text: t("Off") })]);
  }
  if (field.kind === "choice") {
    return el("select.training-input", { name: field.name }, [el("option", { value: "", text: t(field.empty || "Plan's choice") }),
      ...(field.choices || []).map((choice) => el("option", { value: choice, text: field.labels?.[choice] ? t(field.labels[choice]) : choice }))]);
  }
  const numeric = field.kind === "number" || field.kind === "integer";
  return el("input.training-input", { name: field.name, type: numeric ? "number" : "text",
    step: field.kind === "integer" ? "1" : "any", min: field.min, max: field.max, spellcheck: false,
    placeholder: field.kind === "modules" ? "q_proj, v_proj | all-linear" : field.kind === "layers" ? "20-27"
      : t(String(field.placeholder ?? "")) });
}

/** The value of a control as an argument (undefined = absent: the plan's own choice). */
function valueOf(input, kind) {
  const text = String(input.value || "").trim();
  if (!text) return undefined;
  if (kind === "boolean") return text === "true";
  if (kind === "integer" || kind === "number") return Number(text);
  if (kind === "modules") return text.split(",").map((name) => name.trim()).filter(Boolean);
  if (kind === "layers") return text.trim();
  return text;
}

function setValue(input, kind, value) {
  if (value === undefined || value === null) { input.value = ""; return; }
  input.value = (kind === "modules" || kind === "layers") && Array.isArray(value) ? value.join(", ") : String(value);
}

/** A <datalist> of the folders found, the input free for any other folder. */
function folderInput(name, id, items, describe) {
  const list = el(`datalist#${id}`, {}, items.map((item) => el("option", { value: item.path, label: describe(item) })));
  const input = el("input.training-input.training-path", { name, list: id, spellcheck: false, autocomplete: "off",
    placeholder: t("Folder path") });
  const offer = (rows) => list.replaceChildren(...rows.map((item) => el("option", { value: item.path, label: describe(item) })));
  return { input, list, offer };
}

/**
 * Where a model on this computer comes from when another app keeps it (hf_cache.py, app_caches.py); "" otherwise.
 * @param {string | undefined} origin
 */
function cacheLabel(origin) {
  if (origin === "hf_cache") return t("Hugging Face cache");
  if (origin === "modelscope_cache") return t("ModelScope cache");
  return origin === "lmstudio" ? "LM Studio" : "";
}

/**
 * The form. catalog: GET /api/training/catalog. onChange: any field changed (the plan shown is then out of date).
 * @param {any} client @param {any} catalog @param {() => void} onChange
 */
export function trainingForm(client, catalog, onChange) {
  const fields = [
    ...RUN_FIELDS.map((field) => ({ ...field, run: true, placeholder: field.placeholder ?? catalog.defaults?.[field.name] ?? "",
      hint: field.hint ? t(field.hint) : "" })),
    ...(catalog.fields || []).map((field) => {
      const [label, plan, choiceLabels] = HYPER[field.name] || [field.summary, field.default];
      return { ...field, label, labels: choiceLabels || field.labels,
        placeholder: field.kind === "modules" || field.kind === "layers" ? undefined : plan,
        hint: t("Plan: {value}", { value: t(plan) }) };
    })];
  const inputs = new Map();
  const model = folderInput("base_model", "training-models", catalog.models || [],
    (item) => [item.name, item.model_type || (item.size_mb ? `${item.size_mb} MB` : "?"), item.size_gb !== undefined ? `${item.size_gb} GB` : "",
      cacheLabel(item.origin)].filter(Boolean).join(" · "));
  const dataset = folderInput("data", "training-datasets", catalog.datasets || [], (item) => `${item.name} · ${item.clips !== undefined
    ? t("{count} clips", { count: item.clips }) : t("{train} train / {validation} validation rows", { train: item.train, validation: item.validation })}`);
  const rows = el("span.training-field-hint");
  const showRows = () => {
    const found = (catalog.datasets || []).find((item) => item.path === dataset.input.value.trim());
    rows.textContent = found ? t("{train} train / {validation} validation rows", { train: found.train, validation: found.validation })
      : t("Rows are counted by the plan");
  };
  dataset.input.addEventListener("input", showRows);
  showRows();
  const modelNote = el("span.training-field-hint", { text: catalog.models?.length
    ? t("{count} local model folders found", { count: catalog.models.length }) : t("No local model folder found: type its path") });

  const grid = el("div.training-grid");
  const advanced = el("div.training-grid");
  for (const field of fields) {
    const input = control(field);
    const line = row(t(field.label), input, field.hint);
    inputs.set(field.name, { input, field, line });
    (field.run ? grid : advanced).append(line);
  }
  const modelRow = row(t("Base model folder"), model.input, "");
  const dataRow = row(t("Data folder (train.jsonl, validation.jsonl)"), dataset.input, "");
  const onKind = (kind) => {                              // UNS-28: the kind's models, datasets and fields
    const offered = choices(catalog, kind);
    model.offer(offered.models);
    dataset.offer(offered.datasets);
    const [modelLabel, dataLabel] = labels(kind);
    modelRow.querySelector(".training-field-label").textContent = modelLabel;
    dataRow.querySelector(".training-field-label").textContent = dataLabel;
    for (const [name, { line }] of inputs) line.hidden = !uses(kind, name);
    if (devicesBox) devicesBox.hidden = !SPREAD_KINDS.includes(kind);             // PC-5.2: LoRA runs only
    onChange();
  };
  const devices = devicesSection(catalog.devices || {}, onChange);
  let devicesBox = null;
  const kinds = kindSection(catalog, onKind);
  const section = (title, ...children) => el("section.training-section", {}, [el("h2.training-section-title", { text: title }), ...children]);
  devicesBox = section(t("Devices"), devices.element);

  // ---------------------------------------------------------------- values
  const values = () => {
    const args = {};
    const base = model.input.value.trim();
    const data = dataset.input.value.trim();
    if (base) args.base_model = base;
    if (data) args.data = data;
    for (const [name, { input, field, line }] of inputs) {
      const value = line.hidden ? undefined : valueOf(input, field.kind);        // a field the kind does not use
      if (value !== undefined) args[name] = value;
    }
    return { ...args, ...kinds.values(), ...(devicesBox.hidden ? {} : devices.values()) };
  };
  const fill = (args = {}) => {
    model.input.value = args.base_model || model.input.value;
    dataset.input.value = args.data || dataset.input.value;
    for (const [name, { input, field }] of inputs) setValue(input, field.kind, args[name]);
    devices.fill(args);
    kinds.fill(args);
    showRows();
    onChange();
  };

  // ---------------------------------------------------------------- YAML
  const fileInput = el("input", { type: "file", accept: ".yaml,.yml,text/yaml", hidden: true, onchange: async () => {
    const file = fileInput.files?.[0];
    fileInput.value = "";
    if (!file) return;
    try { fill((await trainingApi.parseConfig(client, await file.text())).args); showToast(t("Configuration loaded")); }
    catch (error) { showToast(error.message, { error: true }); }
  } });
  const saved = el("select.training-input", { "aria-label": t("Saved configurations") }, [el("option", { value: "", text: t("Saved configurations") }),
    ...(catalog.configs || []).map((item) => el("option", { value: item.name, text: item.name }))]);
  saved.addEventListener("change", async () => {
    if (!saved.value) return;
    try { fill((await trainingApi.loadConfig(client, saved.value)).args); } catch (error) { showToast(error.message, { error: true }); }
  });
  const name = el("input.training-input", { placeholder: t("Name"), "aria-label": t("Name of the configuration"), spellcheck: false, maxlength: 64 });
  const save = async () => {
    const wanted = name.value.trim();
    if (!wanted) { name.focus(); return; }
    try {
      await trainingApi.saveConfig(client, wanted, values());
    } catch (error) {
      if (error.status !== 409) { showToast(error.message, { error: true }); return; }
      if (!await confirmDialog(t("Replace the configuration?"), t("{name} exists. Replace it with these values?", { name: wanted }),
        t("Replace"), true)) return;
      try { await trainingApi.saveConfig(client, wanted, values(), true); } catch (again) { showToast(again.message, { error: true }); return; }
    }
    showToast(t("Configuration saved"));
    if (![...saved.options].some((option) => option.value === wanted)) saved.append(el("option", { value: wanted, text: wanted }));
  };
  const download = async () => {
    try {
      const { text } = await trainingApi.dumpConfig(client, values());
      const link = el("a", { href: URL.createObjectURL(new Blob([text], { type: "text/yaml" })), download: "training.yaml" });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (error) { showToast(error.message, { error: true }); }
  };
  const yaml = el("div.training-yaml", {}, [
    el("button.button.small", { type: "button", text: t("Load YAML file"), onclick: () => fileInput.click() }), fileInput, saved,
    name, el("button.button.small", { type: "button", text: t("Save"), onclick: save }),
    el("button.button.small", { type: "button", text: t("Download YAML"), onclick: download }),
  ]);

  const element = el("div.training-form", { oninput: onChange, onchange: onChange }, [
    section(t("Type"), kinds.element),
    section(t("Model"), modelRow, model.list, modelNote),
    section(t("Dataset"), dataRow, dataset.list, rows),
    devicesBox,
    section(t("Parameters"), yaml, grid,
      el("details.training-advanced", {}, [el("summary", { text: t("Hyperparameters (empty = the plan's choice)") }), advanced])),
  ]);
  return { element, values, fill, showPlan: devices.showPlan };
}
