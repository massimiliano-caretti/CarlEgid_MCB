/**
 * The sampling fields of a behaviour profile's editor (Settings > Profiles): temperature, top-p and top-k.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const SAMPLING_FIELDS = {
  temperature: { label: mark("Temperature"), step: "0.05", min: "0", max: "2" },
  top_p: { label: mark("Top-p"), step: "0.05", min: "0", max: "1" },
  top_k: { label: mark("Top-k"), step: "1", min: "0", max: "200", title: mark("Only the k most likely words are sampled (0 = no cut; empty = the model's own)") },
};

/**
 * The sampling inputs of a behaviour profile (Settings > Profiles): temperature, top-p, top-k (UNS-13
 * added top-k). An empty field is not sent, so the model's own value applies (the engine keeps only allowed keys).
 * {inputs: {key: input}, labels: [label elements], read(): {key: number}} for the given keys, from saved options.
 */
export function samplingFields(options, keys = ["temperature", "top_p", "top_k"]) {
  const inputs = {};
  const labels = keys.map((key) => {
    const spec = SAMPLING_FIELDS[key];
    inputs[key] = el("input", { type: "number", step: spec.step, min: spec.min, max: spec.max, value: options?.[key] ?? "",
      name: key, ...(spec.title ? { title: t(spec.title) } : {}) });
    return el("label.form-field", {}, [t(spec.label), inputs[key]]);
  });
  const read = () => {
    const out = {};
    for (const [key, input] of Object.entries(inputs)) {
      if (input.value !== "") out[key] = key === "top_k" ? Math.round(Number(input.value)) : Number(input.value);
    }
    return out;
  };
  return { inputs, labels, read };
}
