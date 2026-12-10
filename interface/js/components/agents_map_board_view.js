// @ts-check
/**
 * Pure helpers of the agents board (PC-3.5, agents_map_board.js): a session's status and its words, the step it is
 * at, its tokens and the size of its changes, the merge of a fresh snapshot (a session that ended stays a moment as
 * "finished"), the order of the cards and the batches' counts. No DOM here; the texts come translated through t()
 * of the agents map's catalog (i18n/pages/agents_map).
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { formatContext, formatRate, formatTokens, phaseText } from "./activity_line.js";

export const KEEP_ENDED_MS = 60000;          // a session that ended stays on the board this long, as "finished"

export const STATUS_TEXTS = {
  waiting: mark("needs your OK"),
  running: mark("at work"),
  queued: mark("waiting for its turn"),
  stopping: mark("stopping"),
  finished: mark("finished"),
};
const ORDER = { waiting: 0, running: 1, stopping: 2, queued: 3, finished: 4 };

/**
 * @typedef {{conversation_id: string, title?: string, state?: string, model?: string, activity?: any, agents?: number,
 *   diff?: {files: number, insertions: number, deletions: number, counted?: boolean}|null, permissions?: any[],
 *   batch?: any, seenAt?: number, endedAt?: number}} Session
 */

/**
 * The card's status (its dot's class): waiting, running, queued, stopping or finished.
 * @param {Session} session @param {Set<string>} [stopping]
 */
export function statusOf(session, stopping = new Set()) {
  if (session?.endedAt) return "finished";
  if (stopping.has(session?.conversation_id)) return "stopping";
  const state = String(session?.state || "running");
  return ORDER[state] === undefined ? "running" : state;
}

/** The status in words. @param {string} status */
export function statusText(status) {
  return t(STATUS_TEXTS[status] || STATUS_TEXTS.running);
}

/** "Step 4 · Running read_file… · dates.py" (the chat's own activity words). @param {Session} session */
export function stepText(session) {
  const activity = session?.activity || {};
  const { template, params } = phaseText(activity);
  const parts = [t(template, params || undefined)];
  if (activity.label && !String(activity.phase || "").startsWith("verifying")) parts.push(String(activity.label));
  if (Number(activity.step) > 0) parts.unshift(t("Step {count}", { count: activity.step }));
  return parts.join(" · ");
}

/** Seconds the session has worked: the engine's figure plus the time since it arrived (frozen once it ended). */
export function elapsedOf(session, nowMs) {
  const base = Number(session?.activity?.elapsed_s || 0);
  const since = session?.seenAt ? Math.max(0, ((session.endedAt || nowMs) - session.seenAt) / 1000) : 0;
  return base + since;
}

/** "12k tokens · 9.8k/16k · 14 t/s" (output tokens, context in use, speed). @param {Session} session */
export function tokensText(session) {
  const activity = session?.activity || {};
  const context = formatContext(activity.context_used, activity.num_ctx);
  const rate = formatRate(activity.tokens_per_s);
  return [t("{tokens} tokens produced", { tokens: formatTokens(activity.output_tokens) }),
    context ? t("context {used}", { used: context }) : "",
    rate ? t("{rate} t/s", { rate }) : ""].filter(Boolean).join(" · ");
}

/**
 * The size of the turn's changes: {added, removed, files} texts, or null before its first edit.
 * @param {Session} session
 */
export function diffParts(session) {
  const diff = session?.diff;
  if (!diff || !diff.files) return null;
  const files = diff.files === 1 ? t("1 file") : t("{count} files", { count: diff.files });
  if (diff.counted === false) return { added: "", removed: "", files };
  return { added: `+${diff.insertions || 0}`, removed: `−${diff.deletions || 0}`, files };
}

/** The first line of a permission request's summary, translated as the chat translates it. */
export function permissionLine(request) {
  const summary = tEngine(request?.summary || "", request?.summary_key, request?.summary_params);
  const first = String(summary || "").split("\n").find((line) => line.trim()) || "";
  return first.length > 160 ? `${first.slice(0, 159)}…` : first;
}

/**
 * The board's list after a snapshot: the fresh sessions (each stamped with when it arrived), and the ones that left
 * kept as finished for KEEP_ENDED_MS.
 * @param {Session[]} previous @param {Session[]} fresh @param {number} nowMs
 */
export function mergeSessions(previous, fresh, nowMs) {
  const live = new Set(fresh.map((session) => session.conversation_id));
  const ended = previous.filter((session) => !live.has(session.conversation_id))
    .map((session) => (session.endedAt ? session : { ...session, endedAt: nowMs, permissions: [] }))
    .filter((session) => nowMs - Number(session.endedAt) < KEEP_ENDED_MS);
  return [...fresh.map((session) => ({ ...session, seenAt: nowMs })), ...ended];
}

/** Needs-you first, then working, stopping, waiting for a turn, finished; the longest-running first in each. */
export function ordered(sessions, stopping = new Set(), nowMs = Date.now()) {
  return [...sessions].sort((a, b) => (ORDER[statusOf(a, stopping)] - ORDER[statusOf(b, stopping)])
    || (elapsedOf(b, nowMs) - elapsedOf(a, nowMs)));
}

/** The counts of the header: {working, waiting, queued}. @param {Session[]} sessions */
export function countsOf(sessions, stopping = new Set()) {
  const counts = { working: 0, waiting: 0, queued: 0 };
  for (const session of sessions) {
    const status = statusOf(session, stopping);
    if (status === "waiting") counts.waiting += 1;
    else if (status === "queued") counts.queued += 1;
    else if (status === "running" || status === "stopping") counts.working += 1;
  }
  return counts;
}

/** "3 sessions at work · 1 needs your OK · 1 waiting for its turn", or the empty board's words. */
export function summaryText(sessions, stopping = new Set()) {
  const live = sessions.filter((session) => !session.endedAt);
  if (!live.length) {
    return t("No agent session is running now. They appear here as soon as CarlEgid works in one of your chats.");
  }
  const { waiting, queued } = countsOf(live, stopping);
  return [
    live.length === 1 ? t("1 session at work") : t("{count} sessions at work", { count: live.length }),
    waiting ? (waiting === 1 ? t("1 needs your OK") : t("{count} need your OK", { count: waiting })) : "",
    queued ? t("{count} waiting for their turn", { count: queued }) : "",
  ].filter(Boolean).join(" · ");
}

/**
 * A `carlegid batch` run in four groups for its bar: done, failed (failed, denied, stopped, not started), running
 * (starting, running, committing) and queued.
 */
export function batchGroups(batch) {
  const counts = batch?.counts || {};
  const sum = (...names) => names.reduce((total, name) => total + Number(counts[name] || 0), 0);
  return { done: sum("done"), failed: sum("failed", "denied", "stopped", "not_started"),
    running: sum("starting", "running", "committing"), queued: sum("queued"), total: Number(batch?.total || 0) };
}

/** "4/10 done · 3 working · 3 queued · 1 failed". */
export function batchLine(batch) {
  const groups = batchGroups(batch);
  return [t("{done}/{total} done", { done: groups.done, total: groups.total }),
    groups.running ? t("{count} working", { count: groups.running }) : "",
    groups.queued ? t("{count} queued", { count: groups.queued }) : "",
    groups.failed ? t("{count} failed", { count: groups.failed }) : ""].filter(Boolean).join(" · ");
}
