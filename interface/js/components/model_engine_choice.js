// @ts-check
/**
 * The engine of the chosen model, in the model menu of the chat bar (engine selector E3b, engines.selector,
 * engine/llm/engines/): "Automatic" or one of the engines that serve the SAME weights (Ollama, llama.cpp, colibrì,
 * Strata; vLLM only for its own models). An engine that reads another file of the model (a twin, a Strata pack the
 * owner declared) is marked so, its title saying what differs. It is the per-user choice Settings > Models and
 * engines shows too (GET / PUT /api/models/{model}/engine).
 *
 * model_selector.js imports this module on demand, only when /api/config says engine_selector, and asks the
 * engine when the menu opens. Nothing is shown for "Auto" (the router), for a model of a remote provider, or when
 * only one engine can serve the model.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

/** @typedef {import("../types/api").ModelEngine} ModelEngine */
/** @typedef {{ value: string, label: string, title: string, disabled: boolean }} EngineChoiceRow */

const SELECTOR_SOURCES = ["ollama", "llamacpp", "remote"];

/** A model the selector knows: Ollama, a local GGUF, a colibrì / vLLM / Strata server of this computer (never a
 * provider). */
export function selectable(model) {
  return Boolean(model) && SELECTOR_SOURCES.includes(model.source) && (model.source !== "remote" || Boolean(model.stays_local));
}

/**
 * The rows of the menu: Automatic (with the engine it uses today), then the engines that can serve these weights;
 * the chosen engine stays listed (disabled) when it cannot any more. [] = no choice to offer.
 * @param {ModelEngine | undefined} state
 * @returns {EngineChoiceRow[]}
 */
export function engineChoices(state) {
  if (!state?.selector) return [];
  const all = state.options || [];
  const available = all.filter((option) => option.available);
  if (available.length < 2 && state.preference === "auto") return [];
  const today = all.find((option) => option.engine === state.today);
  const label = (option) => (!option.available ? t("{engine} (not available)", { engine: option.label })
    : option.other_file ? t("{engine} (another file of the model)", { engine: option.label })
      : option.running === false ? t("{engine} (started when needed)", { engine: option.label }) : option.label);
  return [
    { value: "auto", label: today ? t("Automatic ({engine})", { engine: today.label }) : t("Automatic"), title: "", disabled: false },
    ...all.filter((option) => option.available || option.engine === state.preference).map((option) => ({
      value: option.engine, label: label(option), title: option.reason || option.other_file || "",
      disabled: !option.available })),
  ];
}

const path = (name) => `/api/models/${encodeURIComponent(name)}/engine`;

export class EngineChoice {
  /**
   * @param {{ request: Function }} client
   * @param {() => void} redraw   draws the menu again (when it is open)
   */
  constructor(client, redraw) {
    this.client = client;
    this.redraw = redraw;
    /** @type {Map<string, ModelEngine>} */
    this.states = new Map();        // model -> its engine and options, as last read
  }

  /** The menu opened on `name`: its engine and options read again (the servers may have started or stopped). */
  async load(name) {
    const model = (appState.get("models") || []).find((item) => item.name === name);
    if (!selectable(model)) return;
    try {
      this.states.set(name, await this.client.request(path(name)));
      this.redraw();
    } catch {
      /* an older engine, a model that left: no engine choice */
    }
  }

  /**
   * The menu's "Engine" section for the chosen model ([] when there is nothing to choose).
   * @param {string} name
   * @returns {HTMLElement[]}
   */
  section(name) {
    const state = this.states.get(name);
    const choices = engineChoices(state);
    if (!choices.length) return [];
    const otherFile = (state.options || []).some((option) => option.available && option.other_file);
    const select = /** @type {HTMLSelectElement} */ (el("select.profile-select", {
      title: otherFile ? t("Engine: the program that runs this model. One marked as another file of the model gives different answers, not only a different speed")
        : t("Engine: the program that runs this model. The same weights, so the same answers; speed and memory differ") },
    choices.map((choice) => el("option", { value: choice.value, text: choice.label, title: choice.title || null,
      disabled: choice.disabled, selected: choice.value === state.preference }))));
    select.addEventListener("change", () => this.choose(name, select, state));
    return [
      el("div.dropdown-section-title", { text: t("Engine") }),
      el("div.model-option", {}, [
        el("div.model-option-main", {}, [
          el("div.model-option-name", { text: name }),
          el("div.model-option-meta", { text: t("Your choice for this model, also in Settings > Models and engines") }),
        ]),
        select,
      ]),
    ];
  }

  /**
   * @param {string} name
   * @param {HTMLSelectElement} select
   * @param {ModelEngine} previous   the state the menu showed
   */
  async choose(name, select, previous) {
    const engine = select.value;
    const shown = engine === "auto" ? t("Automatic") : previous.options.find((option) => option.engine === engine)?.label || engine;
    select.disabled = true;
    try {
      this.states.set(name, await this.client.request(path(name), { method: "PUT", body: { engine } }));
      showToast(t("Engine of {model}: {engine}", { model: name, engine: shown }));
      this.redraw();
    } catch (error) {
      select.value = previous.preference;
      showToast(error.message, { error: true });
    } finally {
      select.disabled = false;
    }
  }
}
