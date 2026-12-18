// @ts-check
/**
 * The return card of away mode (SG-9): everything held while the user was away, in one batch
 * (engine/agents/away/desk.py; loaded by away_banner.js only when something waits).
 *
 *   a question   its options with the RECOMMENDED one preselected and badged, why it matters and what waits for it,
 *                a free-text "Other"
 *   an action    what it would do (the dialog's summary, warning and arguments); Allow or Deny, never preselected: a
 *                risky action is decided only by the user (a deletion asks once more, with its preview)
 *
 * "Send answers" (once every question has an answer and every action a decision) posts them
 * (POST /api/chat/{id}/away/answers): the engine approves each allowed action once, for exactly its call, and gives
 * the message the chat sends next, which resumes the work. "Discard all" drops everything and sends nothing.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

/**
 * @param {any} item  a held question
 * @param {Map<string, Set<string>>} picked
 * @param {Map<string, HTMLInputElement>} others
 * @param {() => void} refresh
 */
function questionBlock(item, picked, others, refresh) {
  const options = Array.isArray(item.options) ? item.options : [];
  const chosen = new Set(Number.isInteger(item.recommended) && options[item.recommended]
    ? [String(options[item.recommended].label)] : []);
  picked.set(item.id, chosen);
  const buttons = options.map((/** @type {any} */ option, /** @type {number} */ index) => {
    const label = String(option.label || "");
    const button = el(`button.choice-chip${index === item.recommended ? ".recommended" : ""}${chosen.has(label) ? ".selected" : ""}`, {
      type: "button", "aria-pressed": String(chosen.has(label)),
      onclick: () => {
        if (chosen.has(label)) chosen.delete(label);
        else {
          if (!item.multi) chosen.clear();
          chosen.add(label);
        }
        buttons.forEach((node, i) => {
          const on = chosen.has(String(options[i].label || ""));
          node.classList[on ? "add" : "remove"]("selected");
          node.setAttribute("aria-pressed", String(on));
        });
        refresh();
      },
    }, [el("span", { text: label }), index === item.recommended ? el("span.choice-badge", { text: t("Recommended") }) : null]);
    return button;
  });
  const other = /** @type {HTMLInputElement} */ (el("input.choice-other", {
    type: "text", placeholder: t("Other…"), "aria-label": t("Other…"), oninput: () => refresh() }));
  others.set(item.id, other);
  return el("div.away-item.away-question", {}, [
    el("div.away-item-title", { text: String(item.question || "") }),
    item.why ? el("div.away-note", { text: t("Why it matters: {text}", { text: item.why }) }) : null,
    item.blocks ? el("div.away-note", { text: t("Waiting on it: {text}", { text: item.blocks }) }) : null,
    el("div.choice-options", {}, options.map((/** @type {any} */ option, /** @type {number} */ index) => el("div.choice-option", {}, [
      buttons[index], option.description ? el("div.choice-description", { text: String(option.description) }) : null]))),
    other,
  ]);
}

/**
 * @param {any} item  a held action
 * @param {Map<string, boolean>} decisions
 * @param {() => void} refresh
 */
function actionBlock(item, decisions, refresh) {
  const allow = el("button.button.small.away-allow", { type: "button", text: t("Allow"), "aria-pressed": "false" });
  const deny = el("button.button.small.away-deny", { type: "button", text: t("Deny"), "aria-pressed": "false" });
  const choose = (/** @type {boolean} */ value) => {
    decisions.set(item.id, value);
    allow.classList[value ? "add" : "remove"]("selected");
    deny.classList[value ? "remove" : "add"]("selected");
    allow.setAttribute("aria-pressed", String(value));
    deny.setAttribute("aria-pressed", String(!value));
    refresh();
  };
  allow.addEventListener("click", () => choose(true));
  deny.addEventListener("click", () => choose(false));
  const args = item.arguments && Object.keys(item.arguments).length ? JSON.stringify(item.arguments, null, 2) : "";
  return el("div.away-item.away-action", {}, [
    el("div.away-item-title", { text: String(item.summary || item.tool || "") }),
    el("div.away-note", { text: String(item.tool || "") }),
    item.warning ? el("div.away-warning", { text: String(item.warning) }) : null,
    item.kind === "destructive" ? el("div.away-warning", { text: t("A deletion: it asks once more, with its preview.") }) : null,
    args ? el("details.away-args", {}, [el("summary", { text: t("Details") }), el("pre", { text: args })]) : null,
    el("div.away-decision", {}, [allow, deny]),
  ]);
}

/**
 * @param {string} conversationId
 * @param {any[]} items  what GET /api/chat/{id}/away returned
 * @param {{client: any, send: (text: string) => void, done: () => void}} handlers
 * @returns {HTMLElement}
 */
export function renderAwayCard(conversationId, items, { client, send, done }) {
  /** @type {Map<string, Set<string>>} */
  const picked = new Map();
  /** @type {Map<string, HTMLInputElement>} */
  const others = new Map();
  /** @type {Map<string, boolean>} */
  const decisions = new Map();
  const questions = items.filter((item) => item.kind === "question");
  const actions = items.filter((item) => item.kind !== "question");
  const answerOf = (/** @type {any} */ item) => {
    const typed = String(others.get(item.id)?.value || "").trim();
    return [...(picked.get(item.id) || []), ...(typed ? [typed] : [])];
  };
  const sendButton = el("button.button.accent.away-send", { type: "button", text: t("Send answers"), disabled: true });
  const refresh = () => {
    sendButton.disabled = questions.some((item) => !answerOf(item).length) || actions.some((item) => !decisions.has(item.id));
  };
  const post = async (/** @type {boolean} */ discard) => {
    sendButton.disabled = true;
    const answers = Object.fromEntries(questions.map((item) => [item.id, answerOf(item)]));
    try {
      const result = await client.request(`/api/chat/${encodeURIComponent(conversationId)}/away/answers`, {
        method: "POST", body: { answers, decisions: Object.fromEntries(decisions), discard } });
      if (!discard && result?.message) send(result.message);
      done();
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
      refresh();
    }
  };
  sendButton.addEventListener("click", () => post(false));
  const card = el("section.away-card", { "aria-label": t("While you were away") }, [
    el("div.away-card-header", {}, [el("strong", { text: t("While you were away") })]),
    el("p.away-card-intro", { text: t("{count} questions and actions waited for you. The recommended answers are preselected: check them, then send.", { count: items.length }) }),
    ...questions.map((item) => questionBlock(item, picked, others, refresh)),
    ...actions.map((item) => actionBlock(item, decisions, refresh)),
    el("div.away-card-actions", {}, [
      sendButton,
      el("button.button.away-discard", { type: "button", text: t("Discard all"), onclick: () => post(true) }),
    ]),
  ]);
  refresh();
  return card;
}
