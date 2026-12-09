/**
 * Model guide (first-run wizard + catalogue): the GPU and RAM detected on this computer, the model proposed for
 * each use (fast chat, coding, vision, documents, media) and the whole catalogue with, per model, its size, the
 * context / VRAM fit computed by the engine's memory planner for THIS machine, licence, use and the command.
 * CarlEgid never downloads a model: the `ollama pull` commands are shown to copy and run in a terminal. A computer with
 * no usable llama.cpp build also sees the official build for its card, with its size and licence and one button that
 * asks for confirmation first (STR-1, llamacpp_accelerator.js renderFirstBuild).
 *
 * It opens by itself once for the owner when Ollama has no chat model at all (interface.first_run_wizard),
 * and from Settings > Health at any time. Data: GET /api/system/model-catalogue (owner only).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { renderGenderSection } from "./gender_choice.js";
import { showToast } from "./toast.js";

const USE_LABELS = {
  chat: mark("Fast chat"),
  coding: mark("Coding"),
  vision: mark("Vision"),
  documents: mark("Documents and memory (embeddings)"),
  media: mark("Images, screenshots and video frames"),
};
const VERDICT_LABELS = {
  gpu: mark("fits on the GPU"),
  split: mark("GPU + CPU (slower)"),
  cpu: mark("CPU only"),
  too_big: mark("does not fit"),
};
const VERDICT_COLORS = { gpu: "var(--accent)", split: "var(--warning)", cpu: "var(--text-muted)", too_big: "var(--danger)" };
const REASON_LABELS = {
  fits_gpu: mark("the best one that fits this machine with enough context"),
  split: mark("no model of this kind fits whole on the GPU: part of it runs on the CPU"),
  cpu: mark("no usable GPU: chosen for the CPU speed"),
  smallest: mark("none reaches the context this use needs: the smallest one"),
  none_fits: mark("no model of this kind fits in the memory of this computer"),
};

function tokens(value) {
  if (!value) return "-";
  return value >= 1024 ? `${Math.round(value / 1024)}k` : String(value);
}

function commandRow(command) {
  return el("div.form-row", { style: "align-items:center;gap:8px" }, [
    el("code", { text: command, style: "user-select:all;word-break:break-all" }),
    el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(command); showToast(t("Command copied")); } }),
  ]);
}

function fitText(fit) {
  const label = t(VERDICT_LABELS[fit.verdict] || fit.verdict);
  if (fit.verdict === "too_big") return label;
  if (fit.verdict === "split") {
    return t("{label}: {layers}/{total} layers on the GPU, context {context}",
      { label, layers: fit.gpu_layers, total: fit.total_layers, context: tokens(fit.num_ctx) });
  }
  return t("{label}, context {context}", { label, context: tokens(fit.num_ctx) });
}

function machineText(machine) {
  const gpu = machine.gpu.available
    ? t("GPU: {names} ({vram} GB of VRAM)", { names: machine.gpu.names.join(", ") || "NVIDIA", vram: (machine.gpu.total_mb / 1024).toFixed(1) })
    : t("No NVIDIA GPU detected: models run on the CPU");
  return `${gpu} · ${t("RAM: {ram} GB", { ram: (machine.ram_total_mb / 1024).toFixed(1) })} · ${t("{cpus} CPU threads", { cpus: machine.cpus })}`;
}

function proposalsView(report) {
  const rows = Object.entries(report.proposals).map(([use, proposal]) => {
    const model = report.models.find((item) => item.name === proposal.model) || {};
    return el("div", { style: "border:1px solid var(--border);border-radius:8px;padding:8px 10px;margin:6px 0" }, [
      el("div", {}, [el("strong", { text: t(USE_LABELS[use] || use) }), ` · ${proposal.model} `,
        proposal.installed ? el("span", { text: t("installed"), style: "color:var(--accent);font-weight:600" }) : null]),
      el("p.muted", { text: `${model.fit ? fitText(model.fit) : ""} · ${model.size_gb} GB · ${t(REASON_LABELS[proposal.reason] || proposal.reason)}` }),
      proposal.installed ? null : commandRow(proposal.command),
    ]);
  });
  return el("div", {}, rows);
}

function catalogueTable(report, use) {
  const models = report.models.filter((model) => !use || model.uses.includes(use));
  const header = [t("Model"), t("Size"), t("On this computer"), t("Licence"), t("Purpose"), t("Command")];
  return el("table", { style: "width:100%;border-collapse:collapse;font-size:0.9em" }, [
    el("thead", {}, [el("tr", {}, header.map((text) => el("th", { text, style: "text-align:left;padding:4px" })))]),
    el("tbody", {}, models.map((model) => el("tr", { style: "border-top:1px solid var(--border)" }, [
      el("td", { style: "padding:4px" }, [el("strong", { text: model.name }), model.note ? el("div.muted", { text: model.note }) : null]),
      el("td", { style: "padding:4px;white-space:nowrap", text: `${model.size_gb} GB*` }),
      el("td", { style: `padding:4px;color:${VERDICT_COLORS[model.fit.verdict] || "inherit"}`, text: fitText(model.fit) }),
      el("td", { style: "padding:4px", text: model.licence }),
      el("td", { style: "padding:4px", text: model.uses.map((item) => t(USE_LABELS[item] || item)).join(", ") }),
      el("td", { style: "padding:4px" }, [model.installed
        ? el("span", { text: t("installed"), style: "color:var(--accent)" })
        : el("button.button.small", { text: t("Copy"), title: model.command,
          onclick: async () => { await copyToClipboard(model.command); showToast(t("Command copied")); } })]),
    ]))),
  ]);
}

/** Opens the model guide. firstRun: the welcome text of the first start. */
export async function openModelGuide(client, { firstRun = false } = {}) {
  const { body } = openDialog({ title: firstRun ? t("Welcome: choose your models") : t("Model guide"), wide: true });
  const content = el("div");
  const engine = el("div");
  body.append(
    el("p.muted", { text: t("CarlEgid runs models on this computer through Ollama. It never downloads a model by itself: copy a command, run it in a terminal, then press Refresh.") }),
    engine,
    content,
  );
  import("./llamacpp_accelerator.js").then(({ renderFirstBuild }) => renderFirstBuild(client, engine)).catch(() => {});
  if (firstRun) renderGenderSection(body, client);       // the welcome also asks how she speaks of herself
  const render = async () => {
    clear(content);
    content.append(el("p.muted", { text: t("Checking...") }));
    let report;
    try {
      report = await client.request("/api/system/model-catalogue");
    } catch (error) {
      clear(content);
      content.append(el("p.error-box", { text: error.message }));
      return;
    }
    clear(content);
    if (!report.ollama) content.append(el("p.error-box", { text: t("Ollama does not answer: install it from ollama.com and start it (ollama serve), then press Refresh.") }));
    const filter = el("select", {}, [el("option", { value: "", text: t("Every use") }),
      ...Object.keys(report.uses).map((use) => el("option", { value: use, text: t(USE_LABELS[use] || use) }))]);
    const table = el("div", { style: "overflow-x:auto" }, [catalogueTable(report, "")]);
    filter.addEventListener("change", () => table.replaceChildren(catalogueTable(report, filter.value)));
    content.append(
      el("p", { text: machineText(report.machine) }),
      el("h3", { text: t("Proposed for this computer") }),
      proposalsView(report),
      el("h3", { text: t("Catalogue") }),
      el("div.form-row", {}, [el("label.form-field", {}, [t("Purpose"), filter])]),
      table,
      el("p.muted", { text: t("* Sizes are approximate (from the ollama.com library). The fit is computed by CarlEgid's memory planner for this computer, as if the model had the GPU to itself.") }),
      el("button.button", { style: "margin-top:8px", text: t("Refresh"), onclick: async () => {
        try { await client.request("/api/models/refresh", { method: "POST" }); } catch (_) { /* Ollama not running yet */ }
        render();
      } }),
    );
  };
  await render();
}

/**
 * First start: opens the guide once for the owner when no chat model is installed (a working installation never
 * sees it). Closing it does not bring it back: Settings > Health > Model guide opens it again.
 */
export async function maybeOpenFirstRunGuide(client) {
  const config = appState.get("config") || {};
  if (!config.first_run_wizard || !config.access?.owner || appState.get("preferences").modelGuideShown) return;
  let models;
  try { models = await client.models(); } catch (_) { return; }
  if ((models || []).length) return;                    // the list already excludes the embedding models
  appState.setPreference("modelGuideShown", true);
  openModelGuide(client, { firstRun: true });
}
