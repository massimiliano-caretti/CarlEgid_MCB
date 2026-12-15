/**
 * The Skill Creator's "Test cases" tab (SKC-2): the cases of the skill (evals/<case>/: prompt.md, case.yaml,
 * graders/, files/, or the older evals/evals.json, read only), the case form, and the run controls. The engine checks
 * every case strictly: a case with errors is listed with them and never run.
 *
 * A grader is a statement the outputs must make true; CarlEgid checks it itself when the type says how (a file
 * exists, contains a text, matches a pattern, a JSON field, a script's exit code in a sandbox), otherwise the model
 * grades it and quotes its evidence.
 */

import { mark, t } from "../i18n/index.js";
import { appendChildren, el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEvalsApi } from "./skill_evals_api.js";
import { modelPicker } from "./skill_evals.js";

export const GRADER_TYPES = {
  llm: mark("Judged by the model"), file_exists: mark("A file exists"), contains: mark("Contains a text"),
  regex: mark("Matches a pattern"), json_field: mark("A JSON field"), script: mark("A script exits with 0"),
};
/** The keys of each type's own inputs: [key, label, placeholder]. */
export const GRADER_KEYS = {
  llm: [],
  file_exists: [["path", mark("File"), "summary.md"]],
  contains: [["text", mark("Text"), ""], ["file", mark("In the file (empty: the answer and every file)"), ""]],
  regex: [["pattern", mark("Regular expression"), "total: \\d+"], ["file", mark("In the file (empty: the answer and every file)"), ""]],
  json_field: [["file", mark("File"), "result.json"], ["field", mark("Field path"), "totals.revenue"], ["equals", mark("Equals (JSON)"), "693.5"]],
  script: [["script", mark("Script in the case's folder"), "files/check.py"]],
};

function field(label, input, hint) {
  return el("label.form-field", {}, [el("span", { text: label }), input, hint ? el("span.skill-evals-hint", { text: hint }) : null]);
}

/** One grader row of the form: type, statement, the type's inputs. */
function graderRow(grader, onRemove) {
  const type = el("select", { "aria-label": t("Check") },
    Object.entries(GRADER_TYPES).map(([value, label]) => el("option", { value, text: t(label) })));
  type.value = GRADER_TYPES[grader.type] ? grader.type : "llm";
  const statement = el("input.skill-evals-statement", { value: grader.statement || "",
    placeholder: t("What must be true, e.g. summary.md states the total revenue") });
  const extra = el("div.skill-evals-grader-keys");
  const inputs = {};
  const paint = () => {
    extra.replaceChildren();
    for (const key of Object.keys(inputs)) delete inputs[key];
    for (const [key, label, placeholder] of GRADER_KEYS[type.value]) {
      const raw = grader[key];
      inputs[key] = el("input", { value: raw === undefined ? "" : key === "equals" ? JSON.stringify(raw) : String(raw), placeholder });
      extra.append(field(t(label), inputs[key]));
    }
  };
  type.addEventListener("change", paint);
  paint();
  const row = el("div.skill-evals-grader", {}, [
    el("div.skill-evals-grader-line", {}, [type, statement,
      el("button.button.small", { text: t("Remove"), onclick: () => { row.remove(); onRemove?.(); } })]),
    extra,
  ]);
  row.value = () => {
    const found = { type: type.value, statement: statement.value.trim() };
    if (grader.weight) found.weight = grader.weight;
    for (const [key, input] of Object.entries(inputs)) {
      const text = input.value.trim();
      if (!text) continue;
      if (key === "equals") { try { found.equals = JSON.parse(text); } catch (_) { found.equals = text; } } else found[key] = text;
    }
    return found;
  };
  return row;
}

/** The case form, in its own dialog; resolves with the saved case (null: cancelled). */
export function openCaseForm(ctx, existing = null) {
  return new Promise((resolve) => {
    let saved = null;
    const { body, footer, close } = openDialog({ title: existing ? t("Test case: {name}", { name: existing.name }) : t("New test case"),
      wide: true, onClose: () => resolve(saved) });
    const name = el("input", { value: existing?.name || "", placeholder: "monthly-orders", readOnly: Boolean(existing) });
    const prompt = el("textarea.skill-evals-prompt", { rows: 6, value: existing?.prompt || "",
      placeholder: t("The request, as a user would write it") });
    const expected = el("textarea", { rows: 3, value: existing?.expected_outcome || "" });
    const graders = el("div.skill-evals-graders");
    const addGrader = (grader) => graders.append(graderRow(grader));
    for (const grader of existing?.graders || []) addGrader(grader);
    if (!graders.children.length) addGrader({ type: "llm" });
    const files = el("div.skill-evals-files");
    const known = (existing?.files || []).map((item) => el("li", { text: item }));
    const addFile = () => {
      const row = el("div.skill-evals-file", {}, [
        el("input", { placeholder: "orders.csv", "aria-label": t("File name") }),
        el("textarea", { rows: 3, placeholder: t("Its text") }),
      ]);
      files.append(row);
    };
    body.append(el("div.skill-evals-form", {}, [
      field(t("Name"), name, t("Lowercase letters, digits and hyphens")),
      field(t("Prompt"), prompt),
      field(t("Expected outcome"), expected, t("What a good result looks like, for the reviewer and the grader")),
      el("h4", { text: t("Checks") }),
      graders,
      el("button.button.small", { text: t("Add a check"), onclick: () => addGrader({ type: "llm" }) }),
      el("h4", { text: t("Input files") }),
      known.length ? el("ul.skill-evals-known-files", {}, known) : null,
      files,
      el("button.button.small", { text: t("Add a text file"), onclick: addFile }),
    ]));
    const save = el("button.button.primary", { text: t("Save the case"), onclick: async () => {
      const value = {
        name: name.value.trim(), prompt: prompt.value, expected_outcome: expected.value,
        graders: [...graders.children].map((row) => row.value()).filter((grader) => grader.statement),
        files: [...files.children].map((row) => ({ name: row.children[0].value.trim(), text: row.children[1].value }))
          .filter((item) => item.name),
      };
      if (existing?.settings) value.settings = existing.settings;
      try {
        saved = (await skillEvalsApi.saveCase(ctx.client, ctx.ref, value)).case;
        showToast(t("Test case saved"));
        close();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } });
    footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), save);
  });
}

function caseCard(ctx, item, chosen, rerender) {
  const editable = ctx.data.skill.editable;
  const pick = el("input", { type: "checkbox", checked: !item.errors.length && chosen.has(item.name), disabled: item.errors.length > 0,
    "aria-label": t("Include in the run"), onchange: (event) => {
      if (event.target.checked) chosen.add(item.name); else chosen.delete(item.name);
    } });
  const checks = item.graders.length;
  return el(`div.skill-evals-case${item.errors.length ? ".broken" : ""}`, {}, [
    el("div.skill-evals-case-head", {}, [
      pick,
      el("strong", { text: item.name }),
      item.source === "legacy" ? el("span.skill-evals-badge", { text: t("evals.json (read only)") }) : null,
      el("span.skill-evals-muted", { text: checks === 1 ? t("1 check") : t("{count} checks", { count: checks }) }),
      el("span.skill-evals-actions", {}, editable ? [
        el("button.button.small", { text: item.source === "legacy" ? t("Copy as a folder case") : t("Edit"), onclick: async () => {
          if (await openCaseForm(ctx, item)) { await ctx.refresh(); rerender(); }
        } }),
        item.source === "legacy" ? null : el("button.button.small", { text: t("Remove"), onclick: async () => {
          const yes = await confirmDialog(t("Remove the test case?"), t("This deletes the folder evals/{name} of the skill.", { name: item.name }),
            t("Remove"), true);
          if (!yes) return;
          try {
            await skillEvalsApi.removeCase(ctx.client, ctx.ref, item.name, true);
            chosen.delete(item.name);
            await ctx.refresh();
            rerender();
          } catch (error) { showToast(error.message, { error: true }); }
        } }),
      ] : []),
    ]),
    el("p.skill-evals-case-prompt", { text: item.prompt }),
    item.errors.length ? el("ul.skill-evals-issues", {}, item.errors.map((text) => el("li.error", { text }))) : null,
    item.warnings?.length ? el("ul.skill-evals-issues", {}, item.warnings.map((text) => el("li.warning", { text }))) : null,
  ]);
}

/** The run controls: which cases, the model, repetitions, the baseline. */
function runBox(ctx, chosen) {
  const data = ctx.data;
  const model = modelPicker(data, ctx.model);
  model.addEventListener("change", () => { ctx.model = model.value; });
  const repetitions = el("input.skill-evals-number", { type: "number", min: 1, max: data.settings.max_repetitions,
    value: String(data.settings.repetitions), "aria-label": t("Repetitions") });
  const improved = data.iterations.some((row) => row.improved);
  const baseline = el("select", { "aria-label": t("Compared with") }, [
    el("option", { value: "without_skill", text: t("Without the skill") }),
    improved ? el("option", { value: "old_skill", text: t("The previous version") }) : null,
  ]);
  baseline.value = "without_skill";
  const run = el("button.button.primary", { text: t("Run"), onclick: () => {
    if (!chosen.size) { showToast(t("Choose at least one test case"), { error: true }); return; }
    ctx.start(() => skillEvalsApi.runs(ctx.client, ctx.ref, { cases: [...chosen], model: model.value,
      repetitions: Number(repetitions.value) || 1, baseline: baseline.value }));
  } });
  return el("div.skill-evals-runbox", {}, [
    el("div.skill-evals-row", {}, [field(t("Model"), model), field(t("Repetitions"), repetitions), field(t("Compared with"), baseline), run]),
    el("p.skill-evals-hint", { text: t("Each case runs with the skill and without it, every time in a fresh sub-agent with its own folder, on this computer. A chat you start meanwhile goes first; the runs wait for it.") }),
  ]);
}

export function renderCases(ctx, panel) {
  const data = ctx.data;
  const runnable = data.cases.filter((item) => !item.errors.length).map((item) => item.name);
  ctx.chosen = ctx.chosen ? new Set([...ctx.chosen].filter((name) => runnable.includes(name))) : new Set(runnable);
  const chosen = ctx.chosen;
  const rerender = () => ctx.show("cases");
  appendChildren(panel, [
    data.cases.length ? runBox(ctx, chosen) : null,
    el("div.skill-evals-list", {}, data.cases.length ? data.cases.map((item) => caseCard(ctx, item, chosen, rerender))
      : [el("p.skill-evals-empty", { text: t("No test case yet. A case is a realistic request with the checks its result must pass.") })]),
    data.case_errors.length ? el("ul.skill-evals-issues", {}, data.case_errors.map((text) => el("li.error", { text }))) : null,
    data.skill.editable ? el("button.button", { text: t("New test case"), onclick: async () => {
      const saved = await openCaseForm(ctx);
      if (saved) { chosen.add(saved.name); await ctx.refresh(); rerender(); }
    } }) : null,
  ]);
}
