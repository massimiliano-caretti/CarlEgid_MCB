/**
 * Live steering scale in the top bar, shown only when the selected model is a steered one
 * (engine/llm/activation_steering). Like ds4's /steer F: the new value applies from the next token of the
 * answer being written, and to the next answers. Double click = back to the default scale.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const MIN = -3;
const MAX = 3;

export class SteeringSlider {
  constructor(client, modelSelector) {
    this.client = client;
    this.modelSelector = modelSelector;
    this.model = null;
    this.timer = null;
    this.value = el("span", { style: "min-width:3.2em;text-align:right;font-variant-numeric:tabular-nums" });
    this.input = el("input", { type: "range", min: String(MIN), max: String(MAX), step: "0.05", style: "width:110px",
      title: t("Steering scale: negative amplifies the direction, positive removes it (double click: default)") });
    this.root = el("div.steering-slider", { hidden: true, style: "display:flex;align-items:center;gap:6px;margin-left:8px;font-size:13px" },
      [el("span", { text: t("Steer") }), this.input, this.value]);
    this.input.addEventListener("input", () => { this.showValue(); this.schedule(); });
    this.input.addEventListener("dblclick", () => this.send({ reset: true }));
    document.getElementById("model-selector")?.after(this.root);
    appState.on("models", () => this.update());
    appState.on("preferences", () => this.update());
  }

  showValue() {
    this.value.textContent = Number(this.input.value).toFixed(2);
  }

  async update() {
    const name = this.modelSelector.currentModelName();
    const model = appState.get("models").find((m) => m.name === name);
    if (!model || model.source !== "steered") {
      this.root.hidden = true;
      this.model = null;
      return;
    }
    if (this.model === name) return;
    this.model = name;
    try {
      const scales = await this.client.request(`/api/steering/scale?model=${encodeURIComponent(name)}`);
      if (this.model !== name) return;           // another model was chosen meanwhile: its own answer decides
      this.root.hidden = !scales.steered;
      this.input.value = String(scales.ffn);
      this.showValue();
    } catch (_) {
      if (this.model === name) this.root.hidden = true;
    }
  }

  schedule() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.send({ ffn: Number(this.input.value) }), 150);
  }

  async send(body) {
    if (!this.model) return;
    try {
      const scales = await this.client.request("/api/steering/scale", { method: "POST", body: { model: this.model, ...body } });
      this.input.value = String(scales.ffn);
      this.showValue();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }
}
