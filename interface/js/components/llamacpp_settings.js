/**
 * Settings > Models: optional llama.cpp backend for Mixture-of-Experts models that do not fit
 * in the VRAM (engine/llm/backends/llamacpp/). Shows, for every model, whether the backend is
 * available, not applicable or missing its binary (with the reason) and lets the owner opt in.
 * Nothing is installed from here: llama.cpp is installed by the user (link to the docs).
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/llamacpp";
const STATUS_LABELS = {          // mark(): collected for the catalogs, translated with t() where shown
  available: mark("available"),
  not_applicable: mark("not applicable"),
  missing_binary: mark("missing binary"),
  error: mark("error"),
};

function lazySection(title, render) {
  const box = el("details", { style: "margin:8px 0" }, [el("summary", { text: title })]);
  let loaded = false;
  box.addEventListener("toggle", async () => {
    if (!box.open || loaded) return;
    loaded = true;
    try { await render(box); } catch (error) { loaded = false; showToast(error.message, { error: true }); }
  });
  return box;
}

export async function renderLlamaCppSettings(body, client) {
  const section = el("div");
  // UNS-17: the switches (mmap, mlock, RAM cache, checkpoints, vision, each local model's fields) load at first opening
  const switches = el("details.llamacpp-switches", { style: "margin:8px 0" }, [el("summary", { text: t("llama.cpp switches") })]);
  let loaded = false;
  switches.addEventListener("toggle", async () => {
    if (!switches.open || loaded) return;
    loaded = true;
    const { renderLlamaCppSwitches } = await import("./llamacpp_switches.js");
    await renderLlamaCppSwitches(switches, client);
  });
  // Settings > Models and engines (E3a): one row per task (model, engine, Automatic or a choice, state), loaded at
  // its first opening
  body.append(el("h3", { text: t("Models and engines") }),
    lazySection(t("Show"), async (box) => (await import("./models_engines_settings.js")).renderModelsAndEngines(box, client)));
  body.append(el("h3", { text: t("Models") }),
    el("p.muted", { text: t("Accelerated backend for large Mixture-of-Experts models (llama.cpp): attention and KV cache on the GPU, experts in RAM. Off by default; used only for the models you enable and only when it applies, otherwise Ollama is used as before.") }),
    section, switches,
    // UNS-27: Hugging Face / MLX folders and the Anthropic / OpenRouter connections, each loaded at its first opening
    lazySection(t("Model folders (Hugging Face, MLX)"), async (box) => (await import("./model_sources_folders.js")).renderModelFolders(box, client)),
    lazySection(t("Remote providers (leave this computer)"), async (box) => (await import("./model_sources_providers.js")).renderRemoteProviders(box, client)),
    lazySection(t("colibrì server (on this computer)"), async (box) => (await import("./model_sources_local_servers.js")).renderColibri(box, client)),
    lazySection(t("vLLM server (on this computer)"), async (box) => (await import("./model_sources_local_servers.js")).renderVllm(box, client)),
    lazySection(t("Strata server (on this computer)"), async (box) => (await import("./model_sources_local_servers.js")).renderStrata(box, client)));

  const refresh = async () => {
    clear(section);
    section.append(el("p.muted", { text: t("Checking...") }));
    let status;
    try { status = await client.request(BASE); } catch (error) { clear(section); section.append(el("p.error-box", { text: error.message })); return; }
    clear(section);
    if (!status.binary && !status.hardware?.needs_build) {    // a computer without one: the offer below (STR-1)
      section.append(el("p.muted", {}, [
        t("llama-server was not found. Install llama.cpp yourself, then set llamacpp.binary in config/settings.yaml or put llama-server on the PATH: "),
        el("a", { href: status.docs_url, target: "_blank", rel: "noopener", text: t("installation guide") }),
      ]));
    } else if (status.binary) {
      section.append(el("p.muted", { text: t("llama-server: {path}", { path: status.binary }) }));
    }
    if (status.hardware) {            // UNS-29: the accelerator and the build that matches it (its own module)
      const accelerator = el("div");
      section.append(accelerator);
      import("./llamacpp_accelerator.js").then(({ renderLlamaCppAccelerator }) => renderLlamaCppAccelerator(accelerator, status.hardware, client));
    }
    status.models.forEach((model) => {
      const toggle = el("input", { type: "checkbox", checked: model.enabled });
      toggle.addEventListener("change", async () => {
        try {
          await client.request(`${BASE}/models`, { method: "PUT", body: { model: model.model, enabled: toggle.checked } });
          showToast(toggle.checked ? t("llama.cpp enabled for {model}", { model: model.model }) : t("llama.cpp disabled for {model}", { model: model.model }));
        } catch (error) { toggle.checked = !toggle.checked; showToast(error.message, { error: true }); }
      });
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("label.checkbox-row", {}, [toggle, el("strong", { text: model.model })]),
          el("span.muted", { text: `${t(STATUS_LABELS[model.status] || model.status)}${model.running ? " · " + t("running") : ""}` }),
        ]),
        el("p.muted", { text: model.reason }),
        model.last_fallback ? el("p.muted", { text: t("Last fallback to Ollama: {reason}", { reason: model.last_fallback }) }) : null,
      ]));
    });
    (status.local_models || []).forEach((local) => {   // llamacpp.local_models: GGUF files served without Ollama
      const state = !local.readable ? t("GGUF not readable: {path}", { path: local.gguf })
        : local.running ? t("running, {layers} layers on the GPU", { layers: local.gpu_layers ?? "?" }) : t("available");
      const drafter = el("div");      // INF-6: its drafter, on per kind and the gain measured (its own module)
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [el("strong", { text: local.name }), el("span.muted", { text: state })]),
        el("p.muted", { text: t("Local GGUF without Ollama, names: {names}", { names: local.aliases.join(", ") }) }),
        drafter,
      ]));
      if (local.drafter) {
        import("./llamacpp_drafter.js").then(({ renderLlamaCppDrafter }) => renderLlamaCppDrafter(
          drafter, [local.name, ...local.aliases], local.drafter, status.drafters));
      }
    });
    section.append(el("button.button", { style: "margin-top:8px", text: t("Check again"), onclick: refresh }));
  };
  await refresh();
}
