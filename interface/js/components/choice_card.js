// @ts-check
/**
 * The card of an ask_user question with its full data (engine/tools/orchestration/ask_user.py, `questions` on the
 * "choices" attachment): the recommended option first with its badge, a one-line description and an optional preview
 * under each option, a free-text "Other" answer for every question.
 *
 *   one single-choice question  a click on an option sends its label at once; "Other" + Enter sends the text
 *   several questions / multi   options toggle (one per question, or several with multi), "Send answers" sends one
 *                               "question → answer, answer" line per question once every question has an answer
 *
 * A card without `questions` (older chats, follow-up suggestions) is drawn by turn_views.js as plain chips.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const RECOMMENDED = mark("Recommended");
const OTHER = mark("Other…");
const SEND = mark("Send answers");

// ---------------------------------------------------------------------------
// The answer message
// ---------------------------------------------------------------------------

/**
 * The text sent for the chosen answers: the bare answer for one question, otherwise one line per question.
 * @param {{question: string}[]} questions
 * @param {string[][]} answers  the answers of each question, same order
 */
export function answerText(questions, answers) {
  if (questions.length === 1) return answers[0].join(", ");
  return questions.map((q, index) => `${q.question} → ${answers[index].join(", ")}`).join("\n");
}

// ---------------------------------------------------------------------------
// An older card: options with previews (agent.ask_user_previews), a snippet under each button
// ---------------------------------------------------------------------------

/**
 * @param {any} file
 * @param {(text: string) => void} [onChoice]
 */
function renderPreviewChips(file, onChoice) {
  const previews = Array.isArray(file.previews) ? file.previews : [];
  if (!previews.some((text) => String(text || "").trim())) return null;
  return el("div.choice-chips.with-previews", {}, (file.options || []).map((/** @type {string} */ option, index) =>
    el("div.choice-option", {}, [
      el("button.choice-chip", { text: option, onclick: () => onChoice && onChoice(option) }),
      String(previews[index] || "").trim() ? el("pre.choice-preview", { text: String(previews[index]) }) : null,
    ])));
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

/**
 * The card of a "choices" attachment, or null for the plain chips that turn_views.js draws (no questions, no previews).
 * @param {any} file  the "choices" attachment
 * @param {(text: string) => void} [onChoice]  sends the answer as the next user message
 * @returns {HTMLElement | null}
 */
export function renderChoiceCard(file, onChoice) {
  /** @type {any[]} */
  const questions = (Array.isArray(file.questions) ? file.questions : []).filter((q) => q && q.question);
  if (!questions.length) return renderPreviewChips(file, onChoice);
  const instant = questions.length === 1 && !questions[0].multi;
  /** @type {Set<string>[]} */
  const picked = questions.map(() => new Set());
  /** @type {HTMLInputElement[]} */
  const others = [];
  /** @type {any[]} */
  const controls = [];                               // every button and input, disabled once the answer is sent
  let sent = false;
  const card = el("div.choice-card");
  const sendButton = el("button.choice-send", { text: t(SEND), disabled: true, onclick: () => submit() });

  const send = (/** @type {string} */ text) => {
    if (sent || !text.trim()) return;
    sent = true;
    card.classList.add("answered");
    controls.forEach((node) => { node.disabled = true; });
    if (onChoice) onChoice(text.trim());
  };
  const answersOf = (/** @type {number} */ index) => {
    const typed = String(others[index]?.value || "").trim();
    return [...picked[index], ...(typed ? [typed] : [])];
  };
  const refresh = () => { sendButton.disabled = sent || questions.some((_, index) => !answersOf(index).length); };
  const submit = () => { if (!sendButton.disabled) send(answerText(questions, questions.map((_, i) => answersOf(i)))); };

  questions.forEach((question, qIndex) => {
    const options = Array.isArray(question.options) ? question.options : [];
    const buttons = options.map((/** @type {any} */ option, index) => {
      const label = String(option.label || "");
      const recommended = index === question.recommended;
      const button = el(`button.choice-chip${recommended ? ".recommended" : ""}`, {
        onclick: () => {
          if (instant) return send(label);
          const chosen = picked[qIndex];
          if (chosen.has(label)) chosen.delete(label);
          else {
            if (!question.multi) chosen.clear();
            chosen.add(label);
          }
          buttons.forEach((node, i) => node.classList.toggle("selected", chosen.has(String(options[i].label || ""))));
          refresh();
        },
      }, [el("span", { text: label }), recommended ? el("span.choice-badge", { text: t(RECOMMENDED) }) : null]);
      controls.push(button);
      return button;
    });
    const other = /** @type {HTMLInputElement} */ (el("input.choice-other", {
      type: "text", placeholder: t(OTHER), "aria-label": t(OTHER),
      oninput: () => refresh(),
      onkeydown: (/** @type {KeyboardEvent} */ event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        if (instant) send(other.value);
        else submit();
      },
    }));
    others.push(other);
    controls.push(other);
    card.append(el("div.choice-question", {}, [
      question.header ? el("span.choice-header", { text: String(question.header) }) : null,
      questions.length > 1 ? el("div.choice-question-text", { text: String(question.question) }) : null,
      el("div.choice-options", {}, options.map((/** @type {any} */ option, index) => el("div.choice-option", {}, [
        buttons[index],
        option.description ? el("div.choice-description", { text: String(option.description) }) : null,
        String(option.preview || "").trim() ? el("pre.choice-preview", { text: String(option.preview) }) : null,
      ]))),
      other,
    ]));
  });
  if (!instant) {
    controls.push(sendButton);
    card.append(sendButton);
  }
  refresh();
  return card;
}
