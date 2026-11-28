/**
 * Settings > Models > Remote providers (UNS-27, owner only): Anthropic and OpenRouter, OFF by default. The owner
 * stores a key (kept in the secret store, never shown again), connects, tests the connection and sees the models.
 * A connected provider's models carry "leaves this computer" in the model menu and are used only when the owner picks
 * one for a chat: never the automatic router, never other accounts, network users or a person's own activities
 * unless the owner assigns the model. Loaded the first time the section opens.
 *
 *   GET /api/models/providers          PUT /api/models/providers/{name} {api_key?, connected?}
 *   POST /api/models/providers/{name}/test      DELETE /api/models/providers/{name}/key
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/models/providers";
const SOURCES = { file: mark("stored on this computer"), env: mark("from an environment variable") };

function providerCard(row, client, redraw) {
  const key = el("input", { type: "password", autocomplete: "off", placeholder: t("API key"), "aria-label": t("API key of {name}", { name: row.label }) });
  const connected = el("input", { type: "checkbox", checked: row.connected });
  const result = el("p.muted");
  const save = async (body) => {
    try { redraw(await client.request(`${BASE}/${row.name}`, { method: "PUT", body })); } catch (error) { showToast(error.message, { error: true }); }
  };
  connected.addEventListener("change", () => save({ connected: connected.checked }));
  const keyButton = el("button.button.small", { text: t("Save the key"), onclick: () => {
    if (!key.value.trim()) return;
    const value = key.value.trim();
    key.value = "";                                       // never kept in the page
    save({ api_key: value });
  } });
  const test = el("button.button.small", { text: t("Test the connection"), disabled: !row.connected, onclick: async () => {
    result.textContent = t("Testing...");
    try {
      const answer = await client.request(`${BASE}/${row.name}/test`, { method: "POST" });
      result.textContent = answer.ok ? t("Connected: {models} models in {ms} ms", { models: answer.models, ms: answer.ms }) : answer.error;
    } catch (error) { result.textContent = error.message; }
  } });
  const remove = el("button.button.small.danger", { text: t("Remove the key"), disabled: !row.key_source || row.key_source === "env", onclick: async () => {
    if (!await confirmDialog(t("Remove the key"), t("The {name} key stored on this computer is removed. Continue?", { name: row.label }), t("Remove"), true)) return;
    try { await client.request(`${BASE}/${row.name}/key`, { method: "DELETE" }); redraw({ ...row, key_source: null }); } catch (error) { showToast(error.message, { error: true }); }
  } });
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [el("label.checkbox-row", {}, [connected, el("strong", { text: row.label })]),
      el("span.badge.leaves", { text: t("leaves this computer") })]),
    el("p.muted", { text: t("Chats with its models are sent to {name}; used only when you pick one of them for a chat.", { name: row.label }) }),
    el("p.muted", { text: row.key_source ? t("Key: {where}", { where: t(SOURCES[row.key_source] || row.key_source) }) : t("Key: none") }),
    el("div.row", {}, [key, keyButton, remove,
      el("a", { href: row.keys_page, target: "_blank", rel: "noopener noreferrer", text: t("Get a key") })]),
    el("div.row", {}, [test]), result,
    row.error ? el("p.error-box", { text: row.error }) : null,
    row.models.length ? el("details", {}, [el("summary", { text: t("{count} models", { count: row.models.length }) }),
      el("ul", {}, row.models.map((name) => el("li", { text: name })))]) : null,
  ]);
}

/** Renders the section into `box` (a <details>). */
export async function renderRemoteProviders(box, client) {
  await loadPageCatalog("model_sources");
  const body = el("div");
  box.append(body);
  let rows;
  try { rows = await client.request(BASE); } catch (error) { body.append(el("p.error-box", { text: error.message })); return; }
  const draw = () => {
    body.replaceChildren();
    body.append(el("p.muted", { text: t("Off by default. Each connection is yours only: never the automatic router, never other accounts or users from the network, and a person uses one only if you assign it. Confidential chats ask before anything is sent.") }));
    rows.forEach((row, index) => body.append(providerCard(row, client, (updated) => { rows[index] = updated; draw(); })));
  };
  draw();
}
