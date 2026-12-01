// @ts-check
/**
 * CA-7 (B16): "Compare runs" on the Training page (training_page.js; this module loads on its first use). Every value
 * is one the run recorded (engine: training/run_compare.py): the data hash, the seed, the hardware, the configuration
 * (params.*), the plan's choices (plan.*), peak VRAM, tokens/s, time, energy and the held-out quality (eval.*).
 *
 *   compareApi.compare   GET  /api/training/runs/compare?ids=a,b
 *   compareApi.repeat    POST /api/training/runs/{handle}/repeat {field, value}   a NEW saved configuration
 *   openCompare(client, runs, {onRepeat})   the dialog: pick the runs, see only the fields that differ (or every
 *                        field), then "repeat with one change": one run, one setting, its new value -> the new
 *                        configuration is loaded in the form (onRepeat); nothing starts from here
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const compareApi = {
  compare: (client, handles) => client.request(`/api/training/runs/compare?ids=${encodeURIComponent(handles.join(","))}`),
  repeat: (client, handle, field, value) =>
    client.request(`/api/training/runs/${encodeURIComponent(handle)}/repeat`, { method: "POST", body: { field, value } }),
};

/** A recorded value as text ("–" where the run recorded none). */
export function shown(value) {
  if (value === undefined || value === null || value === "") return "–";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/**
 * @param {any} result the comparison (runs, fields, differing)
 * @param {boolean} all every field, else only those that differ
 */
export function comparisonTable(result, all) {
  const differing = new Set(result.differing || []);
  const fields = (result.fields || []).filter((field) => all || differing.has(field.name));
  if (!fields.length) return el("p.training-empty", { text: t("No recorded field differs") });
  const runs = result.runs || [];
  return el("div.training-compare-scroll", {}, [el("table.training-compare-table", {}, [
    el("thead", {}, [el("tr", {}, [el("th", { text: t("Field") }), ...runs.map((run) => el("th", { text: run.handle }))])]),
    el("tbody", {}, fields.map((field) => el(`tr.group-${field.group}${differing.has(field.name) ? ".differs" : ""}`, {}, [
      el("th", { text: field.name }),
      ...runs.map((run) => el("td", { text: shown(run.fields?.[field.name]) })),
    ]))),
  ])]);
}

/**
 * @param {any} client @param {any[]} runs the page's runs (newest first)
 * @param {{onRepeat?: (args: any) => void}} [options]
 */
export function openCompare(client, runs, { onRepeat } = {}) {
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Compare runs"), wide: true }));
  const picks = runs.map((run, index) => {
    const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox", value: run.handle }));
    box.checked = index < 2;
    return { handle: run.handle, box, row: el("label.training-compare-pick", {}, [box, el("span", { text: run.handle })]) };
  });
  const everything = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox" }));
  const tableBox = el("div.training-compare-result");
  const repeatBox = el("div.training-compare-repeat");
  let result = null;
  const draw = () => { if (result) tableBox.replaceChildren(comparisonTable(result, Boolean(everything.checked))); };
  everything.addEventListener("change", draw);

  const repeatForm = () => {
    const source = /** @type {HTMLSelectElement} */ (el("select", { name: "repeat_run" },
      result.runs.map((run) => el("option", { value: run.handle, text: run.handle }))));
    const differing = new Set(result.differing || []);
    const settings = [...(result.repeatable || [])].sort((a, b) => Number(!differing.has(a)) - Number(!differing.has(b)));
    const setting = /** @type {HTMLSelectElement} */ (el("select", { name: "repeat_field" },
      settings.map((name) => el("option", { value: name, text: name }))));
    source.value = result.runs[0]?.handle || "";
    setting.value = settings[0] || "";
    const value = /** @type {HTMLInputElement} */ (el("input", { type: "text", name: "repeat_value" }));
    const current = () => {
      const run = result.runs.find((item) => item.handle === source.value);
      value.placeholder = shown(run?.fields?.[setting.value]);
    };
    source.addEventListener("change", current);
    setting.addEventListener("change", current);
    current();
    const save = async () => {
      if (!String(value.value).trim()) { value.focus(); return; }
      try {
        const made = await compareApi.repeat(client, source.value, setting.value, value.value);
        onRepeat?.(made.args);
        showToast(t("Saved as {name} and loaded in the form: check the plan, then start", { name: made.name }));
        close();
      } catch (error) { showToast(error.message, { error: true }); }
    };
    repeatBox.replaceChildren(el("h3.training-compare-title", { text: t("Repeat with one change") }),
      el("div.training-compare-form", {}, [
        el("label", {}, [el("span", { text: t("Run") }), source]),
        el("label", {}, [el("span", { text: t("Setting to change") }), setting]),
        el("label", {}, [el("span", { text: t("New value") }), value]),
        el("button.button", { type: "button", text: t("Save as a new configuration"), onclick: save }),
      ]));
  };

  const compare = async () => {
    const chosen = picks.filter((pick) => pick.box.checked).map((pick) => pick.handle);
    if (chosen.length < 2) { showToast(t("Choose two or more runs to compare"), { error: true }); return; }
    try { result = await compareApi.compare(client, chosen); } catch (error) { showToast(error.message, { error: true }); return; }
    draw();
    repeatForm();
  };

  if (runs.length < 2) body.append(el("p.training-empty", { text: t("Choose two or more runs to compare") }));
  body.append(
    el("div.training-compare-picks", {}, picks.map((pick) => pick.row)),
    el("label.training-compare-all", {}, [everything, el("span", { text: t("Show every field") })]),
    tableBox, repeatBox);
  footer.append(el("button.button.primary", { type: "button", text: t("Compare"), onclick: compare }),
    el("button.button", { type: "button", text: t("Close"), onclick: () => close() }));
  return { close };
}
