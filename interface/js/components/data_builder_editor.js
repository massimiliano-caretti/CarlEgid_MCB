// @ts-check
/**
 * The recipe editor of the Synthetic data page (data_builder_page.js): the recipe's settings, its blocks as an
 * ordered list (move up / down, remove, add one of the catalogue's kinds) with the selected block's fields, and the
 * output mapping. Each field's control follows its type in GET /api/data-builder/catalog: text, a template
 * (multi-line), a number, on / off, a choice, a list (one item per line, "item: weight" for weights), JSON (schema,
 * tool arguments). What each block reads comes from the last validation (the ordered view of the graph).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

export const KIND_WORDS = {
  seed: mark("Seed data"), category: mark("Category sampler"), number: mark("Number sampler"),
  pick: mark("Pick from a list"), template: mark("Template"), llm_text: mark("Model: text"),
  llm_json: mark("Model: JSON"), llm_code: mark("Model: code"), llm_judge: mark("Model: judge"),
  check_python: mark("Python check"), check_js: mark("JavaScript check"), check_sql: mark("SQL check"),
  check_schema: mark("JSON schema check"), filter: mark("Filter"), dedupe: mark("Drop duplicates"), mcp: mark("MCP tool call"),
};
const FIELD_WORDS = {
  path: mark("File or folder"), order: mark("Order of the rows"), limit: mark("Rows read at most (0 = all)"),
  values: mark("Values (one per line, value: weight)"), min: mark("Minimum"), max: mark("Maximum"),
  integer: mark("Whole numbers"), decimals: mark("Decimals"), weights: mark("Weights (comma-separated)"),
  count: mark("Items per row"), text: mark("Template text"), prompt: mark("Prompt (template)"),
  system: mark("System prompt (template)"), model: mark("Model (empty = the recipe's)"), temperature: mark("Temperature"),
  max_tokens: mark("Tokens of the answer at most"), schema: mark("JSON schema"), repairs: mark("Repair attempts"),
  language: mark("Language of the code"), rubric: mark("Rubric (template)"), scale: mark("Score range (lowest, highest)"),
  of: mark("Value checked (expression)"), drop_failed: mark("Drop the row when it fails"), code: mark("Check code"),
  timeout_s: mark("Seconds per row at most"), setup: mark("Set-up SQL"), expect_rows: mark("The query must return rows"),
  when: mark("Keep the row when (expression)"), mode: mark("Duplicates"), threshold: mark("Similarity threshold"),
  tool: mark("Tool name"), arguments: mark("Arguments (JSON of templates)"),
};
const OUTPUT_FIELDS = { messages: ["system", "user", "assistant"], alpaca: ["system", "instruction", "input", "output"],
  prompt_response: ["system", "prompt", "response"], text: ["text"] };
const OUTPUT_WORDS = { system: mark("System message"), user: mark("User message"), assistant: mark("Assistant message"),
  instruction: mark("Instruction"), input: mark("Input"), output: mark("Output"), prompt: mark("Prompt"),
  response: mark("Response"), text: mark("Text") };

const field = (label, control) => el("label.builder-field", {}, [el("span.builder-field-label", { text: label }), control]);
const json = (value) => JSON.stringify(value ?? {}, null, 1);

/** The control of one block field, and how to read its value back (undefined = absent: the default). */
function control(spec, value) {
  const type = spec.type;
  if (type === "bool" || type === "choice") {
    const options = type === "bool" ? [["true", t("Yes")], ["false", t("No")]] : spec.choices.map((c) => [c, c]);
    const input = el("select.builder-input", {}, options.map(([v, label]) => el("option", { value: v, text: label })));
    input.value = String(value ?? spec.default ?? "");
    return { input, read: () => (type === "bool" ? input.value === "true" : input.value) };
  }
  if (type === "int" || type === "number") {
    const input = el("input.builder-input", { type: "number", step: type === "int" ? "1" : "any", value: value ?? "",
      placeholder: spec.default ?? "" });
    return { input, read: () => (String(input.value).trim() === "" ? undefined : Number(input.value)) };
  }
  if (type === "schema" || type === "mapping") {
    const input = el("textarea.builder-input.builder-code", { rows: 6, spellcheck: false, value: value === undefined ? "" : json(value) });
    return { input, read: () => { const text = String(input.value).trim(); if (!text) return undefined;
      try { return JSON.parse(text); } catch (_) { return text; } } };
  }
  if (type === "values" || type === "str_list" || type === "number_list") {
    const shown = type === "number_list" ? (value || []).join(", ")
      : Array.isArray(value) ? value.join("\n") : Object.entries(value || {}).map(([k, w]) => `${k}: ${w}`).join("\n");
    const input = type === "number_list" ? el("input.builder-input", { value: shown, spellcheck: false })
      : el("textarea.builder-input", { rows: 4, value: shown, spellcheck: false });
    return { input, read: () => readList(String(input.value), type) };
  }
  const multi = type === "template" || type === "str";
  const input = multi && (spec.name === "code" || type === "template")
    ? el("textarea.builder-input.builder-code", { rows: spec.name === "code" ? 7 : 4, spellcheck: false, value: value ?? "" })
    : el("input.builder-input", { value: value ?? "", spellcheck: false });
  if (type === "expr" || type === "path") input.classList.add("builder-mono");
  return { input, read: () => (String(input.value) === "" && !spec.required ? undefined : String(input.value)) };
}

/** A list field from its text: one item per line ("item: weight" makes a mapping of weights). */
export function readList(text, type) {
  if (type === "number_list") return text.split(",").map((s) => s.trim()).filter(Boolean).map(Number);
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  const weighted = type === "values" && lines.length && lines.every((line) => /:\s*[\d.]+$/.test(line));
  if (!weighted) return lines;
  return Object.fromEntries(lines.map((line) => { const at = line.lastIndexOf(":"); return [line.slice(0, at).trim(), Number(line.slice(at + 1))]; }));
}

/**
 * The editor. catalog: GET /api/data-builder/catalog; onChange: anything edited (the shown results are then stale).
 * @param {any} catalog @param {() => void} onChange
 */
export function recipeEditor(catalog, onChange) {
  const kinds = Object.fromEntries((catalog.kinds || []).map((kind) => [kind.kind, kind]));
  let recipe = blankRecipe(catalog);
  let selected = 0;
  let reads = {};
  const settings = el("div.builder-grid");
  const list = el("ol.builder-blocks");
  const blockForm = el("div.builder-block-form");
  const outputForm = el("div.builder-grid");
  const changed = () => { renderList(); onChange(); };

  // ---------------------------------------------------------------- settings
  const renderSettings = () => {
    const number = (key, label, read = (v) => v) => {
      const input = el("input.builder-input", { type: "number", value: recipe[key] ?? 0, step: "1", min: 0 });
      input.addEventListener("input", () => { recipe[key] = read(Number(input.value || 0)); onChange(); });
      return field(label, input);
    };
    const text = (key, label, placeholder = "") => {
      const input = el("input.builder-input", { value: recipe[key] ?? "", placeholder, spellcheck: false });
      input.addEventListener("input", () => { recipe[key] = input.value.trim(); onChange(); });
      return field(label, input);
    };
    const budget = (key, label) => {
      const input = el("input.builder-input", { type: "number", min: 0, step: "any", value: recipe.budget?.[key] ?? 0 });
      input.addEventListener("input", () => { recipe.budget = { ...recipe.budget, [key]: Number(input.value || 0) }; onChange(); });
      return field(label, input);
    };
    settings.replaceChildren(text("name", t("Recipe name")), number("rows", t("Rows to make (0 = one per seed row)")),
      number("seed", t("Random seed of the recipe")), text("model", t("Model of the model blocks"), t("the batch-jobs model")),
      budget("tokens", t("Token budget (0 = no cap)")), budget("minutes", t("Minutes at most (0 = no cap)")));
  };

  // ---------------------------------------------------------------- blocks
  const renderList = () => {
    list.replaceChildren(...recipe.blocks.map((block, index) => {
      const read = reads[block.id];
      return el(`li.builder-block${index === selected ? ".selected" : ""}`, {}, [
        el("button.builder-block-name", { type: "button", onclick: () => { selected = index; renderList(); renderBlock(); } }, [
          el("span.builder-block-id", { text: block.id || "?" }),
          el("span.builder-block-kind", { text: t(KIND_WORDS[block.kind] || block.kind) })]),
        read ? el("span.builder-block-reads", { text: read.length ? t("reads {names}", { names: read.join(", ") }) : t("reads nothing") }) : null,
        el("span.builder-block-tools", {}, [
          el("button.button.small", { type: "button", title: t("Move up"), text: "↑", onclick: () => move(index, -1) }),
          el("button.button.small", { type: "button", title: t("Move down"), text: "↓", onclick: () => move(index, 1) }),
          el("button.button.small", { type: "button", title: t("Remove the block"), text: "✕", onclick: () => removeBlock(index) })])]);
    }));
  };
  const move = (index, step) => {
    const target = index + step;
    if (target < 0 || target >= recipe.blocks.length) return;
    [recipe.blocks[index], recipe.blocks[target]] = [recipe.blocks[target], recipe.blocks[index]];
    selected = target;
    changed();
    renderBlock();
  };
  const removeBlock = (index) => {
    recipe.blocks.splice(index, 1);
    selected = Math.max(0, Math.min(selected, recipe.blocks.length - 1));
    changed();
    renderBlock();
  };
  const addKind = el("select.builder-input", { "aria-label": t("Kind of the new column") }, Object.keys(kinds).map((kind) => el("option", { value: kind, text: t(KIND_WORDS[kind] || kind) })));
  const addBlock = () => {
    const kind = kinds[addKind.value];
    const taken = new Set(recipe.blocks.map((block) => block.id));
    let n = 1;
    while (taken.has(`${kind.kind}_${n}`)) n += 1;
    const block = { id: `${kind.kind}_${n}`, kind: kind.kind };
    for (const spec of kind.fields) if (spec.required) block[spec.name] = spec.type === "values" || spec.type === "str_list" ? [] : "";
    recipe.blocks.push(block);
    selected = recipe.blocks.length - 1;
    changed();
    renderBlock();
  };
  const renderBlock = () => {
    const block = recipe.blocks[selected];
    if (!block) { blockForm.replaceChildren(el("p.builder-empty", { text: t("Add a block to start the recipe") })); return; }
    const kind = kinds[block.kind] || { fields: [] };
    const id = el("input.builder-input.builder-mono", { value: block.id, spellcheck: false });
    id.addEventListener("input", () => { block.id = id.value.trim(); changed(); });
    const controls = kind.fields.map((spec) => {
      const made = control(spec, block[spec.name]);
      const update = () => { const value = made.read(); if (value === undefined) delete block[spec.name]; else block[spec.name] = value; onChange(); };
      made.input.addEventListener("input", update);
      made.input.addEventListener("change", update);
      return field(t(FIELD_WORDS[spec.name] || spec.name) + (spec.required ? " *" : ""), made.input);
    });
    blockForm.replaceChildren(el("h3.builder-block-title", { text: t(KIND_WORDS[block.kind] || block.kind) }),
      field(t("Block id (other blocks read it by this name)"), id), ...controls);
  };

  // ---------------------------------------------------------------- output
  const renderOutput = () => {
    const output = recipe.output;
    const format = el("select.builder-input", {}, (catalog.formats || Object.keys(OUTPUT_FIELDS)).map((f) => el("option", { value: f, text: f })));
    format.value = output.format;
    format.addEventListener("change", () => {
      for (const key of [...Object.values(OUTPUT_FIELDS).flat(), "messages"]) if (!OUTPUT_FIELDS[format.value].includes(key)) delete output[key];
      output.format = format.value;
      renderOutput();
      onChange();
    });
    const templates = (OUTPUT_FIELDS[output.format] || []).map((key) => {
      const input = el("textarea.builder-input.builder-code", { rows: key === "assistant" || key === "output" ? 3 : 2,
        spellcheck: false, value: output[key] ?? "" });
      input.addEventListener("input", () => { output[key] = input.value; onChange(); });
      return field(t(OUTPUT_WORDS[key]), input);
    });
    const ratio = el("input.builder-input", { type: "number", step: "0.01", min: 0, max: 0.5, value: output.validation_ratio ?? 0.1 });
    ratio.addEventListener("input", () => { output.validation_ratio = Number(ratio.value || 0); onChange(); });
    const dedupe = el("select.builder-input", {}, [["near", t("Near duplicates dropped")], ["exact", t("Exact duplicates dropped")],
      ["report", t("Duplicates only counted")]].map(([v, label]) => el("option", { value: v, text: label })));
    dedupe.value = output.dedupe || "near";
    dedupe.addEventListener("change", () => { output.dedupe = dedupe.value; onChange(); });
    outputForm.replaceChildren(field(t("Format of the examples"), format), ...templates,
      field(t("Validation share"), ratio), field(t("Duplicates in the dataset"), dedupe));
  };

  const load = (data) => {
    recipe = { ...blankRecipe(catalog), ...structuredClone(data || {}) };
    recipe.blocks = Array.isArray(recipe.blocks) ? recipe.blocks : [];
    recipe.output = { ...(catalog.defaults?.output || {}), ...(recipe.output || {}) };
    recipe.budget = { tokens: 0, minutes: 0, ...(recipe.budget || {}) };
    selected = 0;
    reads = {};
    renderSettings(); renderList(); renderBlock(); renderOutput();
  };
  const showReads = (report) => {
    reads = Object.fromEntries((report?.blocks || []).map((block) => [block.id, block.reads || []]));
    renderList();
  };
  const element = el("div.builder-editor", {}, [
    el("section.builder-section", {}, [el("h2.builder-section-title", { text: t("Recipe") }), settings]),
    el("section.builder-section", {}, [el("h2.builder-section-title", { text: t("Blocks, in their order") }),
      el("div.builder-columns", {}, [el("div", {}, [list, el("div.builder-buttons", {}, [addKind,
        el("button.button.small", { type: "button", text: t("Add block"), onclick: addBlock })])]), blockForm])]),
    el("section.builder-section", {}, [el("h2.builder-section-title", { text: t("Output: one training example per row") }), outputForm]),
  ]);
  load(null);
  return { element, load, showReads, value: () => structuredClone(recipe) };
}

function blankRecipe(catalog) {
  const defaults = catalog.defaults || {};
  return { name: "", seed: defaults.seed ?? 42, rows: 10, model: "", budget: { tokens: 0, minutes: 0 }, blocks: [],
    output: { ...(defaults.output || { format: "messages" }), user: "", assistant: "" } };
}
