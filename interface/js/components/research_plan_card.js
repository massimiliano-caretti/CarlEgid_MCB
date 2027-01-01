/**
 * The research plan card (UNS-14): the plan of a deep research, shown BEFORE anything is searched
 * (engine/agents/specialists/research_turn.py, or a deep_research the model chose with agent.research_review_plan on).
 * Loaded on demand by turn_views.js the first time a chat shows such a card, with its own stylesheet and translations
 * (i18n/pages/research_plan): nothing of it at start-up.
 *
 *   Searches   edit each one, move it up or down (buttons, or Alt+Up / Alt+Down in its field), remove it, add one
 *              (the button, or Enter in a field adds one below it)
 *   Depth      normal / deep
 *   Sites      only these sites (empty: any site) and never these sites, as patterns; the engine-wide blocked sites
 *              are shown and always apply; "Save these sites as my defaults" saves them for every later research
 *   Run        "Run as it is" runs the plan exactly as proposed (one click); "Run this plan" runs it as edited;
 *              "Plan again" asks for a new plan of the same question with the sites shown
 * A run sends the "carlegid:research" event: chat_controller.js sends the turn with the plan (research field).
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { appendChildren, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const STYLE_ID = "research-plan-style";
const MAX_QUERIES = 12;
const SITE_HINT = "example.com, *.example.com, example.com/blog, .gov";

/** The stylesheet, inserted once (a failure leaves the card unstyled, never broken). */
function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/research_plan.css", onload: resolve, onerror: resolve }));
  });
}

/** Site patterns of a text field: one per line or separated by commas / spaces. */
export function sitesOf(text) {
  return [...new Set(String(text || "").split(/[\s,]+/).map((item) => item.trim()).filter(Boolean))];
}

const sameList = (a, b) => a.length === b.length && a.every((item, index) => item === b[index]);

/** The plan the user left on the card: {queries, depth, allow, block}, with the searches trimmed and non-empty. */
export function planOf(state) {
  return {
    question: state.question.trim(), queries: state.queries.map((query) => query.trim()).filter(Boolean),
    depth: state.depth, allow: sitesOf(state.allowText), block: sitesOf(state.blockText),
  };
}

/** True when the plan differs from the one proposed. */
export function isEdited(state, original) {
  const plan = planOf(state);
  return plan.question !== original.question || plan.depth !== original.depth || !sameList(plan.queries, original.queries)
    || !sameList(plan.allow, original.allow) || !sameList(plan.block, original.block);
}

/** The `research` field of the chat request for a run of this plan. */
export function runRequest(plan, cardId, edited) {
  return { step: "run", question: plan.question, queries: plan.queries, depth: plan.depth,
    allow_sites: plan.allow, block_sites: plan.block, edited, card_id: cardId };
}

function send(text, research) {
  document.dispatchEvent(new CustomEvent("carlegid:research", { detail: { text, research } }));
}

function queryRow(state, index, redraw) {
  const input = el("input.research-query-input", { type: "text", value: state.queries[index], maxlength: 300,
    "aria-label": t("Search {number}", { number: index + 1 }) });
  input.addEventListener("input", () => { state.queries[index] = input.value; state.onChange(); });
  const move = (step) => {
    const target = index + step;
    if (target < 0 || target >= state.queries.length) return;
    [state.queries[index], state.queries[target]] = [state.queries[target], state.queries[index]];
    redraw(target);
  };
  input.addEventListener("keydown", (event) => {
    if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
      event.preventDefault();
      move(event.key === "ArrowUp" ? -1 : 1);
    } else if (event.key === "Enter" && !event.isComposing && state.queries.length < MAX_QUERIES) {
      event.preventDefault();
      state.queries.splice(index + 1, 0, "");
      redraw(index + 1);
    }
  });
  const button = (text, label, action, disabled) => el("button.button.research-query-button", {
    type: "button", text, title: label, "aria-label": label, disabled, onclick: action });
  return el("li.research-query", {}, [
    input,
    button("↑", t("Move up"), () => move(-1), index === 0),
    button("↓", t("Move down"), () => move(1), index === state.queries.length - 1),
    button("×", t("Remove"), () => { state.queries.splice(index, 1); redraw(Math.min(index, state.queries.length - 1)); },
      state.queries.length <= 1),
  ]);
}

function sitesField(label, text, onInput) {
  const area = el("textarea.research-sites-input", { rows: 2, value: text, placeholder: SITE_HINT, spellcheck: false });
  area.addEventListener("input", () => onInput(area.value));
  return el("label.research-sites-field", {}, [el("span", { text: label }), area]);
}

/** Fills the card's element (created by turn_views.js) once its stylesheet and translations are there. */
export async function fillCard(box, file, client) {
  await Promise.all([loadStyle(), loadPageCatalog("research_plan")]);
  const original = {
    question: String(file.question || ""), queries: [...(file.queries || [])].map(String), depth: file.depth === "deep" ? "deep" : "normal",
    allow: [...(file.allow_sites || [])], block: [...(file.block_sites || [])],
  };
  const state = {
    question: original.question, queries: [...original.queries], depth: original.depth,
    allowText: original.allow.join("\n"), blockText: original.block.join("\n"), saveDefaults: false, onChange: () => {},
  };
  const status = el(`span.research-plan-status${file.status === "ran" ? ".ran" : ""}`, { text: file.status === "ran" ? t("Ran") : t("Not run yet") });
  const list = el("ol.research-queries");
  const add = el("button.button.research-add", { type: "button", text: t("Add a search") });
  const runEdited = el("button.button", { type: "button", text: t("Run this plan") });
  const redraw = (focus = -1) => {
    list.replaceChildren(...state.queries.map((_, index) => queryRow(state, index, redraw)));
    add.disabled = state.queries.length >= MAX_QUERIES;
    state.onChange();
    if (focus >= 0) list.querySelectorAll?.("input")[focus]?.focus();
  };
  state.onChange = () => { runEdited.disabled = !isEdited(state, original) || !planOf(state).queries.length; };
  add.addEventListener("click", () => { state.queries.push(""); redraw(state.queries.length - 1); });

  const question = el("input.research-question", { type: "text", value: state.question, maxlength: 2000, "aria-label": t("Question") });
  question.addEventListener("input", () => { state.question = question.value; state.onChange(); });
  const depth = el("select.profile-select", { "aria-label": t("Depth") }, [
    el("option", { value: "normal", text: t("Normal"), selected: state.depth === "normal" }),
    el("option", { value: "deep", text: t("Deep (more sources, slower)"), selected: state.depth === "deep" }),
  ]);
  depth.addEventListener("change", () => { state.depth = depth.value; state.onChange(); });
  const save = el("input", { type: "checkbox" });
  save.addEventListener("change", () => { state.saveDefaults = save.checked; });

  const buttons = [];
  const run = async (plan, edited) => {
    if (appState.get("busy")) { showToast(t("Wait for CarlEgid to finish answering")); return; }
    if (!plan.queries.length || !plan.question) { showToast(t("The plan needs a question and at least one search"), { error: true }); return; }
    if (state.saveDefaults) {
      try {
        await client.request("/api/research/sites", { method: "PUT", body: { allow: plan.allow, block: plan.block } });
      } catch (error) {
        showToast(t("Sites not saved: {error}", { error: error.message }), { error: true });
        return;
      }
    }
    buttons.forEach((button) => { button.disabled = true; });
    status.textContent = t("Running...");
    send(plan.question, runRequest(plan, file.id, edited));
  };
  const asIs = el("button.button.accent", { type: "button", text: t("Run as it is"), onclick: () => run(original, false) });
  runEdited.addEventListener("click", () => run(planOf(state), true));
  const again = el("button.button", { type: "button", text: t("Plan again"), onclick: () => {
    const plan = planOf(state);
    if (!plan.question) return;
    send(plan.question, { step: "plan", question: plan.question, depth: plan.depth, allow_sites: plan.allow, block_sites: plan.block });
  } });
  buttons.push(asIs, runEdited, again);

  const engineBlocked = (file.engine_blocked || []).length
    ? el("p.muted", { text: t("Always blocked here: {sites}", { sites: file.engine_blocked.join(", ") }) }) : null;
  box.replaceChildren();
  appendChildren(box, [
    el("div.research-plan-header", {}, [el("strong", { text: t("Research plan") }), status]),
    el("p.muted", { text: t("Nothing has been searched yet: change the plan if you like, then run it.") }),
    el("label.research-field", {}, [el("span", { text: t("Question") }), question]),
    el("div.research-field", {}, [el("span", { text: t("Searches") }), list, add]),
    el("label.research-field.research-depth", {}, [el("span", { text: t("Depth") }), depth]),
    el("div.research-sites", {}, [
      sitesField(t("Only these sites (empty: every site)"), state.allowText, (value) => { state.allowText = value; state.onChange(); }),
      sitesField(t("Never these sites"), state.blockText, (value) => { state.blockText = value; state.onChange(); }),
    ]),
    el("p.muted.research-sites-hint", { text: t("One per line or separated by commas: {examples}. *.site = its subdomains only; site/path = only that part of the site.", { examples: SITE_HINT }) }),
    engineBlocked,
    el("label.checkbox-row", {}, [save, t("Save these sites as my defaults")]),
    el("div.research-plan-actions", {}, buttons),
  ]);
  redraw();
}
