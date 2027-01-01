/**
 * The engine of the chat's model (engine selector, engines.selector), as the browser's model menu offers it
 * (interface/js/components/model_engine_choice.js): a quick pick with "Automatic" and the engines that serve the SAME
 * weights of the model (Ollama, llama.cpp, colibrì, Strata; vLLM only for its own models); an engine that reads another
 * file of the model (a twin, a Strata pack the owner declared) is marked so, with what differs. It is the user's own
 * choice, the one Settings > Models and engines shows (GET / PUT /api/models/{model}/engine).
 *
 * The model menu of the panel offers it (and "/engine") only when GET /api/config says engine_selector.
 */

"use strict";

const vscode = require("vscode");

const modelPath = (model) => `/api/models/${encodeURIComponent(model)}/engine`;

/** engines.selector is on (GET /api/config); an older engine or an error: off. */
async function engineSelectorOn(client) {
  try {
    return Boolean(((await client.request("/api/config")) || {}).engine_selector);
  } catch (_) {
    return false;
  }
}

/**
 * The quick pick's items (pure): Automatic (with the engine it uses today), then each engine that can serve these
 * weights; the chosen one stays listed when it cannot any more. [] = nothing to choose (one engine only, or off).
 */
function engineItems(state, t) {
  if (!state || !state.selector) return [];
  const all = Array.isArray(state.options) ? state.options : [];
  const available = all.filter((option) => option.available);
  if (available.length < 2 && state.preference === "auto") return [];
  const today = all.find((option) => option.engine === state.today);
  const mark = (value) => (value === state.preference ? "● " : "  ");
  return [
    { label: `${mark("auto")}${today ? t("Automatic ({engine})", { engine: today.label }) : t("Automatic")}`, engine: "auto",
      detail: t("CarlEgid picks the engine") },
    ...all.filter((option) => option.available || option.engine === state.preference).map((option) => ({
      label: `${mark(option.engine)}${option.label}`, engine: option.engine, available: Boolean(option.available),
      description: !option.available ? t("not available") : option.other_file ? t("another file of the model")
        : option.running === false ? t("started when needed") : "",
      detail: option.reason || option.other_file || undefined,
      otherFile: Boolean(option.available && option.other_file),
    })),
  ];
}

/** The quick pick for `model`: the choice is saved for this user; the next message uses it. */
async function chooseEngine(app, model) {
  const t = app.t;
  if (!model || model === "auto") {
    vscode.window.showInformationMessage(t("Choose a model first: with Automatic, CarlEgid picks the model and its engine"));
    return undefined;
  }
  let state;
  try {
    state = await app.client.request(modelPath(model));
  } catch (error) {
    vscode.window.showErrorMessage(String((error && error.message) || error));
    return undefined;
  }
  const items = engineItems(state, t);
  if (!items.length) {
    vscode.window.showInformationMessage(state && state.selector ? t("Only one engine can run {model}", { model })
      : t("The engine selector is off (Settings > Models and engines)"));
    return undefined;
  }
  const otherFile = items.some((item) => item.otherFile);
  const choice = await vscode.window.showQuickPick(items, { title: t("Engine of {model}", { model }),
    placeHolder: otherFile ? t("The program that runs this model. One marked as another file of the model gives different answers, not only a different speed")
      : t("The program that runs this model: the same weights, so the same answers; speed and memory differ") });
  if (!choice || choice.engine === state.preference) return undefined;
  if (choice.available === false) {
    vscode.window.showWarningMessage(choice.detail || t("not available"));
    return undefined;
  }
  try {
    const saved = await app.client.request(modelPath(model), { method: "PUT", body: { engine: choice.engine } });
    vscode.window.showInformationMessage(t("Engine of {model}: {engine}", { model, engine: choice.label.trim() }));
    return saved;
  } catch (error) {
    vscode.window.showErrorMessage(String((error && error.message) || error));
    return undefined;
  }
}

module.exports = { chooseEngine, engineItems, engineSelectorOn };
