/**
 * Settings > Models > colibrì server (C1a, owner only): a colibrì server (`coli serve`) running on THIS computer as
 * one more local backend, OFF by default. The owner switches it on and sees whether it answers now and its models
 * ("<model>@colibri"). The address (loopback only) and the key variable are set in config/settings.local.yaml
 * (remote_models.colibri). Loaded the first time the section opens.
 *
 *   GET /api/models/providers/colibri          PUT /api/models/providers/colibri {enabled}
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const URL_PATH = "/api/models/providers/colibri";

function state(row) {
  if (!row.enabled) return t("Off");
  if (row.refused) return t("Refused: {reason}", { reason: row.refused });
  return row.reachable ? t("Running: {count} models", { count: row.models.length }) : t("Not running");
}

function card(row, client, redraw) {
  const enabled = el("input", { type: "checkbox", checked: row.enabled });
  enabled.addEventListener("change", async () => {
    enabled.disabled = true;
    try { redraw(await client.request(URL_PATH, { method: "PUT", body: { enabled: enabled.checked } })); } catch (error) {
      enabled.checked = !enabled.checked;
      enabled.disabled = false;
      showToast(error.message, { error: true });
    }
  });
  const check = el("button.button.small", { text: t("Check again"), disabled: !row.enabled, onclick: async () => {
    check.disabled = true;
    try { redraw(await client.request(URL_PATH)); } catch (error) { showToast(error.message, { error: true }); check.disabled = false; }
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

/** Renders the section into `box` (a <details>). */
export async function renderColibri(box, client) {
  await loadPageCatalog("model_sources");
  const body = el("div");
  box.append(body);
  const draw = (row) => {
    body.replaceChildren(
      el("p.muted", { text: t("Off by default. A colibrì server you start yourself on this computer (coli serve); its models are listed as <model>@colibri and used only when you pick one for a chat. Nothing leaves this computer.") }),
      el("p.muted", { text: t("colibrì keeps its model in the GPU and RAM itself: do not use a colibrì model and an Ollama or llama.cpp model on the GPU at the same time.") }),
      card(row, client, draw));
  };
  try { draw(await client.request(URL_PATH)); } catch (error) { body.append(el("p.error-box", { text: error.message })); }
}
