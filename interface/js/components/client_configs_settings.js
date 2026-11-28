/**
 * Settings > Integrations > Coding clients (owner): "copy configuration" for Cline, Continue, OpenCode, Codex CLI,
 * Aider, Claude Code-compatible clients and Zed / JetBrains (through `carlegid acp`), with the engine URL, the API
 * key and the chosen model filled in, plus "Test connection" (the engine asks its own /v1/models as a client would).
 * The key stays masked unless the owner presses "Show the key". Data: /api/system/client-configs (owner only).
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export async function renderClientConfigs(body, client) {
  const section = el("div");
  body.append(el("h4", { text: t("Coding clients") }),
    el("p.muted", { text: t("Use CarlEgid from other coding tools: choose the model (\"carlegid\" = the full CarlEgid agent with its tools, or a local model that uses the client's own tools), copy the configuration into the file shown.") }),
    section);
  let models = [];
  try { models = (await client.models()).map((model) => model.name); } catch (_) { models = []; }
  const model = el("select", {}, ["carlegid", ...models].map((name) => el("option", { value: name, text: name })));
  const result = el("p.muted");
  const list = el("div");
  let reveal = false;

  const render = async () => {
    clear(list);
    let report;
    try {
      const params = new URLSearchParams({ model: model.value });
      if (reveal) params.set("reveal", "true");
      report = await client.request(`/api/system/client-configs?${params}`);
    } catch (error) {
      list.append(el("p.error-box", { text: error.message }));
      return;
    }
    list.append(el("p.muted", { text: report.key_set
      ? t("API key: {key}", { key: report.revealed ? t("shown below") : report.key_masked })
      : t("No API key is set: only clients on this computer are accepted (integrations.openai_api.api_key).") }));
    if (report.key_set) {
      list.append(el("button.button.small", { text: reveal ? t("Hide the key") : t("Show the key"),
        onclick: () => { reveal = !reveal; render(); } }));
    }
    if (report.tls_self_signed) list.append(el("p.muted", { text: t("The engine uses a self-signed HTTPS certificate: some clients need it trusted or an option to accept it.") }));
    if (!report.acp.installed) list.append(el("p.muted", { text: t("Zed and JetBrains start CarlEgid with the command shown; scripts/install/install_cli.sh installs a shorter `carlegid` command.") }));
    for (const item of report.clients) {
      list.append(el("details", { style: "margin:6px 0" }, [
        el("summary", {}, [el("strong", { text: item.name }), ` · ${item.file}`]),
        el("pre", { text: item.text, style: "user-select:all;white-space:pre-wrap;word-break:break-all;font-size:0.85em" }),
        el("button.button.small", { text: t("Copy configuration"), onclick: async () => {
          await copyToClipboard(item.text);
          showToast(report.revealed || !report.key_set ? t("Configuration copied") : t("Configuration copied (the key is masked: press Show the key to copy it)"));
        } }),
      ]));
    }
  };

  const test = async () => {
    result.textContent = t("Checking...");
    try {
      const outcome = await client.request("/api/system/client-configs/test", { method: "POST", body: { model: model.value } });
      result.textContent = outcome.ok
        ? t("Connection ok: {url} answers, the key is accepted and {model} is listed ({ms} ms)", { url: outcome.url, model: outcome.model, ms: outcome.elapsed_ms })
        : t("Connection failed ({status}): {detail}", { status: outcome.status, detail: outcome.detail });
      result.style.color = outcome.ok ? "var(--accent)" : "var(--danger)";
    } catch (error) {
      result.textContent = error.message;
      result.style.color = "var(--danger)";
    }
  };

  model.addEventListener("change", () => { result.textContent = ""; render(); });
  section.append(
    el("div.form-row", { style: "align-items:flex-end;gap:8px" }, [
      el("label.form-field", {}, [t("Model"), model]),
      el("button.button", { text: t("Test connection"), onclick: test }),
    ]),
    result,
    list,
  );
  await render();
}
