// @ts-check
/**
 * Settings > Models > llama.cpp, each local model: its drafter (speculative decoding: a draft file, its own MTP head
 * or n-grams), why this build does not use it, and the drafter rule (INF-6): the gain measured on this computer per
 * kind of request and whether the drafter is on for it (on only where it is at least llamacpp.draft_min_gain faster).
 * Read only, from GET /api/llamacpp local_models[].drafter (engine/llm/backends/llamacpp/speculation_kind.py
 * drafter_status, engine/llm/speeds/drafter_gain.py view); its texts from the llamacpp page catalog.
 */

import { currentLocale, mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";

const KIND_LABELS = {            // engine/llm/speeds/drafter_gain.py KINDS, in the order they are shown
  chat: mark("chat and free text"),
  code: mark("code"),
  edit: mark("code edit"),
  quote: mark("quoting a long context"),
};

/** @param {number} share */
const percent = (share) => `${share >= 0 ? "+" : "−"}${Math.abs(share * 100).toFixed(1)}%`;

/**
 * Why the configured drafter is not used (engine/llm/backends/llamacpp/local_models.py draft_plan reasons).
 * @param {Record<string, any>} drafter
 */
function notUsed(drafter) {
  switch (drafter.reason) {
    case "not_listed": return t("This llama-server has no {flag} option", { flag: `--spec-type ${drafter.draft}` });
    case "no_model_draft": return t("This llama-server has no {flag} option", { flag: "--model-draft" });
    case "not_readable": return t("Drafter file not readable: {path}", { path: drafter.file || "?" });
    case "parallel": return t("Not used: an MTP head needs one slot (llamacpp.parallel: 1)");
    case "no_head": return t("Not used: the GGUF has no MTP head");
    default: return "";
  }
}

/**
 * The measure: its date and threshold, then one line per kind (gain, on / off).
 * @param {Record<string, any>} drafter
 * @param {number} threshold
 */
function measured(drafter, threshold) {
  if (drafter.error) return [el("p.muted", { text: t("Last measure failed: {error}", { error: drafter.error }) })];
  if (!drafter.measured_at) return [el("p.muted", { text: t("Not measured on this computer yet: on as configured") })];
  const date = new Date(drafter.measured_at * 1000).toLocaleString(currentLocale());
  const lines = [el("p.muted", { text: t("Measured {date}: on only where it is at least {percent} faster",
    { date, percent: `${Math.round(threshold * 100)}%` }) })];
  const kinds = Object.keys(KIND_LABELS).map((kind) => {
    const cell = drafter.kinds?.[kind];
    const value = cell && cell.gain !== null && cell.gain !== undefined
      ? `${percent(cell.gain)}, ${cell.on ? t("on") : t("off")}` : t("not measured");
    return el("li", { text: `${t(KIND_LABELS[kind])}: ${value}` });
  });
  lines.push(el("ul.muted", { style: "margin:2px 0 4px 18px" }, kinds));
  /** @param {string} text */
  const note = (text) => lines.push(el("p.muted", { text }));
  if (drafter.loaded === false) note(t("Below the threshold for every kind: not loaded"));
  if (drafter.stale) note(t("Measured with another drafter or build: measured again when the GPU is free"));
  return lines;
}

/**
 * The drafter of one local model (nothing when it has none).
 * @param {HTMLElement} target
 * @param {string[]} names                                  the model's name and aliases
 * @param {Record<string, any> | null | undefined} drafter  local_models[].drafter
 * @param {Record<string, any> | null | undefined} rules     GET /api/llamacpp "drafters"
 */
export async function renderLlamaCppDrafter(target, names, drafter, rules) {
  if (!drafter || (!drafter.draft && !drafter.measured_at)) return;
  await loadPageCatalog("llamacpp");
  const name = [drafter.draft, drafter.file ? drafter.file.split("/").pop() : ""].filter(Boolean).join(", ");
  const why = notUsed(drafter);
  const parts = [el("p.muted", { text: t("Drafter: {draft}", { draft: name || drafter.mode || "?" }) })];
  if (why) parts.push(el("p.muted", { text: why }));
  else if (rules?.rule === false) {
    parts.push(el("p.muted", { text: t("Drafter rule off (llamacpp.draft_rule): on as configured") }));
  } else parts.push(...measured(drafter, Number(rules?.min_gain ?? 0.1)));
  const running = rules?.running;
  if (running && names.includes(running.model) && running.kind && running.mode) {
    const kind = KIND_LABELS[running.kind] ? t(KIND_LABELS[running.kind]) : running.kind;
    parts.push(el("p.muted", { text: t("Running now with {mode}, started for {kind}", { mode: running.mode, kind }) }));
  }
  target.append(...parts);
}
