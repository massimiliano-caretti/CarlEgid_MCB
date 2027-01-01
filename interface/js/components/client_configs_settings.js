/**
 * Settings > Integrations > Coding clients (owner): "copy configuration" for Cline, Continue, OpenCode, Codex CLI,
 * Aider, Claude Code-compatible clients and Zed / JetBrains (through `carlegid acp`), with the engine URL, the API
 * key and the chosen model filled in, plus "Test connection" (the engine asks its own /v1/models as a client would).
 * The key stays masked unless the owner presses "Show the key". Data: /api/system/client-configs (owner only).
 *
 * "Check this client" (STR-3): the model list, one short prompt and one tool call sent the way that client sends
 * them (POST /api/system/client-configs/check, engine/integrations/client_check.py): the verdict first, then each
 * step with its state, words and latency; the client's summary line keeps the last verdict. It runs the model, so
 * only on this click. The same check in a terminal: `carlegid connect <client> --check`.
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { checkRow, loadCheckStyle, stateBadge, verdictLine } from "./check_states.js";
import { showToast } from "./toast.js";

const STATE_WORDS = { ok: () => t("Ready"), watch: () => t("Watch"), bad: () => t("Not working"),
  skipped: () => t("Skipped") };
const STEP_TITLES = { models: () => t("Model list"), prompt: () => t("A short prompt"), tool: () => t("A tool call"),
  launcher: () => t("Launcher") };

/** The words of one step of the check. @param {any} step @param {string} model */
function stepDetail(step, model) {
  const detail = step.detail || "";
  const words = {
    listed: () => t("{model} is listed and the key is accepted.", { model }),
    not_listed: () => t("{model} is not in the model list.", { model }),
    key_refused: () => t("The API key was refused."),
    unreachable: () => t("The engine did not answer: {detail}", { detail }),
    error: () => t("Error: {detail}", { detail }),
    answered: () => t("Answered: “{text}”", { text: step.text || "" }),
    empty: () => t("Answered with no text (stopped by {reason}): a thinking model may need more tokens.",
      { reason: detail || "?" }),
    well_formed: () => t("{tool}({arguments}) came back well formed.",
      { tool: step.tool, arguments: JSON.stringify(step.arguments) }),
    malformed: () => t("The tool call came back malformed: {detail}", { detail }),
    no_call: () => t("The model answered with text instead of calling the tool: it may not support tools."),
    cut: () => t("The answer stopped before the tool call (the check's token limit)."),
    agent: () => t(
      "The CarlEgid agent runs its own tools: this client's tools are not called back. Choose a local model for the client's agent features."),
    skipped: () => t("Not tried: the step before failed."),
    found: () => t("The editor starts: {command}", { command: detail }),
    not_installed: () => t(
      "The editor starts: {command} (scripts/install/install_cli.sh installs a shorter carlegid command).",
      { command: detail }),
  };
  return (words[step.code] || (() => detail))();
}

/**
 * The check of one client, its verdict first.
 * @param {any} client @param {any} item @param {string} model @param {HTMLElement} box @param {HTMLElement} badge
 */
async function checkClient(client, item, model, box, badge) {
  await loadCheckStyle();
  const checking = t("Checking {client}: the model list, one short prompt and one tool call, as it sends them…",
    { client: item.name });
  box.replaceChildren(el("p.muted", { role: "status", text: checking }));
  let report;
  try {
    report = await client.request("/api/system/client-configs/check",
      { method: "POST", body: { client: item.id, model } });
  } catch (error) {
    box.replaceChildren(el("p.error-box", { role: "alert", text: error.message }));
    return;
  }
  const names = { client: item.name, model: report.model };
  const sentences = {
    ok: t("{client} works with {model}: it answers and its tool calls come back well formed.", names),
    watch: t("{client} reaches {model}, with a point to look at below.", names),
    bad: t("{client} cannot use {model} yet: see the first failed step below.", names),
  };
  const state = report.state in sentences ? report.state : "watch";
  badge.replaceChildren(stateBadge(state, STATE_WORDS[state]()));
  box.replaceChildren(verdictLine(state, STATE_WORDS[state](), sentences[state]),
    el("ol.check-list", { "aria-label": t("Steps of the check") },
      report.steps.map((/** @type {any} */ step) => checkRow({
        state: step.state === "skipped" ? "off" : step.state, word: (STATE_WORDS[step.state] || STATE_WORDS.watch)(),
        title: (STEP_TITLES[step.step] || (() => step.step))(),
        figure: step.latency_ms != null ? `${step.latency_ms} ms` : "",
        detail: stepDetail(step, report.model),
      }))));
}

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
      const badge = el("span", { style: "margin-left:8px" });
      const checked = el("div");
      list.append(el("details", { style: "margin:6px 0" }, [
        el("summary", {}, [el("strong", { text: item.name }), ` · ${item.file}`, badge]),
        el("pre", { text: item.text, style: "user-select:all;white-space:pre-wrap;word-break:break-all;font-size:0.85em" }),
        el("div.form-row", { style: "gap:8px" }, [
          el("button.button.small", { type: "button", text: t("Copy configuration"), onclick: async () => {
            await copyToClipboard(item.text);
            showToast(report.revealed || !report.key_set ? t("Configuration copied")
              : t("Configuration copied (the key is masked: press Show the key to copy it)"));
          } }),
          el("button.button.small", { type: "button", text: t("Check this client"),
            onclick: () => checkClient(client, item, model.value, checked, badge) }),
        ]),
        checked,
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
