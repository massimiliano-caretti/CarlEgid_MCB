/**
 * Settings > Health (owner): the deterministic checks of `carlegid doctor` (engine, Ollama, models, GPU/VRAM,
 * sandbox, ports, disk, language servers, MCP connectors, the open project's toolchains / tests / linters / git),
 * the common blockers (GPU busy, permissions denied, update blocked: engine/maintenance/doctor_blockers.py), the
 * support bundle with the secrets redacted (shown in full before it is saved: nothing is downloaded unread), the model
 * guide, and the operations view: models loaded, GPU, users, turns running and queued, jobs, automations, MCP
 * connectors, backups, recent errors; and "Free idle memory
 * now" (POST /api/system/release, I217 M4 b): what is loaded but not in use goes, what runs stays.
 * Every check also shows how far its evidence goes (F163 / E006: off, configured, executed, checked, verified, not
 * checked), with the legend of the levels present: the report's `level` and `evidence_levels`
 * (engine/maintenance/doctor_evidence.py).
 * No model is used by any of it. Data: /api/system/doctor, /api/system/doctor/bundle, /api/system/operations.
 * Settings mounts the Setup check above it (setupCheck: true, components/setup_check.js, EV-10), loaded lazily.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { formatTime } from "../utils/dates.js";
import { clear, downloadBlob, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { openModelGuide } from "./model_guide.js";

const STATUS = {
  ok: { symbol: "✔", color: "var(--accent)", label: mark("ok") },
  warn: { symbol: "!", color: "var(--warning)", label: mark("warning") },
  fail: { symbol: "✖", color: "var(--danger)", label: mark("failure") },
  info: { symbol: "·", color: "var(--text-muted)", label: mark("information") },
};
const GROUP_LABELS = { system: mark("System"), blockers: mark("Common blockers"), coding: mark("Coding"), connectors: mark("Connectors") };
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

/** The report's levels by name: { verified: { label, meaning } }, translated (engine/maintenance/doctor_evidence.py). */
function evidenceLevels(report) {
  return new Map((report.evidence_levels || []).map((row) => [row.level, {
    label: tEngine(row.label, row.label_key, row.label_params),
    meaning: tEngine(row.meaning, row.meaning_key, row.meaning_params),
  }]));
}

/** A check's evidence level as a small tag, its meaning on hover. */
function levelTag(level, levels) {
  if (!level) return null;
  const known = levels.get(level);
  return el("span.muted", { text: known?.label || level, title: known ? `${known.label}: ${known.meaning}` : "",
    "data-evidence-level": level,
    style: "font-size:0.85em;border:1px solid var(--border);border-radius:4px;padding:0 4px;margin-left:6px;white-space:nowrap" });
}

/** How many checks are at each level, then what each level present means. */
function evidenceLegend(report, levels) {
  const counts = Object.entries(report.levels || {}).filter(([, count]) => count > 0);
  if (!counts.length) return null;
  const label = (level) => levels.get(level)?.label || level;
  return el("div", { "data-evidence-legend": "" }, [
    el("h4", { text: t("Evidence levels") }),
    el("p.muted", { text: t("How far each check's evidence goes: {levels}",
      { levels: counts.map(([level, count]) => `${label(level)} ${count}`).join(", ") }) }),
    el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, counts.filter(([level]) => levels.has(level)).map(([level]) =>
      el("li", {}, [el("strong", { text: label(level) }), `: ${levels.get(level).meaning}`]))),
  ]);
}

function checkRow(row, levels = new Map()) {
  const status = STATUS[row.status] || STATUS.info;
  const title = tEngine(row.title, row.title_key, row.title_params);
  const detail = tEngine(row.detail, row.detail_key, row.detail_params);
  return el("div", { style: "display:flex;gap:8px;align-items:flex-start;padding:3px 0" }, [
    el("span", { text: status.symbol, title: t(status.label), style: `color:${status.color};font-weight:700;min-width:1em` }),
    el("div", {}, [
      el("span", {}, [el("strong", { text: title }), detail ? `: ${detail}` : "", levelTag(row.level, levels)]),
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

/** What a support bundle holds, in a few lines (the whole JSON follows it in the preview). */
function bundleSummary(bundle) {
  const counts = bundle.doctor?.counts || {};
  const operations = bundle.operations || {};
  const platform = bundle.platform || {};
  const rows = [
    t("Made on {when}", { when: bundle.generated_at ? formatTime(bundle.generated_at) : "-" }),
    t("Computer: {system} {release} ({machine}), Python {python}, {cpus} processors", {
      system: platform.system || "?", release: platform.release || "", machine: platform.machine || "?",
      python: platform.python || "?", cpus: platform.cpus || "?" }),
    t("Checks: {ok} ok, {warn} warnings, {fail} failures", { ok: counts.ok || 0, warn: counts.warn || 0, fail: counts.fail || 0 }),
    t("Operations: {models} models loaded, {jobs} jobs, {automations} automations, {errors} recent lines of the engine log",
      { models: (operations.models || []).length, jobs: (operations.jobs || []).length,
        automations: (operations.automations || []).length, errors: (operations.recent_errors || []).length }),
    t("Users: roles only, no names ({count})", { count: (operations.users || []).length }),
    t("Settings: {count} sections, the value of every secret-looking key replaced with [redacted]",
      { count: Object.keys(bundle.settings || {}).length }),
    t("Secrets found by the scanner and masked: {count}", { count: bundle.secrets_masked || 0 }),
  ];
  return el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, rows.map((text) => el("li", { text })));
}

/**
 * The support bundle shown before it is saved (launch report point 5): a summary, then the whole redacted JSON;
 * "Download" saves exactly what is shown (no second request), "Cancel" saves nothing.
 */
async function previewBundle(client, path) {
  const { body, footer, close } = openDialog({ title: t("Support bundle"), wide: true });
  const save = el("button.button.primary", { text: t("Download"), disabled: true });
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), save);
  body.append(el("p.muted", { text: t("Checking...") }));
  let bundle;
  try {
    bundle = await client.request(path);
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.message }));
    return;
  }
  const text = `${JSON.stringify(bundle, null, 2)}\n`;
  const stamp = String(bundle.generated_at || "").slice(0, 19).replace(/[:-]/g, "");
  body.replaceChildren(
    el("p", { text: t("Read what the bundle holds before you share it: nothing leaves this computer until you send the file yourself.") }),
    bundleSummary(bundle),
    el("pre", { text, style: "max-height:50vh;overflow:auto;font-size:0.8em;white-space:pre-wrap;word-break:break-all" }),
  );
  save.disabled = false;
  save.addEventListener("click", () => {
    downloadBlob(new Blob([text], { type: "application/json" }), `carlegid-support-${stamp}.json`);
    close();
  });
}

/** The Health section; runNow: the checks start at once ("/doctor"), otherwise only on request. */
export function renderHealthSettings(body, client, { runNow = false, setupCheck = false } = {}) {
  if (setupCheck) {                                // EV-10: the Setup check card, loaded when Settings opens
    const place = body.appendChild(el("div.setup-check-settings"));
    import("./setup_check.js").then((m) => m.renderSetupCheck(place, client)).catch(() => place.remove());
  }
  const checks = el("div");
  const operations = el("div");
  const project = el("input", { type: "text", placeholder: t("Project folder (optional: default the most recent one)"), style: "width:100%" });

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
    // one heading per group, in the order the groups first appear (a later row of an earlier group joins it)
    const groups = new Map();
    const levels = evidenceLevels(report);
    for (const row of report.checks) groups.set(row.group, [...(groups.get(row.group) || []), row]);
    for (const [group, rows] of groups) {
      checks.append(el("h4", { text: t(GROUP_LABELS[group] || group) }));
      for (const row of rows) checks.append(checkRow(row, levels));
    }
    const counts = report.counts || {};
    checks.append(el("p.muted", { text: t("{ok} ok, {warn} warnings, {fail} failures · no model was used · {ms} ms",
      { ok: counts.ok || 0, warn: counts.warn || 0, fail: counts.fail || 0, ms: report.elapsed_ms }) }));
    const legend = evidenceLegend(report, levels);
    if (legend) checks.append(legend);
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
        onclick: () => previewBundle(client, `/api/system/doctor/bundle${project.value.trim() ? `?project=${encodeURIComponent(project.value.trim())}` : ""}`) }),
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
