/**
 * One card per local GGUF model of the llama.cpp switches (llamacpp.local_models.<name>): GPU layers (automatic or a
 * number), context, the speculative draft, the default LoRA adapter and the vision projector (the files found beside
 * its GGUF; nothing is downloaded). Each field shows its saved value and whether it waits for a restart.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { autoNumber, choice, row } from "./llamacpp_switches_controls.js";

function base(path) {
  return String(path || "").split("/").pop();
}

/** state: the page's answer; edit(name, key, value): records a change of the model. */
export function modelCard(model, state, edit) {
  const values = model.values || {};
  const pending = new Set(model.pending || []);
  const set = (key) => (value) => edit(model.name, key, value);
  const running = model.running
    ? t("running, {layers} layers on the GPU", { layers: model.gpu_layers ?? "?" })
    : model.readable ? t("not running") : t("GGUF not readable: {path}", { path: model.gguf });

  const drafts = [["none", t("none")], ...(state.draft_types || []).map((kind) => [kind.value, kind.value,
    Boolean(kind.supported && model.draft_path)])];
  const draftHint = model.draft_path ? t("Draft file: {file}", { file: base(model.draft_path) })
    : t("No draft file in llamacpp.local_models.{name}.draft.path", { name: model.name });
  const adapters = [["", t("none (the base model)")], ...(model.adapters || []).map((key) => [key, key])];
  const projectors = [["", t("none (text only)")], ...(model.projectors || []).map((path) => [path, base(path)])];
  const vision = state.vision_supported === false ? t("This llama-server has no {flag} option", { flag: "--mmproj" }) : "";

  return el("div.memory-item.llamacpp-model", {}, [
    el("div.memory-item-header", {}, [el("strong", { text: model.name }), el("span.muted", { text: running })]),
    el("div.form-row", { style: "flex-wrap:wrap;gap:12px" }, [
      row(t("Layers on the GPU"), autoNumber(values.n_gpu_layers, { min: 0, max: 999 }, set("n_gpu_layers")),
        { hint: t("automatic = planned from the free VRAM"), pending: pending.has("n_gpu_layers") }),
      row(t("Context (tokens)"), autoNumber(values.context === 0 ? "auto" : values.context, { min: 512, max: 10000000, step: 512 },
        (value) => edit(model.name, "context", value === "auto" ? 0 : value)),
        { hint: t("automatic = the default context of llama.cpp in CarlEgid"), pending: pending.has("context") }),
      row(t("Speculative draft"), choice(values.draft_type, drafts, set("draft_type"), state.draft_supported === false
        ? t("This llama-server has no {flag} option", { flag: "--model-draft" }) : ""),
        { hint: draftHint, pending: pending.has("draft_type") }),
      row(t("Default adapter"), choice(values.default_adapter, adapters, set("default_adapter"),
        state.adapters_supported === false ? t("This llama-server has no {flag} option", { flag: "--lora" }) : ""),
        { hint: t("The model's own name answers with it; <name>-base without any"), pending: pending.has("default_adapter") }),
      row(t("Vision projector"), choice(values.mmproj, projectors, set("mmproj"), vision),
        { hint: model.projectors?.length ? t("Projector files found beside the GGUF") : t("No projector file beside the GGUF"),
          pending: pending.has("mmproj") }),
    ]),
  ]);
}
