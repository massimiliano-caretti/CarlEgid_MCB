/**
 * The controls of the llama.cpp switches (llamacpp_switches.js): a toggle, a choice, an "automatic or a number" field,
 * each disabled with its reason when this llama-server has no option for it, and the "applies after a restart" mark.
 * Every control reports its value through onChange(value); nothing is sent from here.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** Why a switch cannot be used with this build ("" = it can). */
export function missingReason(entry) {
  return entry && entry.supported === false ? t("This llama-server has no {flag} option", { flag: entry.flag || "?" }) : "";
}

export function pendingMark(pending) {
  return pending ? el("span.muted", { text: ` · ${t("applies after a restart")}` }) : null;
}

function disable(node, reason) {
  if (reason) { node.disabled = true; node.setAttribute("disabled", ""); node.setAttribute("title", reason); }
  return node;
}

/** A row: the label, the control, the hint, the reason it is disabled and the pending mark. */
export function row(label, control, { hint = "", reason = "", pending = false } = {}) {
  return el("div.form-field.llamacpp-switch", {}, [
    el("label", {}, [el("span", { text: label }), pendingMark(pending)]),
    control,
    hint ? el("p.muted", { text: hint }) : null,
    reason ? el("p.muted", { text: reason }) : null,
  ]);
}

export function toggle(value, onChange, reason = "") {
  const input = el("input", { type: "checkbox" });
  input.checked = Boolean(value);
  input.addEventListener("change", () => onChange(Boolean(input.checked)));
  return disable(input, reason);
}

/** options: [[value, label, enabled?], ...]; a saved value missing from them is kept as an option (never hidden). */
export function choice(value, options, onChange, reason = "") {
  const list = options.some(([option]) => option === value) ? options : [...options, [value, String(value), true]];
  const select = el("select", {}, list.map(([option, label, enabled = true]) => {
    const node = el("option", { value: String(option), text: label });
    if (option === value) { node.selected = true; node.setAttribute("selected", ""); }
    if (!enabled) { node.disabled = true; node.setAttribute("disabled", ""); }
    return node;
  }));
  select.value = String(value);
  select.addEventListener("change", () => {
    const picked = list.find(([option]) => String(option) === select.value);
    onChange(picked ? picked[0] : select.value);
  });
  return disable(select, reason);
}

/** "auto" or a whole number in [min, max]: a checkbox "automatic" and the number beside it. */
export function autoNumber(value, { min = 0, max = 1e9, step = 1 } = {}, onChange, reason = "") {
  const automatic = el("input", { type: "checkbox" });
  automatic.checked = value === "auto";
  const number = el("input", { type: "number", min: String(min), max: String(max), step: String(step), style: "width:9em" });
  number.value = value === "auto" ? "" : String(value);
  number.disabled = automatic.checked;
  const send = () => {
    number.disabled = automatic.checked;
    if (automatic.checked) return onChange("auto");
    const parsed = Number.parseInt(number.value, 10);
    if (Number.isFinite(parsed) && parsed >= min && parsed <= max) onChange(parsed);
  };
  automatic.addEventListener("change", send);
  number.addEventListener("change", send);
  disable(automatic, reason);
  disable(number, reason);
  return el("span.form-row", { style: "align-items:center;gap:8px" }, [
    el("label.checkbox-row", {}, [automatic, t("automatic")]), number]);
}
