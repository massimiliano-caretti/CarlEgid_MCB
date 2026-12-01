/**
 * Resume card (crash-safe resume, engine/agents/runs/turn_journal.py).
 *
 * When the computer shut down or the engine stopped while CarlEgid was working on a chat,
 * the engine finds the interrupted turn at its next start. The chat then ends with this card:
 *   "CarlEgid was interrupted at HH:MM while working ... [Continue] [Dismiss]"
 * Continue starts a resume turn with the same options (model, effort, persona, plan mode...);
 * writing "continue" / "continua" in the composer does the same.
 * Background jobs cut by the stop (video extension, soundtrack) are listed too, each with its own Resume button: an
 * extension continues from its first missing step (the steps already done are kept), a soundtrack starts again.
 * An extension that failed after some of its steps (ComfyUI killed, out of memory: reason "failed") is offered the
 * same way, its error shown as the cause.
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

const CARD_SELECTOR = ".resume-card";
const JOB_LABELS = {
  extend: mark("video extension"),
  audio: mark("video soundtrack"),
};
const LAST_AUTO_OPENED_KEY = "carlegid.resume.autoOpened";

function clockTime(isoDate) {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return "";
  const sameDay = date.toDateString() === new Date().toDateString();
  return sameDay
    ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

/** Removes the card from the chat (if shown). */
export function removeResumeCard(column) {
  column.querySelectorAll(CARD_SELECTOR).forEach((card) => card.remove());
}

/**
 * Shows the card at the end of the chat.
 * @param {HTMLElement} column the chat column
 * @param {object} info what GET /api/chat/{id}/interrupted returned
 * @param {{ onContinue: Function, onDismiss: Function, onResumeJob?: Function }} handlers
 */
export function showResumeCard(column, info, { onContinue, onDismiss, onResumeJob }) {
  removeResumeCard(column);
  if (!info) return null;
  const when = clockTime(info.interrupted_at);
  // "failed": an extension stopped by its own error (ComfyUI killed, out of memory) after some of its steps
  const cause = info.reason === "shutdown" ? t("the engine was stopped")
    : info.reason === "failed" ? t("Video processing failed: {error}", { error: info.error || "" })
      : t("the computer shut down or the engine stopped");
  const lines = [];
  if (info.turn) {
    lines.push(el("p", { text: t("CarlEgid was interrupted at {time} while working ({cause}).", { time: when, cause }) }));
    if (info.last_tool?.name) {
      lines.push(el("p.muted", {
        text: info.last_tool.done
          ? t("Last completed action: {tool}.", { tool: info.last_tool.name })
          : t("Last action, possibly incomplete: {tool}. CarlEgid will check it before repeating it.", { tool: info.last_tool.name }),
      }));
    }
  } else {
    lines.push(el("p", { text: t("Work in this chat was interrupted at {time} ({cause}).", { time: when, cause }) }));
  }
  const resumable = (info.job_details || []).filter((job) => job.resumable);
  const others = (info.job_details || info.jobs?.map((kind) => ({ kind })) || []).filter((job) => !job.resumable);
  if (others.length) {
    const names = others.map((job) => t(JOB_LABELS[job.kind] || job.kind)).join(", ");
    lines.push(el("p.muted", { text: t("Interrupted jobs to start again: {jobs}.", { jobs: names }) }));
  }
  const actions = el("div.resume-card-actions");
  for (const job of resumable) {
    const label = job.kind === "extend" && job.done
      ? t("Resume the {job} ({done} of {total} done)", { job: t(JOB_LABELS[job.kind] || job.kind), done: job.done, total: job.total })
      : t("Resume the {job}", { job: t(JOB_LABELS[job.kind] || job.kind) });
    const button = el("button.button.accent", { text: label });
    button.addEventListener("click", () => { button.disabled = true; onResumeJob?.(job, button); });
    actions.append(button);
  }
  if (info.turn) {
    const resume = el("button.button.accent", { text: t("Continue") });
    resume.addEventListener("click", () => { resume.disabled = true; onContinue(); });
    actions.append(resume);
  }
  const dismiss = el("button.button", { text: t("Dismiss") });
  dismiss.addEventListener("click", () => { dismiss.disabled = true; onDismiss(); });
  actions.append(dismiss);
  const card = el("div.resume-card", { role: "status" }, [
    el("div.resume-card-header", {}, [icon(ICONS.refresh), el("strong", { text: t("Interrupted work") })]),
    ...lines,
    info.turn ? el("p.muted.resume-card-hint", { text: t("You can also write \"continue\".") }) : null,
    actions,
  ]);
  column.append(card);
  return card;
}

/**
 * At start-up without a chat in the address: the most recent interrupted chat to reopen,
 * once per interruption (a chat the user already saw is not forced open again).
 */
export async function interruptedChatToReopen(client) {
  let items = [];
  try { ({ conversations: items } = await client.interruptedChats()); } catch (_) { return null; }
  const latest = items?.[0];
  if (!latest) return null;
  const marker = `${latest.conversation_id}@${latest.interrupted_at}`;
  try {
    if (localStorage.getItem(LAST_AUTO_OPENED_KEY) === marker) return null;
    localStorage.setItem(LAST_AUTO_OPENED_KEY, marker);
  } catch (_) { /* storage not available: reopen anyway */ }
  return latest.conversation_id;
}
