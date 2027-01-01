// @ts-check
/**
 * What the Model Hub page draws from the engine's answers (no calls here: the page passes its handlers).
 *
 *   resultList(results, onOpen)          the search results: id, task, downloads, likes, licence, format badges
 *   verdictText(fit)                     "Whole on the GPU, up to 32k tokens" / split / CPU only / too big
 *   repoView(view, handlers)             one repository: its facts, the warnings (its own code, pickle files), the
 *                                        quantisation choices with the estimate for this computer, the selected
 *                                        choice on the usual GPUs and at a few contexts, the 16-bit weights and the
 *                                        fine-tuning memory, every file with its own Download button
 *   handlers: {onDownload(file), onHeader(file), onReadme(), onSelect(label)}
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { bytes, compact, megabytes, tokens } from "./model_hub_api.js";

const badge = (text, kind = "") => el(`span.model-hub-badge${kind ? `.${kind}` : ""}`, { text });

export function resultList(results, onOpen) {
  if (!results.length) return el("p.model-hub-empty", { text: t("Nothing found.") });
  return el("ul.model-hub-results", {}, results.map((row) => el("li.model-hub-result", {}, [
    el("button.model-hub-result-open", { type: "button", onclick: () => onOpen(row), title: t("Open {repo}", { repo: row.id }) }, [
      el("span.model-hub-result-id", { text: row.id }),
      el("span.model-hub-result-meta", { text: [row.task, row.library].filter(Boolean).join(" · ") }),
    ]),
    el("span.model-hub-result-stats", {}, [
      t("{count} downloads", { count: compact(row.downloads) }), " · ", t("{count} likes", { count: compact(row.likes) }),
      row.licence ? ` · ${row.licence}` : "",
    ]),
    el("span.model-hub-result-badges", {}, [row.gguf ? badge("GGUF") : null, row.safetensors ? badge("safetensors") : null,
      row.gated ? badge(t("Gated"), "warn") : null]),
  ])));
}

export function verdictText(fit) {
  if (!fit || !fit.verdict) return t("Not estimated");
  if (fit.verdict === "gpu") return t("Whole on the GPU, up to {context} tokens", { context: tokens(fit.num_ctx) });
  if (fit.verdict === "split") return t("Split: {layers} of {total} layers on the GPU", { layers: fit.gpu_layers, total: fit.total_layers });
  if (fit.verdict === "cpu") return t("On the CPU only, up to {context} tokens", { context: tokens(fit.usable_ctx || fit.num_ctx) });
  return t("Too big for this memory");
}

function facts(info) {
  const rows = [
    [t("Licence"), info.licence || t("not stated")], [t("Task"), info.task], [t("Library"), info.library],
    [t("Architecture"), (info.architectures || []).join(", ") || info.gguf_architecture || info.model_type],
    [t("Base model"), info.base_model], [t("Parameter count"), info.params ? compact(info.params) : ""],
    [t("Downloads"), compact(info.downloads)], [t("Commit"), (info.sha || "").slice(0, 12)],
  ].filter(([, value]) => value);
  return el("dl.model-hub-facts", {}, rows.flatMap(([name, value]) => [el("dt", { text: name }), el("dd", { text: String(value) })]));
}

function warnings(view, hubToken = false) {
  const code = view.custom_code || {};
  const entries = Object.entries(code.auto_map || {});
  const list = [];
  if (entries.length || (code.python_files || []).length) {
    list.push(el("div.model-hub-warning", { role: "note" }, [
      el("strong", { text: t("This model brings its own code") }),
      el("p", { text: t("Its configuration asks to run Python code from the repository (trust_remote_code). CarlEgid never runs it unless you approve this exact commit after the download, in On this computer > Scan.") }),
      el("ul", {}, [...entries.map(([name, ref]) => el("li", { text: `${name}: ${ref}` })),
        ...(code.python_files || []).map((name) => el("li", { text: name }))]),
    ]));
  }
  if ((view.pickle_files || []).length) {
    list.push(el("div.model-hub-warning", { role: "note" }, [
      el("strong", { text: t("Pickle files") }),
      el("p", { text: t("These files can run code when they are loaded: prefer the .safetensors or GGUF files. Each one needs its own extra OK, and the scan checks it before anything loads it.") }),
      el("p.model-hub-files-inline", { text: view.pickle_files.slice(0, 12).join(", ") }),
    ]));
  }
  if (view.info?.gated) list.push(el("p.model-hub-note", { text: hubToken
    ? t("Gated: accept its licence on huggingface.co first. Your Hugging Face token (Settings) goes with the download of its files, and only with them.")
    : t("Gated: accept its licence on huggingface.co first. CarlEgid sends no token, so a gated file cannot be downloaded from here yet.") }));
  return list;
}

function choiceTable(view, selected, handlers) {
  if (!(view.choices || []).length) return null;
  const head = el("tr", {}, [t("Quantisation choice"), t("Size"), t("Bits per weight"), t("On this computer"), ""].map((name) => el("th", { text: name })));
  const rows = view.choices.map((choice) => el(`tr${choice.label === selected ? ".selected" : ""}`, {}, [
    el("td", {}, [el("button.model-hub-link", { type: "button", text: choice.label, onclick: () => handlers.onSelect(choice.label) }),
      choice.parts > 1 ? badge(t("{count} parts", { count: choice.parts })) : null, choice.complete ? null : badge(t("incomplete"), "warn")]),
    el("td.number", { text: bytes(choice.size) }),
    el("td.number", { text: choice.bits ? String(choice.bits) : "–" }),
    el(`td.verdict-${choice.estimate?.here?.verdict || "none"}`, { text: verdictText(choice.estimate?.here) }),
    el("td", {}, choice.files.map((file) => el("button.button.small", { type: "button", text: choice.files.length > 1 ? t("Download part") : t("Download"),
      title: file, onclick: () => handlers.onDownload(file) }))),
  ]));
  return el("div.model-hub-scroll", {}, [el("table.model-hub-table.model-hub-choices", {}, [head, ...rows])]);
}

function gpuTable(estimate) {
  if (!estimate) return null;
  const head = el("tr", {}, [t("GPU"), t("How it runs")].map((name) => el("th", { text: name })));
  const rows = (estimate.gpus || []).map((row) => el("tr", {}, [el("td.number", { text: `${row.gb} GB` }),
    el(`td.verdict-${row.verdict}`, { text: verdictText(row) })]));
  const contexts = (estimate.contexts || []).map((row) => el("li", { text: t("{context} tokens: {memory}", { context: tokens(row.context), memory: megabytes(row.total_mb) }) }));
  return el("div.model-hub-estimate", {}, [
    el("div.model-hub-scroll", {}, [el("table.model-hub-table", {}, [head, ...rows])]),
    el("div", {}, [el("p.model-hub-subtitle", { text: t("Memory at a context (weights, KV cache, buffers)") }), el("ul.model-hub-contexts", {}, contexts),
      estimate.shape_known ? null : el("p.model-hub-note", { text: t("The layer layout is not known yet: the KV cache is a rough guess.") })]),
  ]);
}

function filesList(view, handlers) {
  const head = el("tr", {}, [t("File"), t("Size"), t("Checksum"), ""].map((name) => el("th", { text: name })));
  const rows = (view.files || []).slice(0, 400).map((file) => el("tr", {}, [
    el("td.model-hub-file", { text: file.name }), el("td.number", { text: bytes(file.size) }),
    el("td", { text: file.sha256 ? "sha256" : file.blob ? "git" : "–" }),
    el("td", {}, [el("button.button.small", { type: "button", text: t("Download"), title: file.name, onclick: () => handlers.onDownload(file.name) })]),
  ]));
  return el("details.model-hub-files", {}, [el("summary", { text: t("All files ({count})", { count: (view.files || []).length }) }),
    el("div.model-hub-scroll", {}, [el("table.model-hub-table", {}, [head, ...rows])])]);
}

function weightsBlock(view) {
  if (!view.weights_estimate) return null;
  const tuning = view.fine_tuning || {};
  return el("section.model-hub-block", {}, [
    el("h3.model-hub-subtitle", { text: t("16-bit weights ({format}, {size})", { format: view.weights.format, size: bytes(view.weights.size) }) }),
    el("p", { text: verdictText(view.weights_estimate.here) }),
    tuning.qlora ? el("p", { text: t("Fine-tuning here (2048 tokens, checkpointing): QLoRA about {qlora}, LoRA about {lora}", {
      qlora: megabytes(tuning.qlora.total_mb), lora: megabytes(tuning.lora.total_mb) }) }) : null,
    tuning.qlora ? el("p.model-hub-note", { text: tuning.qlora.fits_here ? t("QLoRA fits this GPU.") : t("QLoRA does not fit this GPU.") }) : null,
  ]);
}

export function repoView(view, selected, handlers) {
  const info = view.info || {};
  const choice = (view.choices || []).find((row) => row.label === selected) || (view.choices || [])[0];
  return el("article.model-hub-repo", {}, [
    el("header.model-hub-repo-header", {}, [
      el("h2.model-hub-repo-title", { text: info.repo }),
      el("a.model-hub-link", { href: `https://huggingface.co/${info.kind === "dataset" ? "datasets/" : ""}${info.repo}`, target: "_blank",
        rel: "noopener noreferrer", text: t("Open on huggingface.co") }),
      el("button.button.small", { type: "button", text: t("Show the model card"), onclick: () => handlers.onReadme() }),
    ]),
    facts(info),
    ...warnings(view, Boolean(handlers.hubToken)),
    view.machine ? el("p.model-hub-note", { text: t("This computer: GPU {gpu}, RAM {ram} (the planner keeps {reserve} free).", {
      gpu: view.machine.gpu ? megabytes(view.machine.gpu_mb) : t("none"), ram: megabytes(view.machine.ram_mb), reserve: megabytes(view.machine.vram_reserve_mb) }) }) : null,
    view.header_needed && choice ? el("p.model-hub-note", {}, [
      t("No config.json gives this model's layers: the estimate counts the weights only. "),
      el("button.button.small", { type: "button", text: t("Read the GGUF header (up to 8 MB from huggingface.co)"), onclick: () => handlers.onHeader(choice.files[0]) }),
    ]) : null,
    view.shape_from ? el("p.model-hub-note", { text: t("Layout from {source}.", { source: view.shape_from }) }) : null,
    choiceTable(view, choice?.label, handlers),
    choice ? el("section.model-hub-block", {}, [el("h3.model-hub-subtitle", { text: t("{label} on other GPUs", { label: choice.label }) }), gpuTable(choice.estimate)]) : null,
    weightsBlock(view),
    filesList(view, handlers),
  ]);
}
