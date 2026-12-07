/**
 * Settings > Steering (owner only): optional directional steering of Hugging Face models
 * (engine/llm/activation_steering). The owner registers a model folder (safetensors), picks a direction file
 * (.f32 ds4-compatible, .npy or .safetensors), its scales (with an optional linear ramp), the layers,
 * the quantization and the device. Steered models then appear in the model selector with a "steered"
 * badge; Ollama models are not affected. The research lab builds a direction from prompts and
 * compares scales side by side (streamed; Stop closes the stream, which stops the worker).
 * Meant for style and behaviour (verbosity, tone, formality); refusal ablation is not a supported use.
 * Nothing is installed or downloaded from here.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/steering";
const QUANTIZATIONS = [
  { value: "none", label: mark("none (bf16/fp16)") },
  { value: "8bit", label: mark("8-bit (bitsandbytes)") },
  { value: "4bit", label: mark("4-bit (bitsandbytes)") },
];
const COMPONENTS = [
  { value: "ffn", label: mark("MLP (ffn)") },
  { value: "attn", label: mark("Attention") },
];
const DEVICES = [
  { value: "auto", label: mark("auto (GPU if it fits)") },
  { value: "cuda", label: mark("GPU") },
  { value: "cpu", label: mark("CPU") },
];

function field(label, input, hint) {
  return el("label.form-row", { style: "display:flex;flex-direction:column;gap:4px;margin-bottom:8px" }, [
    el("span", { text: label }), input, hint ? el("span.muted", { text: hint, style: "font-size:12px" }) : null,
  ]);
}

function checkbox(label, checked) {
  const input = el("input", { type: "checkbox", checked });
  return { input, row: el("label", { style: "display:flex;align-items:center;gap:6px;margin-bottom:8px" }, [input, el("span", { text: label })]) };
}

/** One prompt per line; empty lines and lines starting with # are left out (like the CLI prompt files). */
function lines(textarea) {
  return textarea.value.split("\n").map((line) => line.trim()).filter((line) => line && !line.startsWith("#"));
}

function select(options, value) {
  return el("select", {}, options.map((o) => el("option", { value: o.value, text: t(o.label), selected: o.value === value })));
}

async function reloadModels(client) {
  try { appState.set({ models: await client.models() }); } catch (_) { /* the selector keeps its list */ }
}

function modelForm(client, status, model, onSaved) {
  const form = el("div.memory-item");
  const name = el("input", { type: "text", value: model ? model.name.replace(/:steered$/, "") : "", placeholder: "qwen3-4b" });
  const path = el("input", { type: "text", value: model?.path || "", placeholder: "~/models/Qwen3-4B" });
  const direction = el("input", { type: "text", value: model?.direction || "", list: "steering-directions",
    placeholder: `${status.directions_dir}/verbosity.f32` });
  const datalist = el("datalist#steering-directions", {}, status.directions.map((d) => el("option", { value: d.path, text: d.name })));
  const ffn = el("input", { type: "number", step: "0.05", value: model?.ffn_scale ?? 1 });
  const attn = el("input", { type: "number", step: "0.05", value: model?.attn_scale ?? 0 });
  const quantization = select(QUANTIZATIONS, model?.quantization || "none");
  const device = select(DEVICES, model?.device || "auto");
  const context = el("input", { type: "number", step: "1024", min: "512", value: model?.max_context ?? 8192 });
  const layers = el("input", { type: "text", value: model?.layers || "", placeholder: t("all") });
  // Linear ramp (schedule {"type": "linear"}): from the starting scale to the component's scale over N tokens
  const linear = model?.schedule && !Array.isArray(model.schedule) && model.schedule.type === "linear" ? model.schedule : null;
  const rampStart = el("input", { type: "number", step: "0.05", value: linear ? linear.start : 0 });
  const rampTokens = el("input", { type: "number", step: "1", min: "0", value: linear ? linear.tokens : "", placeholder: "0" });
  const rampTarget = select(COMPONENTS, linear?.target || "ffn");
  const save = el("button.button", { text: model ? t("Save") : t("Add steered model") });
  save.addEventListener("click", async () => {
    save.disabled = true;
    const tokens = Math.max(0, Math.round(Number(rampTokens.value) || 0));
    const end = rampTarget.value === "attn" ? Number(attn.value) : Number(ffn.value);
    // 0 / empty = constant scale; a non-linear schedule set in settings.yaml is kept as it is
    const schedule = tokens > 0
      ? { type: "linear", start: Number(rampStart.value) || 0, end, tokens, target: rampTarget.value }
      : (linear ? null : model?.schedule ?? null);
    try {
      await client.request(`${BASE}/models`, { method: "PUT", body: {
        name: name.value.trim(), path: path.value.trim(), direction: direction.value.trim(),
        ffn_scale: Number(ffn.value), attn_scale: Number(attn.value), quantization: quantization.value,
        device: device.value, max_context: Number(context.value) || 8192, schedule, layers: layers.value.trim(),
        previous_name: model?.name || null,
      } });
      showToast(t("Steered model saved"));
      await reloadModels(client);
      onSaved();
    } catch (error) {
      showToast(error.message, { error: true });
    } finally {
      save.disabled = false;
    }
  });
  form.append(
    field(t("Name (shown as name:steered)"), name),
    field(t("Hugging Face model folder (safetensors)"), path, t("A local folder with config.json, the tokenizer and *.safetensors. Nothing is downloaded.")),
    field(t("Direction file (.f32, .npy or .safetensors; one vector per layer)"), direction, t("Empty = the plain model without steering. The file must have one row per layer of the hidden size: flat float32 .f32 (ds4-compatible), a 2-D .npy array, or a .safetensors tensor named \"directions\".")),
    datalist,
    el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, [
      field(t("MLP (ffn) scale"), ffn), field(t("Attention scale"), attn), field(t("Max context"), context),
    ]),
    field(t("Layers"), layers, t("Decoder layers to steer, 0-based: empty or \"all\" = every layer, or ranges like 8-20,24. Only these layers get hooks.")),
    el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, [
      field(t("Starting scale"), rampStart), field(t("Over the first N generated tokens"), rampTokens), field(t("Ramp on"), rampTarget),
    ]),
    el("p.muted", { style: "font-size:12px;margin-top:0", text: t("Linear ramp: the scale goes from the starting scale to the scale above over the first N tokens of every answer. 0 or empty = constant scale.") }),
    el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, [field(t("Quantization"), quantization), field(t("Device"), device)]),
    save,
  );
  return form;
}

/**
 * Streams a lab job (Server-Sent Events) into onEvent; returns a stop function. Stop aborts the request:
 * the engine closes the worker stream and the worker stops at its next line.
 */
function streamLab(client, path, body, onEvent, onEnd) {
  const controller = new AbortController();
  (async () => {
    try {
      const response = await fetch(client.url(path), {
        method: "POST", headers: { "Content-Type": "application/json", ...client.authHeaders() },
        body: JSON.stringify(body), signal: controller.signal,
      });
      await client.readEventStream(response, onEvent);
      onEnd(null);
    } catch (error) {
      onEnd(error.name === "AbortError" ? null : error);
    }
  })();
  return () => controller.abort();
}

function errorText(event) {
  return tEngine(String(event.text || event.error || ""), event.key, event.params);
}

function refreshDirectionList(client) {
  client.request(BASE).then((status) => {
    document.querySelectorAll("datalist#steering-directions").forEach((list) => {
      clear(list).append(...status.directions.map((d) => el("option", { value: d.path, text: d.name })));
    });
  }).catch(() => { /* the list is refreshed at the next visit */ });
}

function buildPanel(client, status, modelSelect) {
  const targets = el("textarea", { rows: 5, placeholder: t("Answer in one short sentence.") });
  const contrasts = el("textarea", { rows: 5, placeholder: t("Explain in detail, with examples and several paragraphs.") });
  const component = select(COMPONENTS, "ffn");
  const name = el("input", { type: "text", placeholder: "verbosity" });
  const pairNormalize = checkbox(t("Average the normalized differences of each pair"), false);
  const orthogonalize = checkbox(t("Remove the component along the contrast mean (recommended)"), true);
  const overwrite = checkbox(t("Overwrite a file with the same name"), false);
  const progress = el("p.muted", { text: "" });
  const run = el("button.button", { text: t("Build the direction") });
  const stop = el("button.button", { text: t("Stop"), hidden: true });
  let cancel = null;
  const finish = () => { run.disabled = false; stop.hidden = true; cancel = null; };
  stop.addEventListener("click", () => { if (cancel) cancel(); progress.textContent = t("Stopped"); });
  run.addEventListener("click", () => {
    run.disabled = true;
    stop.hidden = false;
    progress.textContent = t("Starting the steered model...");
    let failed = false;
    cancel = streamLab(client, `${BASE}/build`, {
      model: modelSelect.value, name: name.value.trim(), targets: lines(targets), contrasts: lines(contrasts),
      component: component.value, pair_normalize: pairNormalize.input.checked,
      orthogonalize: orthogonalize.input.checked, overwrite: overwrite.input.checked,
    }, (event) => {
      if (event.type === "progress") progress.textContent = t("Pair {done} of {total}", { done: event.done, total: event.total });
      else if (event.type === "complete") {
        progress.textContent = t("Saved {path} ({rows} x {hidden})", { path: event.path, rows: event.shape[0], hidden: event.shape[1] });
        showToast(t("Direction saved"));
        refreshDirectionList(client);
      } else if (event.type === "error") { failed = true; progress.textContent = errorText(event); }
    }, (error) => {
      if (error) { progress.textContent = error.message; showToast(error.message, { error: true }); }
      else if (failed) showToast(progress.textContent, { error: true });
      finish();
    });
  });
  return el("div.memory-item", {}, [
    el("strong", { text: t("Build a direction") }),
    el("p.muted", { style: "font-size:12px", text: t("One prompt per line; target and contrast prompts are paired in order. The direction of every layer is the normalized difference of the mean MLP or attention outputs at the last prompt token. Saved as .f32 (+ .json with the details) in {dir}.", { dir: status.directions_dir }) }),
    field(t("Target prompts (the behaviour the direction points to)"), targets),
    field(t("Contrast prompts"), contrasts),
    el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, [field(t("Component"), component), field(t("File name"), name)]),
    pairNormalize.row, orthogonalize.row, overwrite.row,
    el("div", { style: "display:flex;gap:8px" }, [run, stop]), progress,
  ]);
}

function sweepPanel(client, modelSelect) {
  const prompts = el("textarea", { rows: 4, placeholder: t("Explain how a refrigerator works.") });
  const scales = el("input", { type: "text", value: "-1,0,0.5,1,2" });
  const tokens = el("input", { type: "number", min: "1", max: "4096", step: "1", value: 160 });
  const layers = el("input", { type: "text", placeholder: t("as in the model") });
  const progress = el("p.muted", { text: "" });
  const table = el("div", { style: "overflow-x:auto" });
  const run = el("button.button", { text: t("Compare") });
  const stop = el("button.button", { text: t("Stop"), hidden: true });
  let cancel = null;
  stop.addEventListener("click", () => { if (cancel) cancel(); progress.textContent = t("Stopped"); });
  run.addEventListener("click", () => {
    const promptList = lines(prompts);
    const scaleList = scales.value.split(/[,;\s]+/).filter(Boolean).map(Number);
    if (!promptList.length || !scaleList.length || scaleList.some(Number.isNaN)) {
      showToast(t("Write at least one prompt and one scale"), { error: true });
      return;
    }
    // Table prompt x scale, filled as the results arrive
    const cells = new Map();
    clear(table).append(el("table", { style: "border-collapse:collapse;font-size:13px;width:100%" }, [
      el("thead", {}, el("tr", {}, [el("th", { text: t("Prompt") }), ...scaleList.map((s) => el("th", { text: t("scale {scale}", { scale: s }) }))])),
      el("tbody", {}, promptList.map((prompt, row) => el("tr", {}, [
        el("td", { text: prompt, style: "vertical-align:top;padding:4px;border:1px solid var(--border, #ccc);min-width:140px" }),
        ...scaleList.map((s, column) => {
          const cell = el("td", { style: "vertical-align:top;padding:4px;border:1px solid var(--border, #ccc);min-width:200px" },
            el("span.muted", { text: "…" }));
          cells.set(`${row}:${column}`, cell);
          return cell;
        }),
      ]))),
    ]));
    const done = { count: 0 };
    const total = promptList.length * scaleList.length;
    run.disabled = true;
    stop.hidden = false;
    progress.textContent = t("Starting the steered model...");
    let failed = false;
    cancel = streamLab(client, `${BASE}/sweep`, {
      model: modelSelect.value, prompts: promptList, scales: scaleList, tokens: Number(tokens.value) || 160,
      layers: layers.value.trim() || null,
    }, (event) => {
      if (event.type === "result") {
        // Results come in order: prompt by prompt, every scale (the same prompt text may appear twice)
        const row = Math.floor(done.count / scaleList.length);
        const column = done.count % scaleList.length;
        const cell = cells.get(`${row}:${column}`);
        if (cell) clear(cell).append(
          el("div", { text: event.text, style: "white-space:pre-wrap;max-height:240px;overflow-y:auto" }),
          el("div.muted", { style: "font-size:12px;margin-top:4px", text: t("{count} words", { count: event.words }) }));
        done.count += 1;
        progress.textContent = t("{done} of {total} answers", { done: done.count, total });
      } else if (event.type === "error") { failed = true; progress.textContent = errorText(event); }
    }, (error) => {
      if (error) { progress.textContent = error.message; showToast(error.message, { error: true }); }
      else if (failed) showToast(progress.textContent, { error: true });
      run.disabled = false;
      stop.hidden = true;
      cancel = null;
    });
  });
  return el("div.memory-item", {}, [
    el("strong", { text: t("Compare scales") }),
    el("p.muted", { style: "font-size:12px", text: t("Greedy answers of every prompt at every MLP scale, with the model's direction file, to choose a scale before using it in the chat.") }),
    field(t("Prompts (one per line)"), prompts),
    el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, [
      field(t("Scales"), scales), field(t("Tokens per answer"), tokens), field(t("Layers"), layers),
    ]),
    el("div", { style: "display:flex;gap:8px" }, [run, stop]), progress, table,
  ]);
}

/** Research lab: build a direction and compare scales with a registered steered model (owner only). */
function researchLab(client, status) {
  const modelSelect = el("select", {}, status.models.map((m) => el("option", { value: m.name, text: m.name })));
  return el("div", {}, [
    el("h4", { text: t("Research lab") }),
    el("p.muted", { text: t("Uses the steered model on its device, one job at a time; refused while it is writing a chat answer. Meant for style and behaviour; removing refusals is not a supported use.") }),
    field(t("Steered model"), modelSelect),
    buildPanel(client, status, modelSelect),
    sweepPanel(client, modelSelect),
  ]);
}

export async function renderSteeringSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Steering") }),
    el("p.muted", { text: t("Directional steering edits the activations of a Hugging Face model while it writes: y = y - scale * d * (d · y) on the MLP and/or attention output of every layer. It is meant for style and behaviour (verbosity, tone, formality); removing refusals is not a supported use. Off by default: only the models added here use it, everything else stays on Ollama.") }),
    el("p.muted", { text: t("Positive scale removes the direction, negative amplifies it. Start between -1 and 2: strong values make the model repeat itself.") }),
    section);

  const refresh = async (probe = false) => {
    clear(section);
    section.append(el("p.muted", { text: t("Checking...") }));
    let status;
    try {
      if (probe) await client.request(`${BASE}/probe`, { method: "POST" });
      status = await client.request(BASE);
    } catch (error) { clear(section); section.append(el("p.error-box", { text: error.message })); return; }
    clear(section);
    const env = status.environment || {};
    section.append(env.ok
      ? el("p.muted", { text: t("Worker environment: {python} (torch {torch}, transformers {transformers}{bnb})", {
        python: env.python, torch: env.torch, transformers: env.transformers,
        bnb: env.bitsandbytes ? ", bitsandbytes" : t(", no bitsandbytes: 8/4-bit not available") }) })
      : el("p.error-box", { text: t("Steering is not available: {error}", { error: env.error || t("torch and transformers not found") }) }));
    if (status.worker?.running) {
      const kept = status.worker.kept_bf16 && status.worker.kept_bf16 !== "off" ? ` · ${t("layers kept in bf16: {mode}", { mode: status.worker.kept_bf16 })}` : "";
      section.append(el("p.muted", { text: t("Running: {model} on {device}", { model: status.worker.model, device: status.worker.device }) + kept }));
    }
    status.models.forEach((model) => {
      const details = el("div", { hidden: true });
      const remove = el("button.button.small", { text: t("Remove") });
      remove.addEventListener("click", async () => {
        try {
          await client.request(`${BASE}/models/${encodeURIComponent(model.name)}`, { method: "DELETE" });
          await reloadModels(client);
          refresh();
        } catch (error) { showToast(error.message, { error: true }); }
      });
      const edit = el("button.button.small", { text: t("Edit"), onclick: () => { details.hidden = !details.hidden; } });
      const folder = model.folder ? t("{layers} layers x {hidden}, {type}", { layers: model.folder.n_layers, hidden: model.folder.hidden, type: model.folder.model_type }) : "";
      const vram = !model.vram ? "" : model.vram.kept_bf16_extra_mb   // INF-9: the layers kept in bf16 cost more VRAM
        ? t("about {mb} MB of VRAM, {total} MB with layers kept in bf16 (only when free)", { mb: model.vram.mb, total: model.vram.with_kept_mb })
        : t("about {mb} MB of VRAM", { mb: model.vram.mb });
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("strong", { text: model.name }),
          el("span.memory-item-actions", {}, [edit, remove]),
        ]),
        el("p.muted", { text: [model.path, folder, vram, model.direction ? t("ffn {ffn} · attn {attn}", { ffn: model.ffn_scale, attn: model.attn_scale }) : t("no direction"),
          model.layers ? t("layers {layers}", { layers: model.layers }) : ""].filter(Boolean).join(" · ") }),
        model.error ? el("p.error-box", { text: model.error }) : null,
        details,
      ]));
      details.append(modelForm(client, status, model, () => refresh()));
    });
    section.append(el("h4", { text: t("Add a steered model") }), modelForm(client, status, null, () => refresh()));
    if (status.models.length) section.append(researchLab(client, status));
    section.append(el("button.button", { style: "margin-top:8px", text: t("Check again"), onclick: () => refresh(true) }));
  };
  await refresh();
}
