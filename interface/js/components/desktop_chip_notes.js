// @ts-check
/**
 * DESK-13: the Notes button next to the Desktop chip's mode picker (#desktop-notes, top bar; never the composer),
 * shown while the chat's chip is on. It opens the owner's desktop notes (GET /api/system/desktop-agent/notes):
 *   personal instructions   one text for every desktop task (PUT /api/system/desktop-agent/instructions)
 *   notes per program       sent to the model only when CarlEgid works on that program: add (POST), edit (PUT
 *                           .../notes/{id}), delete (DELETE .../notes/{id}); the programs used lately are offered
 *   habits                  with desktop_agent.habit_memory on: how often each kind of step was done in a program
 *   this chat's limits      the steps, minutes and model tokens spent against desktop_agent.limit_*
 *   Forget all              notes, instructions and habits (DELETE .../notes), after the app's own yes/no dialog
 * A note about confirmations, permissions, the mode or the Stop is refused by the engine (409): its reason is shown.
 * Imported by desktop_chip.js only (desktop_agent on); its strings live in the desktop_agent page catalog.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { askConfirm, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const PATH = "/api/system/desktop-agent/notes";
const INSTRUCTIONS = "/api/system/desktop-agent/instructions";

/**
 * @param {any} button the #desktop-notes element
 * @param {any} client the EngineClient
 * @param {() => string} chatId the current chat's id ("" when none)
 */
export function createNotesButton(button, client, chatId) {
  let shown = false;

  const render = () => {
    button.hidden = !shown;
    button.textContent = t("Notes");
    button.title = t("Desktop notes: your instructions and notes per program, sent only when CarlEgid works on that program");
  };

  /** Calls the engine; an error is shown and null returned. */
  const call = async (path, options) => {
    try { return await client.request(path, options); } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
      return null;
    }
  };

  const open = async () => {
    const chat = chatId();
    const first = await call(chat ? `${PATH}?conversation_id=${encodeURIComponent(chat)}` : PATH);
    if (!first) return;
    const dialog = openDialog(/** @type {any} */ ({ title: t("Desktop notes"), wide: true }));
    const draw = (/** @type {any} */ state) => {
      const instructions = el("textarea.desktop-notes-instructions", { rows: 3, value: state.instructions || "",
        "aria-label": t("Personal instructions") });
      const saveInstructions = el("button.secondary", { type: "button", text: t("Save"), onclick: async () => {
        const next = await call(INSTRUCTIONS, { method: "PUT", body: { text: instructions.value } });
        if (next) { showToast(t("Saved")); draw({ ...next, limits: state.limits }); }
      } });
      const apps = (state.apps || []).map((/** @type {any} */ app) => el("section.desktop-notes-app", {}, [
        el("h3", { text: app.app }),
        el("ul", {}, (app.notes || []).map((/** @type {any} */ note) => noteRow(note, state))),
        app.habits?.length ? el("p.muted", { text: `${t("Habits")}: ${app.habits.map(
          (/** @type {any} */ habit) => `${habit.what} (${habit.count})`).join(", ")}` }) : null,
      ]));
      const program = el("input.desktop-notes-program", { type: "text", list: "desktop-notes-apps", maxlength: 80,
        placeholder: t("Program (e.g. gedit)"), "aria-label": t("Program") });
      const text = el("input.desktop-notes-text", { type: "text", maxlength: 300, placeholder: t("Note"),
        "aria-label": t("Note") });
      const add = el("button.primary", { type: "button", text: t("Add"), onclick: async () => {
        if (!program.value.trim() || !text.value.trim()) return;
        const next = await call(PATH, { method: "POST", body: { app: program.value, text: text.value } });
        if (next) draw({ ...next, limits: state.limits });
      } });
      const limits = state.limits;
      dialog.body.replaceChildren(
        el("p.muted", { text: t("Sent to the model only when CarlEgid works on that program. A note never changes the confirmations, the permissions, the mode or the Stop.") }),
        el("label", { text: t("Personal instructions") }), instructions, saveInstructions,
        ...(apps.length ? apps : [el("p.muted", { text: t("No notes yet.") })]),
        el("datalist#desktop-notes-apps", {}, (state.recent_apps || []).map((/** @type {string} */ name) => el("option", { value: name }))),
        el("div.desktop-notes-add", {}, [program, text, add]),
        limits ? el("p.muted", { text: t("This chat's desktop limits: {steps}/{max_steps} steps, {minutes}/{max_minutes} minutes, {tokens}/{max_tokens} model tokens", {
          steps: limits.steps, max_steps: limits.limit_steps || "∞", minutes: limits.minutes,
          max_minutes: limits.limit_minutes || "∞", tokens: limits.tokens, max_tokens: limits.limit_tokens || "∞" }) }) : null,
        limits?.reached ? el("p.warning", { text: t("Limit reached: turn Desktop off and on to start again.") }) : null,
      );
      dialog.footer.replaceChildren(el("button.danger", { type: "button", text: t("Forget all"), onclick: async () => {
        if (!(await askConfirm(t("Forget every desktop note, instruction and habit?"), { label: t("Forget all"), danger: true }))) return;
        const next = await call(PATH, { method: "DELETE" });
        if (next) draw({ ...next, limits: state.limits });
      } }), el("button.secondary", { type: "button", text: t("Close"), onclick: () => dialog.close() }));
    };

    const noteRow = (/** @type {any} */ note, /** @type {any} */ state) => {
      const row = el("li.desktop-notes-note", {}, [el("span", { text: note.text })]);
      row.append(el("button.icon-button", { type: "button", text: t("Edit"), onclick: () => {
        const input = el("input", { type: "text", maxlength: 300, value: note.text, "aria-label": t("Note") });
        const save = el("button.primary", { type: "button", text: t("Save"), onclick: async () => {
          const next = await call(`${PATH}/${encodeURIComponent(note.id)}`, { method: "PUT", body: { text: input.value } });
          if (next) draw({ ...next, limits: state.limits });
        } });
        row.replaceChildren(input, save);
      } }), el("button.icon-button", { type: "button", text: t("Delete"), onclick: async () => {
        const next = await call(`${PATH}/${encodeURIComponent(note.id)}`, { method: "DELETE" });
        if (next) draw({ ...next, limits: state.limits });
      } }));
      return row;
    };
    draw(first);
  };

  button.addEventListener("click", open);
  render();
  return {
    /** @param {{on?: boolean} | null} state the chat's chip state (null: Desktop off) */
    update(state) { shown = Boolean(state?.on); render(); },
    render,
    open,
  };
}
