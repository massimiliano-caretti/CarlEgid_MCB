/**
 * The Skill Creator's "Review" tab (SKC-2): one iteration at a time.
 *
 *   benchmark   pass rate, seconds and tokens per configuration (mean ± standard deviation over the repetitions)
 *               and the delta of the skill over its baseline; the observations that need no model
 *   per case    the prompt and the expected outcome; the outputs of each configuration side by side (the agent's
 *               answer, text files shown, pictures inline, other files to download), each check with its verdict
 *               and the evidence quoted; the owner's note (saved in the iteration's feedback.json); a blind
 *               comparison of the two configurations and its analysis
 *   Improve     the model drafts a new SKILL.md from the notes and the failed checks; the draft is shown next to the
 *               current text and saved only on Apply, through the skills editor's save (the old version kept)
 */

import { t } from "../i18n/index.js";
import { appendChildren, el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEvalsApi } from "./skill_evals_api.js";
import { CONFIG_LABELS, modelPicker, percent } from "./skill_evals.js";

const configLabel = (config) => t(CONFIG_LABELS[config] || config);

function spread(metric, format) {
  if (!metric) return "—";
  return metric.stddev ? `${format(metric.mean)} ± ${format(metric.stddev)}` : format(metric.mean);
}

const seconds = (value) => t("{seconds} s", { seconds: Number(value).toFixed(1) });
const tokens = (value) => String(Math.round(Number(value)));

/** The benchmark table: one column per configuration, the delta last. */
export function benchmarkTable(bench, configs) {
  const summary = bench?.run_summary;
  if (!summary) return el("p.skill-evals-empty", { text: t("No graded run in this iteration yet.") });
  const present = configs.filter((config) => summary[config]);
  const delta = summary.delta || {};
  const rows = [
    [t("Pass rate"), (row) => spread(row.pass_rate, percent), delta.pass_rate],
    [t("Time"), (row) => spread(row.time_seconds, seconds), delta.time_seconds],
    [t("Tokens"), (row) => spread(row.tokens, tokens), delta.tokens],
  ];
  const better = (value, lowerIsBetter) => {
    const number = Number(value);
    if (!value || !number) return "";
    return (number > 0) !== lowerIsBetter ? ".better" : ".worse";
  };
  return el("table.skill-evals-bench", {}, [
    el("thead", {}, [el("tr", {}, [el("th"), ...present.map((config) => el("th", { text: configLabel(config) })),
      el("th", { text: t("Delta") })])]),
    el("tbody", {}, rows.map(([label, cell, change], index) => el("tr", {}, [
      el("th", { text: label }),
      ...present.map((config) => el("td", { text: cell(summary[config]) })),
      el(`td.delta${better(change, index > 0)}`, { text: change ?? "—" }),
    ]))),
  ]);
}

function grades(grading) {
  if (!grading) return el("p.skill-evals-muted", { text: t("Not graded yet") });
  return el("ul.skill-evals-grades", {}, (grading.expectations || []).map((row) => el(`li.${row.passed ? "pass" : "fail"}`, {}, [
    el("span.skill-evals-verdict", { text: row.passed ? t("Passed") : t("Failed") }),
    el("span", { text: row.text }),
    row.evidence ? el("blockquote", { text: row.evidence }) : null,
  ])));
}

function files(ctx, iteration, name, config, run) {
  return (run.files || []).filter((item) => !item.input).map((item) => {
    const url = skillEvalsApi.fileUrl(ctx.client, ctx.ref, { iteration, case: name, config, run: run.folder, name: item.name });
    if (item.kind === "image") return el("figure.skill-evals-image", {}, [el("img", { src: url, alt: item.name, loading: "lazy" }),
      el("figcaption", { text: item.name })]);
    if (item.preview !== undefined) return el("details.skill-evals-file-view", { open: true }, [
      el("summary", { text: item.name }), el("pre", { text: item.preview })]);
    return el("a.skill-evals-download", { href: url, download: item.name, text: t("Download {name}", { name: item.name }) });
  });
}

function runView(ctx, iteration, name, config, run, many) {
  const timing = run.timing || {};
  const facts = [
    many ? t("Run {number}", { number: run.run }) : null,
    timing.total_duration_seconds !== undefined ? seconds(timing.total_duration_seconds) : null,
    timing.total_tokens ? t("{count} tokens", { count: timing.total_tokens }) : null,
    timing.status && timing.status !== "finished" ? timing.status : null,
  ].filter(Boolean);
  return el("div.skill-evals-run", {}, [
    el("div.skill-evals-run-facts", { text: facts.join(" · ") }),
    timing.error ? el("p.skill-evals-issue.error", { text: timing.error }) : null,
    timing.refused_tools?.length ? el("p.skill-evals-muted", { text: t("Refused (nobody could answer): {tools}", { tools: timing.refused_tools.join(", ") }) }) : null,
    el("pre.skill-evals-answer", { text: run.response || t("(no final answer)") }),
    ...files(ctx, iteration, name, config, run),
    grades(run.grading),
  ]);
}

function comparisons(item) {
  return item.comparisons.map(({ comparison, analysis }) => {
    if (!comparison) return null;
    const side = comparison.winner_side;
    const title = side ? t("Blind judge's choice: {config} (iteration {iteration})", { config: configLabel(side.config), iteration: side.iteration })
      : t("Blind judge: a tie");
    return el("details.skill-evals-comparison", {}, [
      el("summary", { text: title }),
      el("p", { text: comparison.reasoning }),
      analysis?.improvement_suggestions?.length ? el("ul", {}, analysis.improvement_suggestions.map((row) =>
        el("li", { text: row.priority ? `[${row.priority}] ${row.suggestion}` : row.suggestion }))) : null,
    ]);
  });
}

function caseView(ctx, view, item) {
  const note = el("textarea.skill-evals-note", { rows: 2, value: view.feedback[item.name] || "",
    placeholder: t("Your note on this case: what is wrong, what you expected") });
  const saveNote = el("button.button.small", { text: t("Save the note"), onclick: async () => {
    try {
      view.feedback = (await skillEvalsApi.feedback(ctx.client, ctx.ref, view.iteration, item.name, note.value)).feedback;
      showToast(t("Note saved"));
    } catch (error) { showToast(error.message, { error: true }); }
  } });
  const [first, second] = view.configs;
  const compare = second && item.runs[first]?.length && item.runs[second]?.length ? el("button.button.small", {
    text: t("Blind comparison"), title: t("A judge model compares the two outputs without knowing which is which"),
    onclick: () => ctx.start(() => skillEvalsApi.compare(ctx.client, ctx.ref, item.name, { iteration: view.iteration, config: first },
      { iteration: view.iteration, config: second }, ctx.model)),
  }) : null;
  return el("section.skill-evals-case-review", {}, [
    el("h3", { text: item.name }),
    el("pre.skill-evals-prompt-view", { text: item.prompt }),
    item.expected_outcome ? el("p.skill-evals-expected", { text: t("Expected: {outcome}", { outcome: item.expected_outcome }) }) : null,
    el("div.skill-evals-side", { style: `--columns: ${Math.max(1, view.configs.length)}` }, view.configs.map((config) => {
      const runs = item.runs[config] || [];
      return el("div.skill-evals-config", {}, [
        el("h4", { text: configLabel(config) }),
        ...(runs.length ? runs.map((run) => runView(ctx, view.iteration, item.name, config, run, runs.length > 1))
          : [el("p.skill-evals-muted", { text: t("This configuration has not run yet") })]),
      ]);
    })),
    ...comparisons(item),
    el("div.skill-evals-note-row", {}, [note, el("div.skill-evals-actions", {}, [saveNote, compare])]),
  ]);
}

function draftView(ctx, view) {
  const draft = view.improve;
  if (!draft) return null;
  const apply = el("button.button.primary", { text: t("Apply as the new version"), disabled: !ctx.data.skill.editable, onclick: async () => {
    const yes = await confirmDialog(t("Save the improved skill?"),
      t("This writes {path}. The version it replaces is kept: the skills editor's Versions can put it back.", { path: ctx.data.skill.path }),
      t("Apply"));
    if (!yes) return;
    try {
      const saved = await skillEvalsApi.apply(ctx.client, ctx.ref, { description: draft.description, body: draft.body }, draft.base_hash, true);
      showToast(t("Saved: a new iteration starts, run the cases again to compare"));
      await ctx.refresh();
      ctx.show("cases", { iteration: saved.iteration });
    } catch (error) { showToast(error.message, { error: true }); }
  } });
  return el("section.skill-evals-draft", {}, [
    el("h3", { text: t("Improved draft") }),
    draft.changes?.length ? el("ul", {}, draft.changes.map((text) => el("li", { text }))) : null,
    el("div.skill-evals-side", { style: "--columns: 2" }, [
      el("div.skill-evals-config", {}, [el("h4", { text: t("Current version") }), el("pre.skill-evals-skill-text", { text: view.skill_text })]),
      el("div.skill-evals-config", {}, [el("h4", { text: t("Draft") }), el("pre.skill-evals-skill-text", { text: draft.text })]),
    ]),
    apply,
  ]);
}

export async function renderReview(ctx, panel) {
  const iterations = ctx.data.iterations.filter((row) => row.ran);
  if (!iterations.length) {
    panel.append(el("p.skill-evals-empty", { text: t("Run the test cases first: their results are reviewed here.") }));
    return;
  }
  const number = iterations.some((row) => row.number === ctx.iteration) ? ctx.iteration : iterations.at(-1).number;
  ctx.iteration = number;
  const picker = el("select", { "aria-label": t("Iteration") }, iterations.map((row) => el("option", { value: String(row.number),
    text: t("Iteration {number}: {rate} with the skill", { number: row.number, rate: percent(row.pass_rates.with_skill) }) })));
  picker.value = String(number);
  picker.addEventListener("change", () => ctx.show("review", { iteration: Number(picker.value) }));
  let view;
  try { view = await skillEvalsApi.iteration(ctx.client, ctx.ref, number); } catch (error) {
    panel.append(el("p.skill-evals-issue.error", { text: error.message }));
    return;
  }
  const model = modelPicker(ctx.data, ctx.model);
  model.addEventListener("change", () => { ctx.model = model.value; });
  const improve = el("button.button", { text: t("Improve the skill"), disabled: !ctx.data.skill.editable,
    title: t("The model drafts a new version from your notes and the failed checks"),
    onclick: () => ctx.start(() => skillEvalsApi.improve(ctx.client, ctx.ref, number, model.value)) });
  const notes = view.benchmark?.notes || [];
  appendChildren(panel, [
    el("div.skill-evals-row", {}, [picker, model, improve]),
    benchmarkTable(view.benchmark, view.configs),
    notes.length ? el("ul.skill-evals-observations", {}, notes.map((text) => el("li", { text }))) : null,
    draftView(ctx, view),
    ...view.cases.map((item) => caseView(ctx, view, item)),
  ]);
}
