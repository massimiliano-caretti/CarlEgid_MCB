/**
 * The "Model" pill of the chat bar (engine/llm/residency/ollama_power.py, /api/ollama/power), on the side opposite the
 * microphone, where the ON / OFF switch was. Bordered like the WEB / Agents-W pills, no led
 * (no dot in front of "Model"):
 * GREY when no model is loaded (model off, or Ollama stopped), GREEN (--carlegid-ring) when a model is loaded and
 * while a turn uses it. The function is the old switch's: a click on the green pill unloads every model (and stops
 * Ollama when allowed), a click on the grey one starts it and loads the chat's model (or the default one). Owner only:
 * the engine refuses network users, and the pill is then hidden.
 *
 * Kept in step with the memory clock (memory_clock.js): its state is read again when a turn ends, when the clock sees
 * the chat's model loaded / unloaded differently ("carlegid:model-memory"), and after every load / unload it asks the
 * clock to read its own again ("carlegid:model-power").
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { MODEL_MEMORY_EVENT, MODEL_POWER_EVENT, MODEL_PREPARE_EVENT } from "./model_events.js";
import { showToast } from "./toast.js";
import { setModelLoaded } from "./persona_face.js";

const POLL_MS = 60_000;
const AFTER_TURN_MS = 1500;                    // the end of a turn: the engine has sent its last requests

/**
 * {on, lines} of the pill: on = a model loaded or in use; lines = the tooltip (model and state, then what a click
 * does). state: the engine's /api/ollama/power answer; inUse: a turn runs; changing: a load / unload is under way;
 * model: the chat's model (loaded by a click on the grey pill).
 */
export function modelPillParts(state, { inUse = false, changing = false, model = "" } = {}) {
  const loaded = (state?.loaded || []).filter(Boolean).join(", ");
  const on = Boolean(state?.on) || (inUse && Boolean(state));
  const lines = [];
  if (!on) lines.push(t("Model off: no model loaded"));
  else if (inUse) lines.push(t("Model in use: {models}", { models: loaded || model || "?" }));
  else lines.push(t("Model active: {models}", { models: loaded || "?" }));
  if (changing) lines.push(t("Loading or unloading the model…"));
  else if (on) lines.push(t("Click to unload it and free the memory"));
  else lines.push(model ? t("Click to load {model}", { model }) : t("Click to load the model"));
  return { on, lines };
}

export class ModelPill {
  /** @param {{ client: any, currentModel: () => string }} options */
  constructor({ client, currentModel }) {
    this.client = client;
    this.currentModel = currentModel;
    this.state = null;
    this.on = false;
    this.busy = false;
    this.preparing = false;                  // the model just chosen is loading (model_prepare.js)
    this.clockLoaded = undefined;
    // Only the classic power icon (evening): grey when no model is loaded, green when active
    this.element = el("button.model-pill.off", { type: "button", hidden: true }, [icon(LUCIDE.power)]);
    this.element.addEventListener("click", () => this.toggle());
    appState.on("busy", (busy) => {
      this.render();
      if (!busy) setTimeout(() => this.refresh(), AFTER_TURN_MS);
    });
    document.addEventListener?.(MODEL_MEMORY_EVENT, (event) => this.onClock(event.detail));
    document.addEventListener?.(MODEL_PREPARE_EVENT, ({ detail }) => {
      this.preparing = Boolean(detail?.active);
      this.render();
      if (!this.preparing && !this.busy) this.refresh();
    });
    this.refresh();
    setInterval(() => { if (!document.hidden && !this.busy) this.refresh(); }, POLL_MS);
  }

  render(state = this.state) {
    this.state = state;
    if (!state) return;
    const inUse = Boolean(appState.get("busy"));
    const parts = modelPillParts(state, { inUse, changing: this.busy || this.preparing, model: this.currentModel?.() || "" });
    this.on = parts.on;
    this.element.hidden = false;
    this.element.classList.toggle("on", this.on);
    this.element.classList.toggle("off", !this.on);
    this.element.classList.toggle("in-use", this.on && inUse);
    this.element.classList.toggle("busy", this.busy || this.preparing);
    this.element.title = parts.lines.join("\n");
    this.element.setAttribute("aria-pressed", String(this.on));
    this.element.setAttribute("aria-label", `${t("Model")}: ${parts.lines.join(". ")}`);
    // The models loaded now, for the model selector (it names the one in use when the choice is Auto: owner's rule,
    // 2026-11-28: the name of the model being loaded is always shown)
    const loaded = (state.loaded || []).filter(Boolean);
    if (loaded.join("|") !== (appState.get("loadedModels") || []).join("|")) appState.set({ loadedModels: loaded });
    setModelLoaded(this.on);                 // only the pill greys: the other buttons and the voice face keep their colours
  }

  async refresh() {
    try {
      this.render(await this.client.request("/api/ollama/power"));
    } catch {
      this.element.hidden = true;            // network user or engine unreachable
      setModelLoaded(null);
    }
  }

  /** The memory clock saw the chat's model loaded / unloaded: a change the pill does not show is read again. */
  onClock(detail) {
    const loaded = detail?.loaded;
    if (typeof loaded !== "boolean" || loaded === this.clockLoaded) return;
    this.clockLoaded = loaded;
    if (!this.busy && this.state && loaded !== Boolean(this.state.on)) this.refresh();
  }

  async toggle() {
    if (this.busy || !this.state) return;
    const turnOn = !this.on;
    this.busy = true;
    this.render();
    try {
      const answer = await this.client.request("/api/ollama/power", { method: "POST",
        body: { on: turnOn, model: turnOn ? (this.currentModel() || "") : "" } });
      this.busy = false;
      this.render(answer);
      if (turnOn) {
        showToast(answer.loaded_model ? t("Model loaded: {name}", { name: answer.loaded_model })
          : (answer.note || t("Ollama did not start")), answer.loaded_model ? {} : { error: true });
      } else {
        showToast(answer.note || t("Models unloaded and memory freed"), answer.note ? { error: !answer.unloaded?.length } : {});
      }
    } catch (error) {
      this.busy = false;
      showToast(error.message, { error: true });
      this.refresh();
    }
    document.dispatchEvent?.(new CustomEvent(MODEL_POWER_EVENT, { detail: { on: this.on } }));
  }
}
