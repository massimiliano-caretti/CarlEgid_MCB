// @ts-check
/**
 * PC-4.2: the pieces of Settings > Users and network > Company sign-in (sso_settings_section.js): a field from its
 * spec (text, number, switch, list), the group map editor (the provider's value -> a CarlEgid group, each row saying
 * whether its group exists, will be created or is kept by SCIM) and the "Test connection" steps as a checklist.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/**
 * @typedef {{ key: string, label: string, hint?: string, kind?: "text"|"number"|"bool"|"list", placeholder?: string,
 *   wide?: boolean }} FieldSpec
 * @typedef {{ node: HTMLElement, value: () => any, input: HTMLInputElement }} Field
 */

/** One field of the form, with its label and a short hint; `onChange` after every edit. */
export function field(/** @type {FieldSpec} */ spec, /** @type {any} */ value, /** @type {() => void} */ onChange) {
  const kind = spec.kind || "text";
  const input = /** @type {HTMLInputElement} */ (el("input.input", {
    type: kind === "bool" ? "checkbox" : kind === "number" ? "number" : "text", placeholder: spec.placeholder || null,
    spellcheck: false, autocomplete: "off", "aria-label": spec.label, "data-key": spec.key,
  }));
  if (kind === "bool") input.checked = value === true;
  else input.value = kind === "list" ? (value || []).join(", ") : String(value ?? "");
  input.addEventListener(kind === "bool" ? "change" : "input", onChange);
  const read = () => {
    if (kind === "bool") return input.checked;
    if (kind === "number") return Number(input.value) || 0;
    if (kind === "list") return input.value.split(/[\s,;]+/).map((item) => item.trim()).filter(Boolean);
    return input.value.trim();
  };
  const hint = spec.hint ? el("small.sso-hint", { text: spec.hint }) : null;
  const node = kind === "bool"
    ? el("label.sso-switch", {}, [input, el("span.sso-switch-track", { "aria-hidden": "true" }),
      el("span.sso-switch-text", {}, [el("span", { text: spec.label }), hint])])
    : el(`label.sso-field${spec.wide ? ".wide" : ""}`, {}, [el("span.sso-label", { text: spec.label }), input, hint]);
  return { node, value: read, input };
}

/**
 * The group map: rows of (the provider's value -> a CarlEgid group). Each row says what will happen to its group.
 * @param {Record<string, string>} map @param {{ groups: string[], scim: string[], placeholder: string,
 *   onChange: () => void }} options
 */
export function groupMapEditor(map, options) {
  const listId = `sso-groups-${Math.random().toString(36).slice(2, 8)}`;
  const datalist = el(`datalist#${listId}`, {}, options.groups.map((name) => el("option", { value: name })));
  const rows = el("div.sso-map-rows");
  /** @type {{ key: HTMLInputElement, group: HTMLInputElement, row: HTMLElement }[]} */
  const entries = [];
  const lower = (/** @type {string} */ text) => text.trim().toLowerCase();
  const badgeOf = (/** @type {string} */ name) => {
    if (!name.trim()) return { cls: "empty", text: t("choose a group") };
    const same = (/** @type {string} */ item) => lower(item) === lower(name);
    if (options.scim.some(same)) return { cls: "scim", text: t("kept by SCIM: left alone") };
    if (options.groups.some(same)) return { cls: "exists", text: t("existing group") };
    return { cls: "new", text: t("new group, created empty") };
  };
  const empty = el("p.sso-map-empty", { text: t("No row yet: the provider's groups change nothing.") });
  const refresh = () => {
    empty.hidden = entries.length > 0;
    for (const entry of entries) {
      const badge = /** @type {HTMLElement} */ (entry.row.querySelector("span.sso-badge"));
      const state = badgeOf(entry.group.value);
      badge.className = `sso-badge ${state.cls}`;
      badge.textContent = state.text;
    }
  };
  const addRow = (/** @type {string} */ key = "", /** @type {string} */ group = "") => {
    const keyInput = /** @type {HTMLInputElement} */ (el("input.input.sso-map-key", {
      value: key, placeholder: options.placeholder, spellcheck: false, "aria-label": t("The provider's value") }));
    const groupInput = /** @type {HTMLInputElement} */ (el("input.input.sso-map-group", {
      value: group, placeholder: t("CarlEgid group"), list: listId, spellcheck: false,
      "aria-label": t("CarlEgid group") }));
    const row = el("div.sso-map-row", {}, [keyInput, el("span.sso-map-arrow", { text: "→", "aria-hidden": "true" }),
      groupInput, el("span.sso-badge"), el("button.button.small.sso-map-remove", { type: "button", text: "×",
        title: t("Remove this row"), "aria-label": t("Remove this row"), onclick: () => {
          entries.splice(entries.findIndex((item) => item.row === row), 1);
          row.remove();
          refresh();
          options.onChange();
        } })]);
    for (const input of [keyInput, groupInput]) {
      input.addEventListener("input", () => { refresh(); options.onChange(); });
    }
    entries.push({ key: keyInput, group: groupInput, row });
    rows.append(row);
    refresh();
  };
  for (const [key, group] of Object.entries(map || {})) addRow(key, group);
  refresh();
  const add = el("button.button.small", { type: "button", text: t("Add a row"),
    onclick: () => { addRow(); options.onChange(); } });
  return {
    node: el("div.sso-map", {}, [datalist, rows, empty, add]),
    value: () => Object.fromEntries(entries.filter((item) => item.key.value.trim())
      .map((item) => [item.key.value.trim(), item.group.value.trim()])),
    count: () => entries.filter((item) => item.key.value.trim() && item.group.value.trim()).length,
  };
}

const STEP_NAMES = () => ({
  discovery: t("Discovery document"), keys: t("Signing keys"), secret: t("Client secret"),
  groups_claim: t("Groups claim"), connect: t("Connection"), bind: t("Service account"),
  base: t("People's base DN"), groups: t("Groups' base DN"), search: t("Directory search"),
});

/** The answer of "Test connection" as a checklist (each step appears in turn). */
export function checkResult(/** @type {{ ok: boolean, steps: any[] }} */ result) {
  const names = /** @type {Record<string, string>} */ (STEP_NAMES());
  return el(`div.sso-check.${result.ok ? "ok" : "fail"}`, { role: "status" }, [
    el("strong.sso-check-title", { text: result.ok ? t("Connection works") : t("Connection does not work yet") }),
    el("ol.sso-steps", {}, result.steps.map((step, index) => el(`li.sso-step.${step.ok ? "ok" : "fail"}`, {
      style: `animation-delay:${index * 90}ms` }, [
      el("span.sso-step-mark", { text: step.ok ? "✓" : "✗", "aria-hidden": "true" }),
      el("span.sso-step-name", { text: names[step.step] || step.step }),
      el("span.sso-step-detail", { text: step.detail }),
    ]))),
  ]);
}

/** Where a secret is, in words (never its value). */
export function secretState(/** @type {string | null} */ source, /** @type {string} */ variable) {
  if (source === "env") return { cls: "ok", text: t("set in the environment variable {name}", { name: variable }) };
  if (source === "file") return { cls: "ok", text: t("kept in the secret file") };
  return { cls: "none", text: t("not set") };
}
