/**
 * The Skill Creator's "Trigger" tab (SKC-2): would a turn offer this skill for a request? Measured on CarlEgid's real
 * trigger (the turn's own search: the embedding of the name and description against the request, the threshold, the
 * other skills competing), no chat model per request.
 *
 *   requests     about 20 written by the model (half should offer the skill, half are near misses) or by the owner,
 *                reviewed and saved here
 *   measure      the accuracy of the current description (or of one typed here), request by request
 *   improve      the description loop: 60 % of the requests to learn from, 40 % held out; up to 5 rounds; the best
 *                by the held-out score, shown before / after, applied only on the owner's click (through the
 *                skills editor's save, the old version kept)
 */

import { mark, t } from "../i18n/index.js";
import { appendChildren, el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEvalsApi } from "./skill_evals_api.js";
import { modelPicker, percent } from "./skill_evals.js";

const MAX_DESCRIPTION = 1024;
export const CRITERIA = { listed: mark("Listed among the turn's skills"), inlined: mark("Its instructions put in the prompt") };
const NOTES = {
  skill_folders_off: mark("Skill folders are switched off (agent.portable_skills): no turn offers this skill"),
  not_model_invocable: mark("The skill is for the user only (disable-model-invocation): no turn offers it by itself"),
  no_embeddings: mark("The embedding model is not available now: only a request that names the skill selects it"),
};

function queryRow(item) {
  const text = el("input.skill-evals-query", { value: item.query || "", "aria-label": t("Request") });
  const wanted = el("input", { type: "checkbox", checked: item.should_trigger !== false, "aria-label": t("Should offer the skill") });
  const row = el("div.skill-evals-query-row", {}, [
    text,
    el("label.skill-evals-check", {}, [wanted, el("span", { text: t("Should offer it") })]),
    el("button.button.small", { text: t("Remove"), onclick: () => row.remove() }),
  ]);
  row.value = () => ({ query: text.value.trim(), should_trigger: Boolean(wanted.checked) });
  return row;
}

function verdicts(rows) {
  return el("ul.skill-evals-verdicts", {}, rows.map((row) => el(`li.${row.pass ? "pass" : "fail"}`, {}, [
    el("span.skill-evals-verdict", { text: row.pass ? t("Right") : t("Wrong") }),
    el("span", { text: row.query }),
    el("span.skill-evals-muted", { text: [
      row.should_trigger ? t("should offer it") : t("should not"),
      row.triggered ? t("offered") : t("not offered"),
      row.score === null || row.score === undefined ? "" : t("similarity {score}", { score: Number(row.score).toFixed(2) }),
    ].filter(Boolean).join(" · ") }),
  ])));
}

function attemptsTable(loop) {
  return el("table.skill-evals-bench", {}, [
    el("thead", {}, [el("tr", {}, [el("th", { text: t("Round") }), el("th", { text: t("Learned from") }),
      el("th", { text: t("Held out") }), el("th", { text: t("Description") })])]),
    el("tbody", {}, loop.attempts.map((row) => el(`tr${row.round === loop.best.round ? ".chosen" : ""}`, {}, [
      el("td", { text: String(row.round) }), el("td", { text: percent(row.train_accuracy) }),
      el("td", { text: percent(row.test_accuracy) }), el("td.skill-evals-description-cell", { text: row.description }),
    ]))),
  ]);
}

function loopView(ctx) {
  const loop = ctx.data.optimization;
  if (!loop) return null;
  const changed = loop.improved && loop.best.description !== ctx.data.skill.description;
  const apply = changed && ctx.data.skill.editable ? el("button.button.primary", { text: t("Apply the new description"), onclick: async () => {
    const yes = await confirmDialog(t("Save the new description?"),
      t("This writes {path}. The version it replaces is kept: the skills editor's Versions can put it back.", { path: ctx.data.skill.path }),
      t("Apply"));
    if (!yes) return;
    try {
      await skillEvalsApi.applyDescription(ctx.client, ctx.ref, loop.best.description, ctx.data.skill.base_hash, true);
      showToast(t("Description saved"));
      await ctx.refresh();
      ctx.show("triggers");
    } catch (error) { showToast(error.message, { error: true }); }
  } }) : null;
  return el("section.skill-evals-loop", {}, [
    el("h3", { text: t("Description loop") }),
    el("div.skill-evals-side", { style: "--columns: 2" }, [
      el("div.skill-evals-config", {}, [
        el("h4", { text: t("Before: {rate} on the held-out requests", { rate: percent(loop.before.test_accuracy) }) }),
        el("p", { text: loop.before.description })]),
      el("div.skill-evals-config", {}, [
        el("h4", { text: t("Best: {rate} on the held-out requests", { rate: percent(loop.best.test_accuracy) }) }),
        el("p", { text: loop.best.description })]),
    ]),
    loop.improved ? null : el("p.skill-evals-muted", { text: t("No proposal did better than the description as it is.") }),
    attemptsTable(loop),
    apply,
  ]);
}

export function renderTriggers(ctx, panel) {
  const data = ctx.data;
  const list = el("div.skill-evals-queries");
  for (const item of data.queries) list.append(queryRow(item));
  const values = () => [...list.children].map((row) => row.value()).filter((item) => item.query);
  const model = modelPicker(data, ctx.model);
  model.addEventListener("change", () => { ctx.model = model.value; });
  const criterion = el("select", { "aria-label": t("Counts as offered when") },
    Object.entries(CRITERIA).map(([value, label]) => el("option", { value, text: t(label) })));
  criterion.value = "listed";
  const description = el("textarea.skill-evals-candidate", { rows: 3, value: data.skill.description, maxLength: MAX_DESCRIPTION,
    "aria-label": t("Description to measure") });
  const result = el("div.skill-evals-measure");
  const rounds = el("input.skill-evals-number", { type: "number", min: 1, max: data.settings.rounds, value: String(data.settings.rounds),
    "aria-label": t("Rounds") });
  const save = async () => {
    try {
      const saved = (await skillEvalsApi.saveQueries(ctx.client, ctx.ref, values())).queries;
      ctx.data.queries = saved;
      return saved;
    } catch (error) { showToast(error.message, { error: true }); return null; }
  };
  const measure = async () => {
    if (!(await save())) return;
    result.replaceChildren(el("p.skill-evals-muted", { text: t("Measuring the requests...") }));
    try {
      const found = await skillEvalsApi.measure(ctx.client, ctx.ref, description.value, criterion.value);
      result.replaceChildren(
        el("p.skill-evals-score", { text: t("{passed} of {total} right ({rate})", { passed: found.passed, total: found.total, rate: percent(found.accuracy) }) }),
        ...found.notes.map((note) => el("p.skill-evals-issue.warning", { text: t(NOTES[note] || note) })),
        verdicts(found.rows),
      );
    } catch (error) { result.replaceChildren(el("p.skill-evals-issue.error", { text: error.message })); }
  };
  const counts = el("span.skill-evals-muted");
  const recount = () => {
    const found = values();
    const yes = found.filter((item) => item.should_trigger).length;
    counts.textContent = t("{yes} should offer it, {no} should not", { yes, no: found.length - yes });
  };
  list.addEventListener("change", recount);
  recount();
  appendChildren(panel, [
    el("p.skill-evals-hint", { text: t("Measured on CarlEgid's real trigger: the search a turn makes, with embeddings only, no chat model for each request.") }),
    el("div.skill-evals-row", {}, [
      el("button.button", { text: t("Write requests with the model"), onclick: () => ctx.start(() => skillEvalsApi.generate(ctx.client, ctx.ref, model.value, 20)) }),
      el("button.button", { text: t("Add a request"), onclick: () => { list.append(queryRow({ query: "", should_trigger: true })); recount(); } }),
      el("button.button", { text: t("Save the requests"), onclick: async () => { if (await save()) showToast(t("Requests saved")); } }),
      counts,
    ]),
    list,
    el("h3", { text: t("Measure") }),
    el("div.skill-evals-row", {}, [criterion, el("button.button", { text: t("Measure now"), onclick: measure })]),
    description,
    result,
    el("h3", { text: t("Improve the description") }),
    el("div.skill-evals-row", {}, [
      model, rounds,
      el("button.button.primary", { text: t("Start the loop"), onclick: async () => {
        if (!(await save())) return;
        ctx.start(() => skillEvalsApi.optimize(ctx.client, ctx.ref, model.value, Number(rounds.value) || 5, criterion.value));
      } }),
    ]),
    el("p.skill-evals-hint", { text: t("60% of the requests teach the model, 40% stay hidden from it: the best description is the one that does best on the hidden ones.") }),
    loopView(ctx),
  ]);
}
