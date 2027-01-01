// @ts-check
/**
 * Settings > Setup check (EV-10, the owner's only): one card made from what CarlEgid already measures on this computer
 * (the GPU and RAM, Ollama and its models, the model guide's fit, Ollama tuning, the disk, llama.cpp, the WEB button)
 * with a recommendation per subject and its reason in plain words, the measured figures cited
 * (engine/maintenance/setup_advice.py). The things to do come first; what is fine folds into one line.
 *
 *   - "Apply" is the only way a value is written, and only a setting you could change by hand; a value you set
 *     yourself is never overwritten: it shows as "your choice". A command (ollama pull ...) is shown to copy and run
 *     yourself: nothing is downloaded from here, no GPU job starts, no model is used.
 *   - "Skip" folds the card into one line (nothing is read while it is skipped); "Reset" takes back what the card
 *     wrote and shows it again; "Check again" reads the facts anew.
 * Loaded with its translations (i18n/pages/setup_check) and its stylesheet (css/setup_check.css) when Settings opens.
 *
 *   GET  /api/system/setup-check[?refresh=true]     the facts and the rows
 *   POST /api/system/setup-check/apply  {id}        a row's value written
 *   POST /api/system/setup-check/skip   {skip}      folded (true) or shown again (false)
 *   POST /api/system/setup-check/reset              what the card wrote taken back
 *
 *  renderSetupCheck(place, client)   fills `place` (mounted by health_settings.js for the owner)
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { formatTime } from "../utils/dates.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/system/setup-check";
const STYLE_ID = "setup-check-style";
const ORDER = ["suggest", "unknown", "yours", "info", "applied", "ok"];
const STATE_WORD = { suggest: mark("to do"), unknown: mark("unknown"), yours: mark("your choice"), info: mark("good to know"),
  applied: mark("applied"), ok: mark("OK") };
const STATE_ICON = { suggest: "→", unknown: "?", yours: "★", info: "i", applied: "✓", ok: "✓" };
const TITLES = { ollama: mark("Ollama"), chat_model: mark("Chat model"), coding_model: mark("Coding model"),
  embedding_model: mark("Documents and memory model"), ollama_tuning: mark("Ollama tuning"),
  keep_alive: mark("Memory after a reply"), hardware: mark("Graphics card"), calibration: mark("Engine comparison"),
  offline: mark("Internet"), disk: mark("Disk space") };
const FIT = { gpu: mark("whole on the GPU"), split: mark("split between GPU and CPU"), cpu: mark("on the CPU") };
const MODEL_ROWS = new Set(["chat_model", "coding_model"]);

/** @param {number | null | undefined} mb */
const gb = (mb) => (mb == null ? "?" : (Number(mb) / 1024).toFixed(1));

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/setup_check.css" }));
}

/** @param {string} state */
const pill = (state) => el("span.setup-pill", { "data-state": state }, [
  el("span", { "aria-hidden": "true", text: STATE_ICON[state] || "?" }), el("span", { text: t(STATE_WORD[state] || STATE_WORD.unknown) })]);

/** What a model row found, then what to do. @param {any} row */
function modelText(row) {
  const p = row.params || {};
  const found = {
    fits: () => t("{model} is installed and runs here {fit}.", { model: p.model, fit: t(FIT[p.fit] || FIT.cpu) }),
    fit_unknown: () => t("{model} is installed; how well it fits is unknown (the model guide does not list it).", { model: p.model }),
    not_installed: () => t("{model} is not installed.", { model: p.model }),
    too_big: () => (p.size_mb ? t("{model} does not fit in this computer's memory: {size} GB of weights, {budget} GB for the models.",
      { model: p.model, size: gb(p.size_mb), budget: gb(p.budget_mb) }) : t("{model} does not fit in this computer's memory.", { model: p.model })),
    short_context: () => t("On this computer {model} reads only {context} tokens in time; this use needs {needed}.",
      { model: p.model, context: p.context ?? "?", needed: p.needed ?? "?" }),
    ollama_down: () => t("Unknown: Ollama does not answer, so the installed models cannot be read."),
  }[row.reason];
  const parts = [found ? found() : ""];
  if (row.value) parts.push(t("{model} is installed and runs well here: you can use it now.", { model: row.value }));
  return parts.filter(Boolean).join(" ");
}

/** The reason in words, with the measured figures. @param {any} row */
function explain(row) {
  const p = row.params || {};
  if (MODEL_ROWS.has(row.id)) return modelText(row);
  switch (`${row.id}:${row.reason}`) {
    case "ollama:answers": return t("Ollama answers: {count} models installed.", { count: p.count ?? 0 });
    case "ollama:not_answering": return t("Ollama does not answer at {url}: start it, then check again.", { url: p.url || "?" });
    case "embedding_model:installed": return t("{model} is installed.", { model: p.model });
    case "embedding_model:server": return t("Served by your own embedding server.");
    case "embedding_model:not_installed": return t("{model} is not installed: document search and memory need it. It is never changed from here (a new one re-indexes every document).", { model: p.model });
    case "ollama_tuning:tuned": return t("On: the 8-bit context cache holds about twice the context in the same memory.");
    case "ollama_tuning:not_tuned": return t("Off: with the 8-bit context cache and flash attention the same memory holds about twice the context. The command detects how Ollama is installed and applies them.");
    case "keep_alive:enough_ram": return t("{ram} GB of RAM: a model can stay loaded for {keep} after a reply.", { ram: p.ram_gb, keep: p.keep_alive });
    case "keep_alive:short": return t("Kept for {keep} after a reply: right for {ram} GB of RAM.", { ram: p.ram_gb, keep: p.keep_alive });
    case "keep_alive:low_ram": return t("This computer has {ram} GB of RAM: a model kept loaded for {keep} after a reply holds memory the other programs need. 5 minutes frees it sooner; the next message loads it again.", { ram: p.ram_gb, keep: p.keep_alive });
    case "hardware:gpu": return t("{name}: {vram} GB of video memory.", { name: p.name, vram: p.vram_gb });
    case "hardware:cpu_only": return t("No NVIDIA GPU detected: the models run on the CPU. Answers are slower and the context is kept to what the CPU reads in {seconds} s; smaller models answer sooner.", { seconds: p.seconds });
    case "calibration:measured": return t("Ollama and llama.cpp were measured on this computer: Auto uses the faster one.");
    case "calibration:optional": return t("llama.cpp is here too. Optional: the engine selector (Settings > Models) can measure which engine is faster here, with a short benchmark on the GPU while it is free. Nothing runs until you turn it on.");
    case "calibration:not_measured": return t("The engine selector is on, but this computer is not measured yet: the measure runs while the GPU is free.");
    case "offline:web_blocked": return t("The WEB button is red: the downloads below need the Internet. Unblock it to run them, or copy the models from another computer.");
    case "disk:enough": return t("{free} GB free of {total} GB.", { free: p.free_gb ?? "?", total: p.total_gb ?? "?" });
    case "disk:low": return t("Only {free} GB free of {total} GB where the data is kept: free some space before downloading models.", { free: p.free_gb ?? "?", total: p.total_gb ?? "?" });
    default: return t("Unknown: this could not be read.");
  }
}

/** The copy-and-run command. @param {any} row @param {boolean} offline */
function commandBox(row, offline) {
  if (!row.command) return null;
  const model = row.params?.download;
  const lead = !model ? "" : row.value ? t("Or download {model}:", { model }) : t("Download {model}:", { model });
  return el("div.setup-command", {}, [
    lead ? el("span.setup-command-lead", { text: lead }) : null,
    el("code", { text: row.command }),
    el("button.button.small", { text: t("Copy"), onclick: () => { copyToClipboard(row.command); showToast(t("Copied")); } }),
    row.internet && offline ? el("span.setup-badge", { text: t("needs the Internet") }) : null]);
}

/** @param {any} row @param {any} card @param {(action: () => Promise<any>) => void} act @param {any} client */
function rowView(row, card, act, client) {
  const offline = Boolean(card.facts?.web_blocked);
  const yours = row.state === "yours" ? el("p.setup-yours", { text: t("Your choice ({value}), kept as it is.", { value: String(row.current ?? "") }) }) : null;
  const apply = row.value != null && row.state === "suggest"
    ? el("button.button.primary.small", { text: t("Apply {value}", { value: String(row.value) }),
      onclick: () => act(() => client.request(`${BASE}/apply`, { method: "POST", body: { id: row.id } })) }) : null;
  return el("li.setup-row", { "data-state": row.state, "data-id": row.id }, [
    el("div.setup-row-head", {}, [pill(row.state), el("strong", { text: t(TITLES[row.id] || row.id) })]),
    yours, el("p.setup-text", { text: explain(row) }),
    apply || row.restart ? el("div.setup-actions", {}, [apply,
      row.restart ? el("span.muted", { text: t("Applies at the next start.") }) : null]) : null,
    commandBox(row, offline)]);
}

/** The facts in one line of chips. @param {any} facts */
function factsStrip(facts) {
  const gpu = facts.gpu || {};
  const chips = [
    gpu.available === true ? `${(gpu.names || [])[0] || "GPU"} · ${gb(gpu.total_mb)} GB`
      : gpu.available === false ? t("No NVIDIA GPU") : t("GPU unknown"),
    facts.ram?.total_mb ? t("RAM {gb} GB", { gb: gb(facts.ram.total_mb) }) : t("RAM unknown"),
    facts.cpus ? t("{count} CPUs", { count: facts.cpus }) : null,
    facts.ollama?.reachable === true ? t("Ollama: {count} models", { count: (facts.ollama.installed || []).length })
      : t("Ollama does not answer"),
    facts.web_blocked ? t("WEB red") : null,
  ].filter(Boolean);
  return el("ul.setup-facts", { "aria-label": t("This computer") }, chips.map((text) => el("li", { text: String(text) })));
}

/** @param {any} card @param {any} client @param {(action: () => Promise<any>) => void} act @param {() => void} refresh */
function cardView(card, client, act, refresh) {
  if (card.skipped) {
    return el("div.setup-skipped", {}, [el("span.muted", { text: t("Skipped: nothing was changed.") }),
      el("button.button.small", { text: t("Show the setup check"), onclick: () => act(() => client.request(`${BASE}/skip`, { method: "POST", body: { skip: false } })) })]);
  }
  const rows = [...(card.rows || [])].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
  const open = rows.filter((row) => row.state !== "ok" && row.state !== "applied");
  const fine = rows.filter((row) => row.state === "ok" || row.state === "applied");
  const todo = (card.counts || {}).suggest || 0;
  const reset = async () => {
    const yes = await confirmDialog(t("Reset the setup check"), t("The values the setup check wrote go back to the defaults and its recommendations are shown again. The values you set yourself stay."), t("Reset"));
    if (yes) act(() => client.request(`${BASE}/reset`, { method: "POST" }));
  };
  return el("div.setup-card", {}, [
    factsStrip(card.facts || {}),
    el("p.setup-summary", { role: "status", text: todo ? t("{count} things to do", { count: todo }) : t("Nothing to do: this computer is set up well.") }),
    open.length ? el("ul.setup-rows", { "aria-label": t("Recommendations") }, open.map((row) => rowView(row, card, act, client))) : null,
    fine.length ? el("details.setup-fine", {}, [el("summary", { text: t("Fine as it is ({count})", { count: fine.length }) }),
      el("ul.setup-rows", {}, fine.map((row) => rowView(row, card, act, client)))]) : null,
    el("div.setup-footer", {}, [
      el("span.muted", { text: t("Read {when}. Nothing is downloaded, no GPU job, no model used.", { when: formatTime(new Date(Number(card.facts?.read_at || 0) * 1000).toISOString()) }) }),
      el("div.setup-buttons", {}, [el("button.button.small", { text: t("Check again"), onclick: refresh }),
        card.applied ? el("button.button.small", { text: t("Reset"), onclick: reset }) : null,
        el("button.button.small", { text: t("Skip"), onclick: () => act(() => client.request(`${BASE}/skip`, { method: "POST", body: { skip: true } })) })])])]);
}

/** @param {HTMLElement} place @param {any} client */
export function renderSetupCheck(place, client) {
  loadStyle();
  const section = el("div", { "aria-busy": "true" });
  place.append(el("h3", { text: t("Setup check") }),
    el("p.muted", { text: t("What this computer has, read now, and what would make CarlEgid work better on it. Nothing changes without your click.") }), section);
  /** @param {any} card */
  const draw = (card) => {
    section.replaceChildren(cardView(card, client, act, () => load(`${BASE}?refresh=true`)));
    if (card.written) showToast(card.restart ? t("Written: {setting}. It applies at the next start.", { setting: card.written }) : t("Written: {setting}", { setting: card.written }));
  };
  /** @param {string} path */
  const load = (path) => {
    section.setAttribute("aria-busy", "true");
    loadPageCatalog("setup_check").then(() => client.request(path)).then(draw)
      .catch((/** @type {any} */ error) => section.replaceChildren(el("p.error-box", { text: error.message })))
      .finally(() => section.removeAttribute("aria-busy"));
  };
  /** An action's answer is the card again; a refused one (409: no longer open) is said, then the card is read anew.
   * @param {() => Promise<any>} action */
  const act = (action) => {
    section.setAttribute("aria-busy", "true");
    action().then(draw).catch((/** @type {any} */ error) => { showToast(error.message, { error: true }); load(BASE); })
      .finally(() => section.removeAttribute("aria-busy"));
  };
  load(BASE);
  return place;
}
