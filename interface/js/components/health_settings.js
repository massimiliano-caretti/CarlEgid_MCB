/**
 * Settings > Health (owner): the deterministic checks of `carlegid doctor` (engine, Ollama, models, GPU/VRAM,
 * sandbox, ports, disk, language servers, MCP connectors, the open project's toolchains / tests / linters / git),
 * the support bundle with the secrets redacted, the model guide, and the operations view: models loaded, GPU,
 * users, turns running and queued, jobs, automations, MCP connectors, backups, recent errors; and "Free idle memory
 * now" (POST /api/system/release, I217 M4 b): what is loaded but not in use goes, what runs stays.
 * No model is used by any of it. Data: /api/system/doctor, /api/system/doctor/bundle, /api/system/operations.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { formatTime } from "../utils/dates.js";
import { clear, el } from "../utils/dom.js";
import { openModelGuide } from "./model_guide.js";

const STATUS = {
  ok: { symbol: "✔", color: "var(--accent)", label: mark("ok") },
  warn: { symbol: "!", color: "var(--warning)", label: mark("warning") },
  fail: { symbol: "✖", color: "var(--danger)", label: mark("failure") },
  info: { symbol: "·", color: "var(--text-muted)", label: mark("information") },
};
const GROUP_LABELS = { system: mark("System"), coding: mark("Coding"), connectors: mark("Connectors") };
// The engine's releasable components (engine/app/release.py), by the names it sends
const RELEASABLE = {
  "Python kernels": mark("Python kernels"), "Terminals": mark("Terminals"), "Julia sessions": mark("Julia sessions"),
  "Browser sessions": mark("Browser sessions"), "Accurate speech model": mark("Accurate speech model"),
  "Cloned-voice worker": mark("Cloned-voice worker"), "ComfyUI memory": mark("ComfyUI memory"),
  "Ollama models": mark("Ollama models"),
};

/** "Freed: Python kernels (2), Ollama models (qwen3.5:4b)", or that nothing was idle. */
function releasedText(rows) {
  const freed = rows.filter((row) => (Array.isArray(row.freed) ? row.freed.length : Number(row.freed) > 0));
  if (!freed.length) return t("Nothing to free: what is loaded is in use or already free");
  return t("Freed: {items}", { items: freed.map((row) => `${t(RELEASABLE[row.name] || row.name)} (${
    Array.isArray(row.freed) ? row.freed.join(", ") : row.freed})`).join(", ") });
}

function checkRow(row) {
  const status = STATUS[row.status] || STATUS.info;
  const title = tEngine(row.title, row.title_key, row.title_params);
  const detail = tEngine(row.detail, row.detail_key, row.detail_params);
  return el("div", { style: "display:flex;gap:8px;align-items:flex-start;padding:3px 0" }, [
    el("span", { text: status.symbol, title: t(status.label), style: `color:${status.color};font-weight:700;min-width:1em` }),
    el("div", {}, [
      el("span", {}, [el("strong", { text: title }), detail ? `: ${detail}` : ""]),
      row.hint && (row.status === "warn" || row.status === "fail")
        ? el("div", {}, [el("code", { text: row.hint, style: "user-select:all;word-break:break-all" })]) : null,
    ]),
  ]);
}

function list(items, render, empty) {
  return items && items.length ? el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, items.map((item) => el("li", { text: render(item) })))
    : el("p.muted", { text: empty });
}

function operationsView(view) {
  const turns = view.turns || {};
  const gpu = view.gpu || {};
  return el("div", {}, [
    el("h4", { text: t("Models loaded") }),
    list(view.models, (m) => t("{name}: {vram} MB on the GPU ({gpu}% GPU), context {context}",
      { name: m.name, vram: m.vram_mb || 0, gpu: m.gpu_percent ?? 100, context: m.context || "-" }), t("No model loaded")),
    el("p", { text: gpu.available ? t("GPU: {used} of {total} MB in use", { used: gpu.used_mb, total: gpu.total_mb }) : t("No GPU detected") }),
    el("p", { text: t("Turns: {running} running, {queued} waiting (at most {max} together)",
      { running: turns.running || 0, queued: turns.queued || 0, max: turns.max_parallel || 0 }) }),
    el("h4", { text: t("Users") }),
    list(view.users, (u) => `${u.display_name || u.username} (${u.role})${u.last_seen ? ` · ${formatTime(u.last_seen)}` : ""}`,
      t("Only the owner (no accounts)")),
    el("h4", { text: t("Jobs") }),
    list(view.jobs, (j) => `${j.title} (${j.kind}) · ${j.elapsed_s} s`, t("Nothing running")),
    el("h4", { text: t("Automations") }),
    list(view.automations, (a) => `${a.title} · ${a.enabled ? t("on") : t("off")}${a.next_run_at ? ` · ${t("next: {when}", { when: formatTime(a.next_run_at) })}` : ""}${a.last_status ? ` · ${a.last_status}` : ""}`,
      t("No automations")),
    el("h4", { text: t("MCP connectors") }),
    list(view.mcp, (c) => `${c.name}: ${t(c.status)}${c.error ? ` (${c.error})` : ""} · ${t("{count} tools", { count: (c.tools || []).length })}`,
      t("None configured")),
    el("h4", { text: t("Backups") }),
    el("p", { text: view.backups?.count
      ? t("{count} backups, the latest of {when}", { count: view.backups.count, when: view.backups.latest[0]?.created_at ? formatTime(view.backups.latest[0].created_at) : "" })
      : t("No backup yet") }),
    el("h4", { text: t("Recent errors") }),
    view.recent_errors?.length
      ? el("pre", { text: view.recent_errors.join("\n"), style: "max-height:200px;overflow:auto;font-size:0.85em;white-space:pre-wrap" })
      : el("p.muted", { text: t("No recent errors in the engine log") }),
  ]);
}

/** The Health section; runNow: the checks start at once ("/doctor"), otherwise only on request. */
export function renderHealthSettings(body, client, { runNow = false } = {}) {
  const checks = el("div");
  const operations = el("div");
  const project = el("input", { type: "text", placeholder: t("Project folder (optional: default the most recent one)"), style: "width:100%" });
  const download = (path) => window.open(client.withToken(client.url(path)), "_blank");

  const runChecks = async (mcp = false) => {
    clear(checks);
    checks.append(el("p.muted", { text: mcp ? t("Test-starting the connectors...") : t("Checking...") }));
    const params = new URLSearchParams();
    if (project.value.trim()) params.set("project", project.value.trim());
    let report;
    try {
      // The connector test starts programs: a POST (the engine refuses it as a GET, which a foreign page could send)
      report = mcp
        ? await client.request("/api/system/doctor", { method: "POST", body: { project: project.value.trim() || null, mcp: true } })
        : await client.request(`/api/system/doctor${params.toString() ? `?${params}` : ""}`);
    } catch (error) {
      clear(checks);
      checks.append(el("p.error-box", { text: error.message }));
      return;
    }
    clear(checks);
    let group = null;
    for (const row of report.checks) {
      if (row.group !== group) {
        group = row.group;
        checks.append(el("h4", { text: t(GROUP_LABELS[group] || group) }));
      }
      checks.append(checkRow(row));
    }
    const counts = report.counts || {};
    checks.append(el("p.muted", { text: t("{ok} ok, {warn} warnings, {fail} failures · no model was used · {ms} ms",
      { ok: counts.ok || 0, warn: counts.warn || 0, fail: counts.fail || 0, ms: report.elapsed_ms }) }));
  };

  const released = el("p.muted");
  const freeMemory = async () => {
    released.textContent = t("Checking...");
    try {
      released.textContent = releasedText((await client.request("/api/system/release", { method: "POST" })).released || []);
    } catch (error) {
      released.textContent = error.message;
    }
  };

  const loadOperations = async () => {
    clear(operations);
    operations.append(el("p.muted", { text: t("Checking...") }));
    try {
      const view = await client.request("/api/system/operations");
      operations.replaceChildren(operationsView(view));
    } catch (error) {
      operations.replaceChildren(el("p.error-box", { text: error.message }));
    }
  };

  body.append(
    el("h3", { text: t("Health") }),
    el("p.muted", { text: t("Deterministic checks of this installation (the same as `carlegid doctor` in a terminal): nothing is changed and no model is used.") }),
    el("div.form-row", {}, [el("label.form-field", { style: "flex:1" }, [t("Project"), project])]),
    el("div.form-row", { style: "gap:8px;flex-wrap:wrap" }, [
      el("button.button", { text: t("Run the checks"), onclick: () => runChecks(false) }),
      el("button.button", { text: t("Also test the MCP connectors"), title: t("Starts a test instance of every connector (slower)"), onclick: () => runChecks(true) }),
      el("button.button", { text: t("Support bundle"), title: t("Checks, operations and settings with every secret redacted: attach it to a bug report"),
        onclick: () => download(`/api/system/doctor/bundle${project.value.trim() ? `?project=${encodeURIComponent(project.value.trim())}` : ""}`) }),
      el("button.button", { text: t("Model guide"), onclick: () => openModelGuide(client) }),
    ]),
    checks,
    el("h3", { text: t("Operations") }),
    el("button.button", { text: t("Show the operations view"), onclick: loadOperations }),
    operations,
    el("h4", { text: t("Memory") }),
    el("p.muted", { text: t("Frees what is loaded but not in use: Python kernels, terminals, browsers, the speech and voice models, ComfyUI and Ollama's models. Nothing that is running is touched; a chat loads again what it needs.") }),
    el("button.button", { text: t("Free idle memory now"), onclick: freeMemory }),
    released,
  );
  // Nothing runs when Settings opens: the checks read the disk, git and the language servers, only on request
  if (runNow) runChecks(false);
}
