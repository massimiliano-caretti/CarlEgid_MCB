/**
 * "Here is what I understood" card (Intent Contract, engine/agents/intent/contract.py).
 *
 * At the start of a long task the engine emits an attachment of kind "intent"
 * {goal, action, constraints, assumptions, unknowns, format}: a compact, collapsible summary of how the request was
 * understood. Unknowns are highlighted (open when there are some). It never blocks the turn: "Correct" only puts a
 * prefilled "Correction: ..." text in the composer (the user completes and sends it; nothing is sent by itself).
 * Without onCorrect (shared chat, read-only view) the card is read-only.
 * Every field comes from the model: always rendered as text (never as HTML), items may be plain strings or engine
 * texts with their msg() template ({text, key, params}).
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

const MAX_ITEMS = 8;
const MAX_CHARS = 400;

const ACTION_LABELS = {
  answer: mark("answer"), explain: mark("explain"), research: mark("research"), plan: mark("plan"),
  create: mark("create"), modify: mark("modify"), act_outside: mark("act outside this computer"),
};
const FORMAT_LABELS = {
  command_only: mark("only the command, no explanation"), one_line: mark("one line"), table: mark("a table"),
  no_explanations: mark("no explanations"), full_file: mark("the whole file"),
};

/** Plain text of one item: a string, a number or an engine text {text, key, params}; "" for anything else. */
function itemText(item) {
  let text = "";
  if (typeof item === "string" || typeof item === "number") text = String(item);
  else if (item && typeof item === "object" && (typeof item.text === "string" || typeof item.key === "string")) {
    text = String(tEngine(item.text || "", item.key, item.params) || "");
  }
  text = text.replace(/\s+/g, " ").trim();
  return text.length > MAX_CHARS ? `${text.slice(0, MAX_CHARS - 1)}…` : text;
}

function items(values) {
  return (Array.isArray(values) ? values : []).map(itemText).filter(Boolean).slice(0, MAX_ITEMS);
}

/** Readable answer format: a code of the contract (command_only, max_sentences:N...) or the text as it is. */
export function formatLabel(format) {
  const value = itemText(format);
  if (!value) return "";
  const sentences = /^max_sentences:(\d+)$/.exec(value);
  if (sentences) return sentences[1] === "1" ? t("one sentence") : t("at most {count} sentences", { count: sentences[1] });
  return FORMAT_LABELS[value] ? t(FORMAT_LABELS[value]) : value;
}

function section(title, values, tone = "") {
  if (!values.length) return null;
  return el(`div.intent-section${tone}`, {}, [
    el("div.intent-section-title", { text: title }),
    el("ul.intent-list", {}, values.map((value) => el("li", { text: value }))),
  ]);
}

/**
 * @param {{goal?, action?, constraints?, assumptions?, unknowns?, format?}} card attachment of kind "intent"
 * @param {{ onCorrect?: Function }} context onCorrect(text) puts the text in the composer (absent: read-only card)
 * @returns {HTMLElement|null} null when the card carries nothing to show
 */
export function renderIntentCard(card, context = {}) {
  const goal = itemText(card?.goal);
  const constraints = items(card?.constraints);
  const assumptions = items(card?.assumptions);
  const unknowns = items(card?.unknowns);
  const format = formatLabel(card?.format);
  const actionKey = itemText(card?.action);
  const action = ACTION_LABELS[actionKey] ? t(ACTION_LABELS[actionKey]) : "";
  if (!goal && !constraints.length && !assumptions.length && !unknowns.length && !format) return null;

  const details = el(`details.intent-card${unknowns.length ? ".has-unknowns" : ""}`, { open: unknowns.length > 0 });
  details.append(el("summary", {}, [
    icon(ICONS.hint),
    el("strong", { text: t("Here is what I understood") }),
    unknowns.length ? el("span.intent-badge", { text: t("Open points: {count}", { count: unknowns.length }) }) : null,
    goal ? el("span.intent-goal-line.muted", { text: goal }) : null,
  ]));
  const meta = [
    action ? el("span", { text: t("Action: {action}", { action }) }) : null,
    format ? el("span", { text: t("Answer format: {format}", { format }) }) : null,
  ].filter(Boolean);
  const body = el("div.intent-body", {}, [
    goal ? el("div.intent-goal", {}, [el("span.intent-section-title", { text: t("Goal") }), " ", el("span", { text: goal })]) : null,
    meta.length ? el("div.intent-meta.muted", {}, meta) : null,
    section(t("Constraints"), constraints),
    section(t("Assumptions"), assumptions),
    section(t("Unknowns"), unknowns, ".intent-unknowns"),
  ]);
  if (typeof context.onCorrect === "function") {
    body.append(el("div.intent-actions", {}, [
      el("button.button.small", {
        text: t("Correct"), title: t("Write what I misunderstood (nothing is sent until you press Send)"),
        onclick: () => context.onCorrect(`${t("Correction:")} `),
      }),
    ]));
  }
  details.append(body);
  return details;
}
