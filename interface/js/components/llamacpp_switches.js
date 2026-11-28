/**
 * Settings > llama.cpp > llama.cpp switches (UNS-17), the owner's only: mmap, mlock, the prompt cache in RAM, context
 * checkpoints, the slot kept across a server restart, vision and each local model's own fields, in place of
 * hand-written llamacpp.extra_args (still passed, last). Loaded with its translations (i18n/pages/llamacpp) the first
 * time the section opens: nothing at start-up, no polling.
 *
 *   GET /api/llamacpp/switches              the switches, this llama-server's options, the local models
 *   PUT /api/llamacpp/switches              only the changed values: written to settings.local.yaml (backup first)
 *   POST|DELETE /api/system/restart-when-idle   the restart that waits until nobody chats or sleeps
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { autoNumber, choice, missingReason, row, toggle } from "./llamacpp_switches_controls.js";
import { modelCard } from "./llamacpp_switches_models.js";

const BASE = "/api/llamacpp/switches";
const RESTART = "/api/system/restart-when-idle";
const LABELS = {
  mmap: mark("Read the model file (mmap)"),
  mlock: mark("Keep the model in RAM (mlock)"),
  cache_ram_mb: mark("Prompt cache in RAM"),
  ctx_checkpoints: mark("Context checkpoints per slot"),
  save_slot_on_restart: mark("Keep the prompt cache when the server restarts larger"),
  vision: mark("Vision: load each local model's projector"),
  mmproj_offload: mark("Projector on the GPU"),
};
const HINTS = {
  mmap: mark("Mapped: fast start and shared pages; off: read into memory; direct I/O: past the page cache."),
  mlock: mark("Never swapped out: steadier speed when RAM is short, but that RAM stays taken."),
  cache_ram_mb: mark("Earlier prompts kept in RAM and reused by the next requests (MiB)."),
  ctx_checkpoints: mark("Saved states inside a long prompt, so an edited turn is not read again from the start."),
  save_slot_on_restart: mark("CarlEgid saves the slot before the restart and restores it after (no cold re-read)."),
  vision: mark("Off: no projector is loaded, its VRAM stays free and images are left out."),
  mmproj_offload: mark("Off: the projector runs on the CPU and its VRAM goes to the model's layers."),
};
const MMAP = [["auto", mark("automatic")], ["on", mark("mapped")], ["off", mark("read into memory")],
  ["direct", mark("direct I/O")]];
const CACHE = [["auto", mark("llama.cpp default")], [0, mark("off")], [-1, mark("no limit")], ["size", mark("size")]];
const RESTART_STATES = {
  waiting: mark("Waiting: CarlEgid restarts as soon as nobody chats or sleeps."),
  restarting: mark("Restarting..."),
  done: mark("Restarted."),
  gave_up: mark("Not restarted: somebody was still chatting or sleeping after 12 hours."),
  cancelled: mark("Restart cancelled."),
  not_running: mark("Not restarted: CarlEgid was not running."),
};

/** The cache size: a choice (default, off, no limit, size) and the MiB beside it. */
function cacheControl(value, onChange, reason) {
  const kind = value === "auto" || value === 0 || value === -1 ? value : "size";
  const size = el("input", { type: "number", min: "1", max: "1048576", step: "256", style: "width:9em", title: t("MiB") });
  size.value = String(kind === "size" ? value : 8192);
  size.hidden = kind !== "size";
  size.addEventListener("change", () => {
    const mib = Number.parseInt(size.value, 10);
    if (Number.isFinite(mib) && mib >= 1) onChange(mib);
  });
  if (reason) { size.disabled = true; size.setAttribute("disabled", ""); }
  const select = choice(kind, CACHE.map(([key, label]) => [key, t(label)]), (picked) => {
    size.hidden = picked !== "size";
    onChange(picked === "size" ? Number.parseInt(size.value, 10) || 8192 : picked);
  }, reason);
  return el("span.form-row", { style: "align-items:center;gap:8px" }, [select, size]);
}

function switchControl(entry, onChange) {
  const reason = missingReason(entry);
  if (entry.key === "mmap") {
    const listed = new Set(entry.values || ["auto"]);
    return choice(entry.value, MMAP.map(([key, label]) => [key, t(label), listed.has(key)]), onChange, reason);
  }
  if (entry.key === "cache_ram_mb") return cacheControl(entry.value, onChange, reason);
  if (entry.key === "ctx_checkpoints") return autoNumber(entry.value, { min: 0, max: 1024 }, onChange, reason);
  return toggle(entry.value, onChange, reason);
}

function restartBlock(client, restart, area) {
  const state = restart?.state || "";
  const reasons = (restart?.waiting_for || []).join("; ");
  const text = RESTART_STATES[state] ? t(RESTART_STATES[state]) + (state === "waiting" && reasons ? ` (${reasons})` : "") : "";
  const ask = async (method) => {
    try {
      const answer = await client.request(RESTART, { method });
      area.replaceChildren(restartBlock(client, answer, area));
      if (method === "POST") showToast(t("CarlEgid will restart when nobody chats or sleeps; this page reconnects by itself."));
    } catch (error) { showToast(error.message, { error: true }); }
  };
  return el("div.form-row", { style: "align-items:center;gap:8px;flex-wrap:wrap" }, [
    el("button.button", { text: t("Restart when nobody chats or sleeps"), onclick: () => ask("POST") }),
    state === "waiting" ? el("button.button.small", { text: t("Cancel the restart"), onclick: () => ask("DELETE") }) : null,
    text ? el("span.muted", { text }) : null,
  ]);
}

function render(container, client, state) {
  clear(container);
  const changes = { switches: {}, models: {} };
  const pending = new Set(state.pending || []);
  const editModel = (name, key, value) => { (changes.models[name] ||= {})[key] = value; };
  const restartArea = el("div");
  restartArea.append(restartBlock(client, state.restart, restartArea));

  const save = async () => {
    if (!Object.keys(changes.switches).length && !Object.keys(changes.models).length) {
      showToast(t("Nothing changed"));
      return;
    }
    try {
      const answer = await client.request(BASE, { method: "PUT", body: changes });
      render(container, client, answer);
      showToast(answer.backup ? t("Saved; the old file is kept in {path}. A restart applies the changes.", { path: answer.backup })
        : t("Saved. A restart applies the changes."));
    } catch (error) { showToast(error.message, { error: true }); }
  };

  container.append(...[
    el("p.muted", { text: state.binary ? t("llama-server {version}: {path}", { version: state.version || "", path: state.binary })
      : t("llama-server was not found: every switch is kept and used once it is installed.") }),
    el("p.muted", { text: t("Each switch is passed only when this llama-server lists its option. Saved in {file}; a restart applies them.", { file: state.settings_file || "settings.local.yaml" }) }),
    el("div.llamacpp-switch-list", {}, (state.switches || []).map((entry) => row(t(LABELS[entry.key] || entry.key),
      switchControl(entry, (value) => { changes.switches[entry.key] = value; }),
      { hint: HINTS[entry.key] ? t(HINTS[entry.key]) : "", reason: missingReason(entry), pending: pending.has(entry.key) }))),
    el("p.muted", { text: (state.added || []).length ? t("Options the saved switches add: {options}", { options: state.added.join(" ") })
      : t("The saved switches add no option: the command line stays as it was.") }),
    (state.extra_args || []).length ? el("p.muted", { text: t("Hand-written llamacpp.extra_args, still passed last: {args}", { args: state.extra_args.join(" ") }) }) : null,
    (state.overlap || []).length ? el("p.error-box", { text: t("llamacpp.extra_args also sets {options}: its value wins.", { options: state.overlap.join(" ") }) }) : null,
    ...(state.local_models || []).map((model) => modelCard(model, state, editModel)),
    el("div.form-row", { style: "gap:8px;margin-top:8px" }, [el("button.button.primary", { text: t("Save"), onclick: save })]),
    restartArea,
  ].filter(Boolean));                                  // append(null) would show "null"
}

/** Fills `container` (the opened section): the page's translations first, then the engine's answer. */
export async function renderLlamaCppSwitches(container, client) {
  await loadPageCatalog("llamacpp");
  const body = el("div.llamacpp-switches-body", {}, [el("p.muted", { text: t("Checking...") })]);
  container.append(body);
  try {
    render(body, client, await client.request(BASE));
  } catch (error) {
    clear(body);
    body.append(el("p.error-box", { text: error.message }));
  }
}
