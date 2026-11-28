/**
 * Settings > Models > Model folders (UNS-27, owner only): the Hugging Face (safetensors) and MLX folders of the
 * models folder, read from their files (exact parameters, precision, size), what this computer has to convert them
 * (never installed), MLX's status ("not available here" off Apple silicon), a one-time conversion with its plan and
 * consent, the conversions' progress (the engine's event stream, at most one event a second, closed when the section
 * closes: no polling), and "Serve with llama-server" for a converted GGUF. Loaded the first time the section opens.
 *
 *   GET  /api/models/folders                   POST /api/models/folders/jobs/{id}/stop
 *   GET  /api/models/folders/stream            POST /api/models/folders/serve {gguf}
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import "../utils/sse_stream.js";
import { el, formatBytes } from "../utils/dom.js";
import { localized, renderPlan } from "./model_sources_plan.js";
import { showToast } from "./toast.js";

const BASE = "/api/models/folders";
const STATES = { waiting: mark("waiting to start"), running: mark("converting"), done: mark("converted"), failed: mark("conversion failed"), stopped: mark("conversion stopped") };

/** Reads the conversions' stream until it ends or `signal` aborts. */
export async function followConversions(client, onJobs, signal) {
  const response = await fetch(client.url(`${BASE}/stream`), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onJobs(JSON.parse(message.data).jobs || []);
  });
}

function toolsLine(tools) {
  const found = [
    tools.converter ? t("converter: {path}", { path: tools.converter }) : t("converter: not found"),
    tools.converter ? (tools.python ? t("its Python: {path}", { path: tools.python }) : t("its Python: not found")) : null,
    tools.quantize ? t("llama-quantize: {types}", { types: (tools.quantize_types || []).join(", ") || "-" }) : t("llama-quantize: not found"),
    tools.ollama ? t("ollama: found") : t("ollama: not found"),
  ].filter(Boolean);
  return el("p.muted", { text: found.join(" · ") });
}

function jobRow(job, client) {
  const state = t(STATES[job.state] || job.state);
  const status = job.status_key ? t(job.status_key, job.status_params) : job.status;
  const error = job.error_key ? t(job.error_key, job.error_params) : job.error;
  const row = el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [el("strong", { text: `${job.folder} → ${job.type}` }),
      el("span.muted", { text: `${state} · ${job.percent}%${status ? " · " + status : ""}` })]),
    error ? el("p.error-box", { text: error }) : null,
    job.left_partial ? el("p.muted", { text: t("The partial file stays at {path}", { path: job.left_partial }) }) : null,
  ]);
  if (job.state === "running" || job.state === "waiting") {
    row.append(el("button.button.small", { text: t("Stop"), onclick: async () => {
      try { await client.request(`${BASE}/jobs/${job.id}/stop`, { method: "POST" }); } catch (error) { showToast(error.message, { error: true }); }
    } }));
  }
  return row;
}

function servedButton(client, gguf) {
  return el("button.button.small", { text: t("Serve with llama-server"), onclick: async (event) => {
    event.target.disabled = true;
    try {
      const answer = await client.request(`${BASE}/serve`, { method: "POST", body: { gguf } });
      showToast(answer.written ? t("Saved as the local model {name}: it is served after a restart", { name: answer.name })
        : t("Already a local model: {name}", { name: answer.name }));
    } catch (error) { showToast(error.message, { error: true }); event.target.disabled = false; }
  } });
}

function folderRow(folder, view, client, onStarted) {
  const meta = [folder.architecture, folder.parameters ? `${(folder.parameters / 1e9).toFixed(2)}B` : null, folder.dtype,
    formatBytes(folder.weights_bytes), folder.mlx_quantized ? "MLX" : null].filter(Boolean).join(" · ");
  const row = el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [el("strong", { text: folder.name }), el("span.muted", { text: meta })]),
    folder.problem ? el("p.muted", { text: localized(folder.problem) }) : null,
  ]);
  for (const gguf of folder.converted || []) {
    row.append(el("div.row", {}, [el("span", { text: t("Converted: {file}", { file: gguf.split("/").pop() }) }), servedButton(client, gguf)]),
      el("p.muted", { text: t("Import it into Ollama from the model menu (From the models folder), or serve it with CarlEgid's llama-server.") }));
  }
  if (folder.chat && !folder.mlx_quantized && !(folder.converted || []).length) {
    const plan = el("div");
    const open = el("button.button.small", { text: t("Convert once...") });
    open.addEventListener("click", async () => {
      open.hidden = true;
      await renderPlan(plan, client, folder.name, { types: view.types, type: view.default_type,
        route: view.tools.converter ? "gguf" : "ollama", onStarted });
    });
    row.append(open, plan);
  }
  return row;
}

/** Renders the section into `box` (a <details>); the stream follows while it is open. */
export async function renderModelFolders(box, client) {
  await loadPageCatalog("model_sources");
  const body = el("div");
  const jobs = el("div");
  box.append(body);
  let controller = null;
  const follow = () => {
    if (controller) return;
    controller = new AbortController();
    followConversions(client, (list) => { jobs.replaceChildren(); list.forEach((job) => jobs.append(jobRow(job, client))); }, controller.signal)
      .catch(() => {}).finally(() => { controller = null; });
  };
  box.addEventListener("toggle", () => { if (box.open) follow(); else controller?.abort(); });
  const refresh = async () => {
    body.replaceChildren();
    let view;
    try { view = await client.request(BASE); } catch (error) { body.append(el("p.error-box", { text: error.message })); return; }
    body.append(
      el("p.muted", { text: t("Hugging Face folders in {folder}: a safetensors folder is converted once to a GGUF beside it, with your consent, then used like any local model. Nothing is installed or downloaded.", { folder: view.models_dir }) }),
      toolsLine(view.tools),
      el("p.muted", { text: view.mlx.available ? t("MLX: available ({python})", { python: view.mlx.python }) : t("MLX: {reason}", { reason: localized(view.mlx.reason) }) }),
      ...(view.listed_in_menu ? [] : [el("p.muted", { text: t("The model menu lists these folders when model_folders.scan is on.") })]));
    if (!view.folders.length) body.append(el("p.muted", { text: t("No Hugging Face folder with safetensors here.") }));
    view.folders.forEach((folder) => body.append(folderRow(folder, view, client, () => follow())));
    body.append(el("h4", { text: t("Conversions") }), jobs);
    view.jobs.forEach((job) => jobs.append(jobRow(job, client)));
  };
  await refresh();
  follow();
}
