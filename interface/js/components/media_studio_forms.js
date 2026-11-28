// @ts-check
/**
 * The Media studio's forms (UNS-11): one form per action of media_studio_actions.js, built from its fields.
 *
 *   buildForm(action, ctx)   {card, form, refillFiles}; ctx = {catalog, files, readiness(op), owner, upload(file),
 *                            run(request), allowSpeechModel()}. A field with `when` shows only for the choices it
 *                            names; a file field lists the studio's files of its kind and uploads a new one; the
 *                            readiness line says what the action needs that is missing here (and, for the owner,
 *                            offers the one-time speech model download through the microphone's own consent path)
 *   readValues(form)         the visible fields' values (tests and the page)
 */

import { currentLanguage, t, tEngine } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { LANGUAGES } from "./media_studio_actions.js";

const ACCEPT = { audio: "audio/*", video: "video/*", image: "image/*", media: "audio/*,video/*", any: "" };
const KINDS = { audio: ["audio"], video: ["video"], image: ["image"], media: ["audio", "video"] };

function languageName(code) {
  try {
    const names = new Intl.DisplayNames([currentLanguage() || "en"], { type: "language" });
    return names.of(code) || code;
  } catch { return code; }
}

function option(value, label, selected = false) {
  return el("option", { value, text: label, selected });
}

function selectOptions(field) {
  return (field.options || []).map((entry) => {
    const [value, label] = Array.isArray(entry) ? entry : [entry, entry];
    const shown = Array.isArray(entry) ? t(label) : (value === "" ? t("Automatic") : value);
    return option(value, shown);
  });
}

function defaultLanguage(field) {
  const here = (currentLanguage() || "en").slice(0, 2);
  if (field.name === "target_language") return here === "en" ? "it" : "en";
  return here;
}

function languageSelect(field) {
  const select = el("select.media-studio-input", { name: field.name });
  if (field.auto) select.append(option("auto", t("Detect")));
  for (const code of LANGUAGES) select.append(option(code, languageName(code)));
  select.value = field.auto ? "auto" : defaultLanguage(field);
  return select;
}

function voiceSelect(field, catalog) {
  const select = el("select.media-studio-input", { name: field.name });
  const voices = catalog.voices || {};
  select.append(option("", t("Default voice")));
  if ((voices.standard || []).length) {
    select.append(el("optgroup", { label: t("Standard voices") }, (voices.standard || []).map((name) => option(name, name))));
  }
  if ((voices.saved || []).length) {
    select.append(el("optgroup", { label: t("Saved voices") }, (voices.saved || []).map((name) => option(`saved:${name}`, name))));
  }
  return select;
}

/** A file field: the studio's files of its kind, newest first, and an upload button. */
function fileControl(field, ctx) {
  const select = el("select.media-studio-input", { name: field.name });
  const kinds = KINDS[field.accept] || null;
  const fill = (chosen = select.value) => {
    const usable = (ctx.files || []).filter((file) => !kinds || kinds.includes(file.kind));
    select.replaceChildren(option("", usable.length ? t("Choose a file") : t("No file yet: upload one")),
      ...usable.map((file) => option(file.id, file.name, file.id === chosen)));
    select.value = usable.some((file) => file.id === chosen) ? chosen : "";
  };
  const picker = el("input.media-studio-hidden-file", { type: "file", accept: ACCEPT[field.accept] ?? "", hidden: true,
    onchange: async () => {
      const file = picker.files?.[0];
      if (!file) return;
      upload.disabled = true;
      try {
        const info = await ctx.upload(file);
        if (info?.id) fill(info.id);
      } finally {
        upload.disabled = false;
        picker.value = "";
      }
    } });
  const upload = el("button.button.media-studio-upload", { type: "button", text: t("Upload"), onclick: () => picker.click() });
  fill("");
  const box = el("div.media-studio-file", {}, [select, upload, picker]);
  return { box, select, refill: () => fill() };
}

function control(field, ctx) {
  if (field.kind === "textarea") {
    const area = el("textarea.media-studio-input", { name: field.name, rows: field.rows || 4,
      placeholder: field.placeholder ? t(field.placeholder) : undefined });
    return { box: area, read: () => area.value };
  }
  if (field.kind === "checkbox") {
    const box = el("input", { type: "checkbox", name: field.name });
    return { box, read: () => Boolean(box.checked), inline: true };
  }
  if (field.kind === "select") {
    const options = selectOptions(field);
    const select = el("select.media-studio-input", { name: field.name }, options);
    select.value = options[0]?.value ?? "";                 // the first choice, as a browser shows it
    return { box: select, read: () => select.value };
  }
  if (field.kind === "language") {
    const select = languageSelect(field);
    return { box: select, read: () => select.value };
  }
  if (field.kind === "voice") {
    const select = voiceSelect(field, ctx.catalog || {});
    return { box: select, read: () => select.value };
  }
  if (field.kind === "file") {
    const made = fileControl(field, ctx);
    return { box: made.box, read: () => made.select.value, refill: made.refill };
  }
  const input = el("input.media-studio-input", { name: field.name, type: field.kind === "number" ? "number" : "text",
    min: field.min, max: field.max, step: field.step, placeholder: field.placeholder ? t(field.placeholder) : undefined });
  if (field.value !== undefined) input.value = String(field.value);
  return { box: input, read: () => input.value };
}

/** What the action's operations need that is missing here: {unavailable, missing: [texts], consent}. */
export function readinessOf(action, readiness) {
  const known = action.ops.map((op) => readiness(op)).filter(Boolean);
  const unavailable = known.length > 0 && known.every((entry) => !entry.available);
  const missing = [];
  for (const entry of known) {
    for (const item of entry.available ? entry.missing || [] : []) {
      const text = tEngine(item.text, item.key, item.params);
      if (!missing.includes(text)) missing.push(text);
    }
  }
  return { unavailable, missing, consent: known.some((entry) => entry.consent === "speech_model") };
}

function readinessLine(action, ctx) {
  const { unavailable, missing, consent } = readinessOf(action, ctx.readiness);
  if (unavailable) return el("p.media-studio-ready.blocked", { text: t("Not available for this account or with these settings") });
  if (!missing.length) return el("p.media-studio-ready.ok", { text: t("Ready") });
  const line = el("p.media-studio-ready.missing", {}, [el("span", { text: `${t("Missing here:")} ${missing.join("; ")}` })]);
  if (consent && ctx.owner) {
    line.append(el("button.button.media-studio-consent", { type: "button", text: t("Allow the one-time download"),
      onclick: () => ctx.allowSpeechModel() }));
  }
  return line;
}

const ENTRIES = new WeakMap();          // form -> its fields' entries

export function readValues(form) {
  const values = {};
  for (const entry of ENTRIES.get(form) || []) {
    if (!entry.row.hidden) values[entry.field.name] = entry.read();
  }
  return values;
}

export function buildForm(action, ctx) {
  const entries = [];
  const form = el("form.media-studio-form", { novalidate: true });
  const error = el("p.media-studio-error", { hidden: true });
  const refresh = () => {
    const values = {};
    for (const entry of entries) values[entry.field.name] = entry.read();
    for (const entry of entries) entry.row.hidden = Boolean(entry.field.when && !entry.field.when(values));
  };
  for (const field of action.fields) {
    const made = control(field, ctx);
    const label = el("span.media-studio-label", { text: t(field.label) + (field.required ? " *" : "") });
    const row = made.inline ? el("label.media-studio-field.inline", {}, [made.box, label])
      : el("label.media-studio-field", {}, [label, made.box]);
    entries.push({ field, row, read: made.read, refill: made.refill });
    form.append(row);
    made.box.addEventListener?.("change", refresh);
  }
  const submit = el("button.button.primary.media-studio-submit", { type: "submit", text: t("Start") });
  const ready = readinessLine(action, ctx);
  if (ready.className.includes("blocked")) submit.disabled = true;
  form.append(error, el("div.media-studio-actions", {}, [submit]));
  ENTRIES.set(form, entries);
  form.addEventListener("submit", async (event) => {
    event.preventDefault?.();
    error.hidden = true;
    const values = readValues(form);
    const empty = entries.find((entry) => !entry.row.hidden && entry.field.required && !values[entry.field.name]);
    if (empty) {
      error.textContent = t("Fill in: {field}", { field: t(empty.field.label) });
      error.hidden = false;
      return;
    }
    submit.disabled = true;
    try {
      await ctx.run(action.submit(values));
    } catch (failure) {
      error.textContent = failure?.message || String(failure);
      error.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
  refresh();
  const card = el("section.media-studio-card", {}, [
    el("h2.media-studio-card-title", { text: t(action.label) }),
    action.hint ? el("p.media-studio-hint", { text: t(action.hint) }) : null,
    ready, form]);
  return { card, form, refillFiles: () => entries.forEach((entry) => entry.refill?.()) };
}
