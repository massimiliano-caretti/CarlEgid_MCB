/**
 * Cards of the chat that ask or learn something, as HTML strings (the webview wires their data-action buttons in
 * media/chat_cards.js):
 *
 *   ask_user questions (v2)  up to 4 questions, each with an optional header chip, up to 5 options (label, a one-line
 *                            description, a preview), the recommended option marked, an "Other..." field and, for
 *                            multiple choice, toggles; one single-choice question answers at a click, otherwise one
 *                            "Send answers" button sends "question → answer, answer" per line
 *   "Learned: ..."           a rule CarlEgid saved from what the user said (stream event memory_learned), with Undo
 *   proposal                 "Make this a rule?" and the other proposals of engine/memory/proposals.py: Save / Dismiss
 *                            while pending, then their state
 *   "Plan first" blocked     a tool refused by the chat's plan mode (tool_result blocked "plan_mode"): turn it off and
 *                            go on (accepting the edits, or asking first), or stay in Plan
 *
 * Every value from the engine or the model is escaped. `t(template, params)` is the translator (lib/l10n.js).
 * Pure module: no VS Code and no DOM dependency (window.CarlEgidQuestionCards in the webview, tested with `node --test`).
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CarlEgidQuestionCards = api;
}(typeof self !== "undefined" ? self : this, () => {
  "use strict";

  // ---------------------------------------------------------------------------
  // HTML helpers (the same escaping and buttons as lib/render.js)
  // ---------------------------------------------------------------------------

  function fill(text, params) {
    return params ? String(text).replace(/\{(\w+)\}/g, (match, name) => (name in params ? String(params[name]) : match)) : String(text);
  }

  const identity = (text, params) => fill(text, params);

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  const attr = escapeHtml;

  function button(action, label, data = {}, kind = "") {
    const extra = Object.entries(data).map(([key, value]) => ` data-${key}="${attr(value)}"`).join("");
    return `<button type="button" class="btn${kind ? ` ${kind}` : ""}" data-action="${attr(action)}"${extra}>${escapeHtml(label)}</button>`;
  }

  // ---------------------------------------------------------------------------
  // ask_user questions (v2): header, options with description / preview, the recommended one marked, "Other..."
  // ---------------------------------------------------------------------------

  const MAX_QUESTIONS = 4;
  const MAX_OPTIONS = 5;

  /** The questions of a choices attachment, normalised: {question, header, options: [{label, description, preview}], recommended, multi}. */
  function choiceQuestions(attachment) {
    return (attachment.questions || []).filter((item) => item && typeof item === "object").slice(0, MAX_QUESTIONS).map((item) => {
      const options = (Array.isArray(item.options) ? item.options : []).slice(0, MAX_OPTIONS).map((option) => (
        option && typeof option === "object"
          ? { label: String(option.label || ""), description: String(option.description || ""), preview: String(option.preview || "") }
          : { label: String(option || ""), description: "", preview: "" })).filter((option) => option.label.trim());
      const recommended = Number.isInteger(item.recommended) && item.recommended >= 0 && item.recommended < options.length ? item.recommended : null;
      return { question: String(item.question || ""), header: String(item.header || ""), options, recommended, multi: Boolean(item.multi) };
    });
  }

  /** One click answers the card: a single question that is not multiple choice. */
  function choicesInstant(questions) {
    return questions.length === 1 && !questions[0].multi;
  }

  function renderChoiceQuestions(attachment, t = identity) {
    const questions = choiceQuestions(attachment);
    if (!questions.length) return "";
    const instant = choicesInstant(questions);
    const blocks = questions.map((item, index) => {
      const options = item.options.map((option, position) => {
        const badge = position === item.recommended ? `<span class="choice-badge">${escapeHtml(t("Recommended"))}</span>` : "";
        const description = option.description.trim() ? `<span class="choice-description">${escapeHtml(option.description)}</span>` : "";
        const action = instant ? `data-action="choice-pick" data-text="${attr(option.label)}"`
          : `data-action="choice-toggle" data-question="${index}" data-label="${attr(option.label)}" data-multi="${item.multi ? 1 : 0}" aria-pressed="false"`;
        const chip = `<button type="button" class="btn chip choice-chip${badge ? " recommended" : ""}" ${action}>`
          + `<span class="choice-label">${escapeHtml(option.label)}</span>${badge}${description}</button>`;
        return option.preview.trim() ? `<div class="choice-option">${chip}<pre class="choice-preview">${escapeHtml(option.preview)}</pre></div>` : chip;
      }).join("");
      const header = item.header.trim() ? `<span class="choice-header">${escapeHtml(item.header)}</span>` : "";
      const send = instant ? button("choice-other-send", t("Send"), {}, "small") : "";
      const other = `<div class="choice-other"><input type="text" class="choice-other-input" data-question="${index}" `
        + `placeholder="${attr(t("Other…"))}" aria-label="${attr(t("Other…"))}">${send}</div>`;
      const hint = item.multi ? `<span class="choice-hint">${escapeHtml(t("Choose one or more"))}</span>` : "";
      return `<div class="choice-question" data-question="${index}" data-text="${attr(item.question)}">`
        + `<div class="choice-title">${header}<span class="choice-text">${escapeHtml(item.question)}</span>${hint}</div>`
        + `<div class="choices">${options}</div>${other}</div>`;
    }).join("");
    const submit = instant ? "" : `<div class="choice-submit"><button type="button" class="btn primary" data-action="choices-send" disabled>${escapeHtml(t("Send answers"))}</button></div>`;
    return `<div class="choice-card${instant ? " instant" : " form"}">${blocks}${submit}</div>`;
  }

  /** The message sent for a form of questions: one line per question, "question → answer, answer". */
  function choiceAnswerText(answers) {
    return answers.map((item) => `${item.question} → ${item.answers.join(", ")}`).join("\n");
  }

  /** Every question has at least one answer (a chosen option or a text typed in "Other..."). */
  function choicesReady(answers) {
    return answers.length > 0 && answers.every((item) => item.answers.some((answer) => String(answer).trim()));
  }

  // ---------------------------------------------------------------------------
  // Learning: "Learned: ..." with Undo (memory_learned), "Make this a rule?" (proposal attachments)
  // ---------------------------------------------------------------------------

  function renderLearnedNotice(event, t = identity) {
    if (!event || !event.memory_id) return "";
    return `<div class="learned-notice"><span>${escapeHtml(t("Learned: {rule}", { rule: event.rule || "" }))}</span>`
      + `${button("memory-undo", t("Undo"), { memory: event.memory_id }, "small")}</div>`;
  }

  function proposalTexts(kind, t) {
    switch (kind) {
      case "skill": return { title: t("Save this script as a skill?"), confirm: t("Save as a skill"), done: t("Skill saved") };
      case "workflow": return { title: t("Remember how this was done?"), confirm: t("Remember it"), done: t("Workflow remembered") };
      case "knowledge": return { title: t("Update the project knowledge?"), confirm: t("Write it"), done: t("Project knowledge updated") };
      case "shared_label": return { title: t("Keep this as something you two share?"), confirm: t("Keep it as shared"), done: t("Kept as something you share") };
      default: return { title: t("Make this a rule?"), confirm: t("Save as a rule"), done: t("Rule saved") };
    }
  }

  function proposalStatusText(status, done, t) {
    switch (status) {
      case "confirmed": return done;
      case "dismissed": return t("Dismissed");
      case "expired": return t("Expired: not confirmed in time");
      case "withdrawn": return t("No longer proposed (it was a one-off request)");
      case "archived": return t("Archived: never used again");
      case "missing": return t("This proposal is no longer available.");
      default: return "";
    }
  }

  /**
   * Proposal card (engine/memory/proposals.py): Save / Dismiss while pending, otherwise its state. The state comes
   * from the engine (`status`, set on the attachment by the webview once read); without it the card is pending.
   */
  function renderProposalCard(card, t = identity) {
    if (!card || !card.proposal_id) return "";
    const texts = proposalTexts(card.proposal_kind, t);
    const status = String(card.status || "pending");
    const why = card.why ? `<div class="muted">${escapeHtml(t("Why: {why}", { why: card.why }))}</div>` : "";
    const diff = card.diff ? `<details class="proposal-diff"><summary>${escapeHtml(t("Show the changes"))}</summary><pre>${escapeHtml(card.diff)}</pre></details>` : "";
    const code = card.code ? `<details class="proposal-diff"><summary>${escapeHtml(t("Show the script"))}</summary><pre>${escapeHtml(card.code)}</pre></details>` : "";
    const actions = status === "pending"
      ? `<div class="card-actions">${button("proposal", texts.confirm, { proposal: card.proposal_id, decision: "confirm" }, "primary")}`
        + `${button("proposal", t("Dismiss"), { proposal: card.proposal_id, decision: "dismiss" })}</div>`
      : `<div class="card-footer muted">${escapeHtml(proposalStatusText(status, texts.done, t))}</div>`;
    return `<div class="card proposal-card ${attr(status)}"><div class="card-header"><strong>${escapeHtml(texts.title)}</strong></div>`
      + `<div class="card-body"><div class="proposal-text">${escapeHtml(card.text || "")}</div>${why}${diff}${code}</div>${actions}</div>`;
  }

  /** The chat's "Plan first" refused a change (`tool`): the mode is never switched off without the user's click. */
  function renderPlanBlocked(tool, t = (text) => text) {
    return `<div class="card plan-blocked-card"><div class="card-header"><strong>${escapeHtml(t("Plan mode is on"))}</strong>`
      + `${tool ? `<code>${escapeHtml(tool)}</code>` : ""}</div>`
      + `<p>${escapeHtml(t("CarlEgid wants to change something, but in Plan mode it can only read and propose a plan."))}</p>`
      + `<div class="card-actions">${button("plan-exit", t("Turn off and go on (accept edits)"), { mode: "accept_edits" }, "primary")}`
      + `${button("plan-exit", t("Turn off and go on (ask first)"), { mode: "ask" })}`
      + `${button("plan-stay", t("Stay in Plan mode"))}</div></div>`;
  }

  return {
    renderPlanBlocked, choiceQuestions, choicesInstant, renderChoiceQuestions, choiceAnswerText, choicesReady, renderLearnedNotice, renderProposalCard,
  };
}));
