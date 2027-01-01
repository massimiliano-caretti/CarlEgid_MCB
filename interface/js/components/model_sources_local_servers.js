/**
 * Settings > Models > colibrì server / vLLM server / Strata server (C1a, owner only): a model server running on THIS
 * computer as one more local backend, each OFF by default (engine/llm/backends/openai_compatible/local_server.py). The
 * owner switches it on and sees whether it answers now and its models ("<model>@colibri", "<model>@vllm",
 * "<model>@strata"). The address (loopback only) and the key variable are set in config/settings.local.yaml
 * (remote_models.colibri, remote_models.vllm, remote_models.strata). Loaded the first time a section opens.
 *
 *   GET /api/models/providers/{colibri|vllm|strata}    PUT /api/models/providers/{colibri|vllm|strata} {enabled}
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/models/providers/";

/** What each server's section says above its card (literal t() calls: the catalogs collect them). */
const NOTES = {
  colibri: () => [
    t("Off by default. A colibrì server you start yourself on this computer (coli serve); its models are listed as <model>@colibri and used only when you pick one for a chat. Nothing leaves this computer."),
    t("colibrì keeps its model in the GPU and RAM itself: do not use a colibrì model and an Ollama or llama.cpp model on the GPU at the same time.")],
  vllm: () => [
    t("Off by default. A vLLM server you start yourself on this computer (vllm serve); its models are listed as <model>@vllm and used only when you pick one for a chat. Nothing leaves this computer."),
    t("vLLM reserves its share of the GPU memory when it starts and keeps it until it stops: on an 8 GB card it cannot run beside an Ollama or llama.cpp model. Stop vllm serve before using the other models.")],
  strata: () => [
    t("Off by default. A Strata server you start yourself on this computer (strata serve); its models are listed as <model>@strata and used only when you pick one for a chat. Nothing leaves this computer."),
    t("Strata keeps its model in the GPU memory: do not use a Strata model and an Ollama or llama.cpp model on the GPU at the same time. A Strata that CarlEgid started gives the memory back by unloading its model, and keeps running.")],
};

function state(row) {
  if (!row.enabled) return t("Off");
  if (row.refused) return t("Refused: {reason}", { reason: row.refused });
  return row.reachable ? t("Running: {count} models", { count: row.models.length }) : t("Not running");
}

function card(row, client, redraw, path) {
  const enabled = el("input", { type: "checkbox", checked: row.enabled });
  enabled.addEventListener("change", async () => {
    enabled.disabled = true;
    try { redraw(await client.request(path, { method: "PUT", body: { enabled: enabled.checked } })); } catch (error) {
      enabled.checked = !enabled.checked;
      enabled.disabled = false;
      showToast(error.message, { error: true });
    }
  });
  const check = el("button.button.small", { text: t("Check again"), disabled: !row.enabled, onclick: async () => {
    check.disabled = true;
    try { redraw(await client.request(path)); } catch (error) { showToast(error.message, { error: true }); check.disabled = false; }
  } });
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [el("label.checkbox-row", {}, [enabled, el("strong", { text: row.label })]),
      el("span.badge", { text: state(row) })]),
    el("p.muted", { text: t("Address: {url}", { url: row.url }) }),
    el("p.muted", { text: row.key_env ? t("Key: from {name} ({state})", { name: row.key_env, state: row.key_set ? t("set") : t("not set") }) : t("Key: none") }),
    el("div.row", {}, [check]),
    row.error && row.enabled ? el("p.error-box", { text: row.error }) : null,
    row.models.length ? el("details", {}, [el("summary", { text: t("{count} models", { count: row.models.length }) }),
      el("ul", {}, row.models.map((name) => el("li", { text: name })))]) : null,
  ]);
}

/** Renders the section of server `name` ("colibri" | "vllm" | "strata") into `box` (a <details>). */
export async function renderLocalServer(box, client, name) {
  await loadPageCatalog("model_sources");
  const path = BASE + name;
  const body = el("div");
  box.append(body);
  const draw = (row) => {
    body.replaceChildren(...NOTES[name]().map((text) => el("p.muted", { text })), card(row, client, draw, path));
  };
  try { draw(await client.request(path)); } catch (error) { body.append(el("p.error-box", { text: error.message })); }
}

export const renderColibri = (box, client) => renderLocalServer(box, client, "colibri");
export const renderVllm = (box, client) => renderLocalServer(box, client, "vllm");
export const renderStrata = (box, client) => renderLocalServer(box, client, "strata");
