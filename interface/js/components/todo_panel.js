/**
 * Todo list of the turn (update_todos tool, engine/agents/review/todos.py).
 *
 * Every update arrives as an attachment of kind "todos" with the WHOLE list; the turn keeps one compact
 * checklist under the answer and redraws it in place (live while the agent works, and when the chat is
 * reloaded the last list of the turn wins).
 *
 * The same panel shows the requirements checklist of a coding turn (attachment of kind "requirements",
 * engine/agents/modes/requirements.py): pending while the agent works, then met / not met / not checked.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const STATUS_MARKS = { pending: "○", in_progress: "◐", done: "●", cancelled: "⊘" };
const STATUS_TITLES = {
  pending: mark("to do"), in_progress: mark("in progress"), done: mark("done"), cancelled: mark("cancelled"),
};
const REQUIREMENT_MARKS = { pending: "○", met: "●", unmet: "✕", unchecked: "?" };
const REQUIREMENT_TITLES = {
  pending: mark("to check"), met: mark("met"), unmet: mark("not met"), unchecked: mark("not checked"),
};

export class TodoPanel {
  /** @param {{requirements?: boolean}} options requirements: the requirements checklist instead of the todo list */
  constructor({ requirements = false } = {}) {
    this.requirements = requirements;
    this.list = el("ul.todo-list");
    this.counter = el("span.todo-counter.muted");
    this.root = el(`div.todo-panel${requirements ? ".requirements-panel" : ""}`, {}, [
      el("div.todo-panel-header", {}, [el("strong", { text: requirements ? t("Requirements") : t("Todo list") }), this.counter]),
      this.list,
    ]);
  }

  /** @param {{items: {id, text, status}[]}} card */
  update(card) {
    if (this.requirements) return this.updateRequirements(card);
    const items = card.items || [];
    const done = items.filter((item) => item.status === "done").length;
    this.counter.textContent = t("{done} of {total} done", { done, total: items.filter((item) => item.status !== "cancelled").length });
    this.list.replaceChildren(...items.map((item) => el(`li.todo-item.status-${item.status}`, { title: t(STATUS_TITLES[item.status] || item.status) }, [
      el("span.todo-mark", { text: STATUS_MARKS[item.status] || "○" }),
      el("span.todo-text", { text: item.text }),
    ])));
    this.root.hidden = !items.length;
  }

  /** @param {{items: {id, text, status, evidence}[]}} card */
  updateRequirements(card) {
    const items = card.items || [];
    const checked = items.some((item) => item.status !== "pending");
    const met = items.filter((item) => item.status === "met").length;
    this.counter.textContent = checked ? t("{met} of {total} met", { met, total: items.length }) : "";
    this.list.replaceChildren(...items.map((item) => el(`li.todo-item.requirement-${item.status}`, {
      title: [t(REQUIREMENT_TITLES[item.status] || item.status), item.evidence ? tEngine(item.evidence.text || "", item.evidence.key, item.evidence.params) : ""].filter(Boolean).join(" · "),
    }, [
      el("span.todo-mark", { text: REQUIREMENT_MARKS[item.status] || "○" }),
      el("span.todo-text", { text: `${item.id}. ${item.text}` }),
    ])));
    // Informational notes (files changed outside the goal of the request): never a requirement, never blocking
    const notes = (Array.isArray(card.notes) ? card.notes : []).map((note) => (typeof note === "string" ? note
      : tEngine(note?.text || "", note?.key, note?.params))).filter(Boolean);
    if (!this.notes) {
      this.notes = el("div.todo-notes.muted");
      this.root.append(this.notes);
    }
    this.notes.replaceChildren(...notes.map((text) => el("div.todo-note", { text })));
    this.notes.hidden = !notes.length;
    this.root.hidden = !items.length;
  }
}
