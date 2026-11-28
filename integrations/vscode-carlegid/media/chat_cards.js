/**
 * Part of the CarlEgid chat webview (loaded after media/chat_turns.js, before media/chat.js; one global scope, see
 * lib/webview_scripts.js): the behaviour of the cards that ask or learn something, drawn by lib/question_cards.js.
 *
 *   ask_user questions   a single-choice question answers at a click (or Enter in "Other..."); a form of questions
 *                        toggles its options and sends every answer at once; an answered card is locked
 *   "Learned: ..."       the memory_learned event under the answer, with Undo (the extension calls the engine)
 *   proposals            Save / Dismiss, and the state of the proposal read by the extension
 *
 * Entry points used by media/chat.js: showLearned(event), questionCardAction(target, data) for the clicks and
 * questionCardMessage(data) for the messages of the extension.
 */

"use strict";

// ------------------------------------------------------------------ "Learned: ..." and proposals
/** A rule CarlEgid saved from what you said (memory_learned): shown under the answer, with Undo. */
function showLearned(event) {
  const html = R.renderLearnedNotice(event, t);
  if (!html) return;
  const holder = el("div", "learned-holder");
  holder.innerHTML = html;
  holder.learned = event;
  (turn ? turn.body : log).append(holder);
  scrollDown();
}

/** The state of a proposal read by the extension: every card of that proposal is drawn again with it. */
function updateProposal(id, proposal) {
  for (const holder of log.querySelectorAll(".card-holder")) {
    const card = holder.cardData;
    if (!card || card.kind !== "proposal" || card.proposal_id !== id) continue;
    const next = { ...card, status: proposal ? proposal.status || "pending" : "missing" };
    if (proposal && proposal.text) next.text = proposal.text;
    if (proposal && proposal.why) next.why = proposal.why;
    holder.cardData = next;
    holder.innerHTML = R.renderAttachment(next, t);
  }
}

function showUndone(data) {
  const holder = [...log.querySelectorAll(".learned-holder")].find((node) => node.learned && node.learned.memory_id === data.memory_id);
  if (holder) holder.querySelector(".learned-notice").replaceChildren(el("span", "", data.ok ? t("Rule forgotten") : `${t("Error")}: ${data.error || ""}`));
}

// ------------------------------------------------------------------ "Plan first" blocked a change
/** One card above the box while the chat is in Plan mode: turn it off and go on, or stay (never switched by itself). */
function showPlanBlocked(tool) {
  if (!options.planMode || promptBox.querySelector(".card-holder.plan-blocked")) return;
  const holder = el("div", "card-holder plan-blocked");
  holder.innerHTML = R.renderPlanBlocked(tool, t);
  promptBox.append(holder);
  promptBox.hidden = false;
  scrollDown(true);
}

function closePlanBlocked() {
  promptBox.querySelectorAll(".card-holder.plan-blocked").forEach((holder) => holder.remove());
  promptBox.hidden = !promptBox.children.length;
}

// ------------------------------------------------------------------ ask_user questions (v2)
/** Per question of a card: its text and its answers (the options pressed, then the "Other..." text). */
function choiceAnswers(card) {
  return [...card.querySelectorAll(".choice-question")].map((block) => {
    const answers = [...block.querySelectorAll('.choice-chip[aria-pressed="true"]')].map((chip) => chip.dataset.label);
    const other = block.querySelector(".choice-other-input");
    if (other && other.value.trim()) answers.push(other.value.trim());
    return { question: block.dataset.text || "", answers };
  });
}

function refreshChoiceSend(card) {
  const send = card && card.querySelector('[data-action="choices-send"]');
  if (send && !card.classList.contains("answered")) send.disabled = !R.choicesReady(choiceAnswers(card));
}

/** Sends the answer as your message and locks the card: a question is answered once. */
function sendChoiceText(card, text) {
  if (!card || card.classList.contains("answered") || !String(text || "").trim()) return;
  card.classList.add("answered");
  card.querySelectorAll("button, input").forEach((control) => { control.disabled = true; });
  vscode.postMessage({ type: "suggestion", text: String(text).trim() });
}

function sendChoiceForm(card) {
  const answers = choiceAnswers(card);
  if (R.choicesReady(answers)) sendChoiceText(card, R.choiceAnswerText(answers));
}

/** A toggle of a form: single choice presses one option of its question, multiple choice any number. */
function toggleChoice(chip) {
  const card = chip.closest(".choice-card");
  if (!card || card.classList.contains("answered")) return;
  const pressed = chip.getAttribute("aria-pressed") !== "true";
  if (chip.dataset.multi !== "1") {
    chip.closest(".choice-question").querySelectorAll(".choice-chip").forEach((other) => other.setAttribute("aria-pressed", "false"));
  }
  chip.setAttribute("aria-pressed", pressed ? "true" : "false");
  refreshChoiceSend(card);
}

log.addEventListener("input", (event) => {
  if (event.target.classList && event.target.classList.contains("choice-other-input")) refreshChoiceSend(event.target.closest(".choice-card"));
});
log.addEventListener("keydown", (event) => {
  const input = event.target;
  if (event.key !== "Enter" || !input.classList || !input.classList.contains("choice-other-input")) return;
  event.preventDefault();
  const card = input.closest(".choice-card");
  if (card.classList.contains("instant")) sendChoiceText(card, input.value);
  else sendChoiceForm(card);
});

// ------------------------------------------------------------------ entry points of media/chat.js
/** The clicks of these cards (the data-action buttons of lib/question_cards.js); other actions are ignored. */
function questionCardAction(target, data) {
  switch (data.action) {
    case "choice-pick":
      sendChoiceText(target.closest(".choice-card"), data.text);
      break;
    case "choice-toggle":
      toggleChoice(target);
      break;
    case "choice-other-send": {
      const card = target.closest(".choice-card");
      sendChoiceText(card, (card.querySelector(".choice-other-input") || {}).value);
      break;
    }
    case "choices-send":
      sendChoiceForm(target.closest(".choice-card"));
      break;
    case "memory-undo": {
      const holder = target.closest(".learned-holder");
      const learned = (holder && holder.learned) || { memory_id: data.memory };
      target.disabled = true;
      vscode.postMessage({ type: "memoryUndo", memory_id: learned.memory_id, created: Boolean(learned.created),
        previous: learned.previous || null });
      break;
    }
    case "plan-exit":                            // the extension stops the plan turn, switches the mode, goes on
      closePlanBlocked();
      setPermissionMode(data.mode, false);
      vscode.postMessage({ type: "plan", action: "exit", mode: data.mode });
      break;
    case "plan-stay":
      closePlanBlocked();
      break;
    case "proposal":
      target.closest(".card").querySelectorAll("button").forEach((button) => { button.disabled = true; });
      vscode.postMessage({ type: "proposal", action: data.decision, id: data.proposal });
      break;
    default:
      break;
  }
}

/** The messages of the extension about these cards (src/chat_panel.js proposal / undoLearned). */
function questionCardMessage(data) {
  switch (data.type) {
    case "proposalState":
      updateProposal(data.id, data.proposal);
      break;
    case "memoryUndone":
      showUndone(data);
      break;
    default:
      break;
  }
}
