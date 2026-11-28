// @ts-check
/**
 * Settings > Import from Claude Code / Cursor > Chat history (owner only; engine/api/routes/integrations/
 * external_import.py, /history). The button lists the Claude Code and Cursor chat sessions found in the home folder
 * (project, date, message count; the ones already imported say so): nothing is read before it and nothing is
 * written by it. The owner ticks the sessions; "Import the selected sessions" sends their ids with the digests of
 * this list, and only those become CarlEgid chats (text only: nothing in them runs). A session that changed since
 * the list, or is already imported, is skipped and named; the answer's list is drawn again.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { showToast } from "./toast.js";

const BASE = "/api/import/external/history";
const SOURCES = { claude_code: mark("Claude Code"), cursor: mark("Cursor") };

/** One session: its box (when not imported yet), title, source and what it holds. */
function sessionRow(session, chosen) {
  let box = null;
  if (!session.conversation_id) {
    box = el("input", { type: "checkbox", "aria-label": session.title });
    box.checked = chosen.has(session.id);
    box.addEventListener("change", () => { if (box.checked) chosen.add(session.id); else chosen.delete(session.id); });
  }
  const when = session.updated ? formatTime(session.updated) : "";
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [
      box,
      el("span.memory-item-name", { text: session.title }),
      el("span.memory-type", { text: t(SOURCES[session.source] || session.source) }),
      session.conversation_id ? el("span.memory-type", { text: t("already imported") }) : null,
    ]),
    el("div.memory-item-description", {
      text: [session.project, when, t("{count} messages", { count: session.messages })].filter(Boolean).join(" · ") }),
  ]);
}

/** Draws a session list into `section`. */
export function drawHistory(section, history, client) {
  clear(section);
  const chosen = new Set();
  const redraw = (next) => drawHistory(section, next, client);
  const boxes = history.sessions.map((session) => sessionRow(session, chosen));
  const fresh = history.sessions.filter((session) => !session.conversation_id);
  if (!history.sessions.length) section.append(el("p.muted", { text: t("Nothing found.") }));
  if (history.total > history.sessions.length) {
    section.append(el("p.muted", { text: t("{shown} of {total} sessions listed", { shown: history.sessions.length, total: history.total }) }));
  }
  section.append(...boxes);
  if (fresh.length) {
    section.append(
      el("button.button", { text: t("Select all not imported"), onclick: () => {
        for (const session of fresh) chosen.add(session.id);
        for (const box of section.querySelectorAll("input")) box.checked = true;
      } }),
      el("button.button.primary", { text: t("Import the selected sessions"), onclick: async () => {
        const sessions = fresh.filter((session) => chosen.has(session.id)).map((session) => ({ id: session.id, digest: session.digest }));
        if (!sessions.length) { showToast(t("Choose at least one session"), { error: true }); return; }
        try {
          const answer = await client.request(`${BASE}/apply`, { method: "POST", body: { sessions } });
          showToast(t("Imported {count} chats", { count: answer.imported.length }));
          redraw(answer.history);
          for (const reason of answer.skipped) section.append(el("p.error-box", { text: reason }));
        } catch (error) { showToast(error.message, { error: true }); }
      } }));
  }
  if (history.problems.length) {
    section.append(el("h4", { text: t("Left out") }), ...history.problems.map((text) => el("p.error-box", { text })));
  }
}

/** Renders the chat history part into `body`: nothing is read before the button is pressed. */
export function renderExternalHistory(body, client) {
  const section = el("div");
  body.append(el("h4", { text: t("Chat history (Claude Code, Cursor)") }),
    el("p.muted", { text: t("Lists your Claude Code and Cursor chat sessions. Only the sessions you tick are imported, as text: nothing in them runs again.") }),
    el("button.button", { text: t("Show the chat sessions"), onclick: async () => {
      clear(section);
      section.append(el("p.muted", { text: t("Reading the chat history...") }));
      try { drawHistory(section, await client.request(BASE), client); } catch (error) {
        clear(section);
        section.append(el("p.error-box", { text: error.message }));
      }
    } }),
    section);
}
