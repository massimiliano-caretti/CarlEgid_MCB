// @ts-check
/**
 * Tool steps whose command went on in the background (components/tool_step.js; engine/tools/code/
 * background_commands.py) follow the chat's background tasks: one GET /api/chat/{id}/background-tasks per chat every
 * POLL_MS while such a step is on screen and not ended. Its task running: the blue dot ticks; ended: green (exit 0 or
 * stopped) or red; a name the engine no longer knows (an engine restart): ended. Loaded only when such a step appears.
 */

import { appState } from "../state/app_state.js";

export const FIRST_MS = 1500;           // the first look: the turn's view is on the page by then
export const POLL_MS = 5000;
const RETRY_MS = 15000;                 // after a failed request

/** @type {Map<string, {client: any, steps: Set<any>, timer: any}>} chat id -> its watched steps */
const chats = new Map();

/**
 * @param {{details: Element, background: {name: string, status: string} | null,
 *   setBackgroundTask: (task: any) => void}} step
 * @param {{request: (path: string) => Promise<any>}} client
 * @param {string} [conversationId] the chat it belongs to (default: the open one)
 */
export function watchBackgroundStep(step, client, conversationId = appState.get("currentConversationId")) {
  if (!conversationId || typeof client?.request !== "function" || !step.background) return;
  let chat = chats.get(conversationId);
  if (!chat) chats.set(conversationId, chat = { client, steps: new Set(), timer: null });
  chat.steps.add(step);
  chat.timer ??= setTimeout(() => poll(conversationId), FIRST_MS);
}

/** @param {string} conversationId */
async function poll(conversationId) {
  const chat = chats.get(conversationId);
  if (!chat) return;
  chat.timer = null;
  let tasks = null;
  try {
    tasks = (await chat.client.request(`/api/chat/${encodeURIComponent(conversationId)}/background-tasks`))?.tasks || [];
  } catch {
    tasks = null;                                       // asked again later; the steps keep their state
  }
  const byName = new Map((tasks || []).map((task) => [task.label, task]));
  for (const step of chat.steps) {
    if (!step.details.isConnected) { chat.steps.delete(step); continue; }
    if (tasks) step.setBackgroundTask(byName.get(step.background?.name) || null);
    if (!["running", "unknown"].includes(step.background?.status)) chat.steps.delete(step);
  }
  if (!chat.steps.size) { chats.delete(conversationId); return; }
  chat.timer = setTimeout(() => poll(conversationId), tasks ? POLL_MS : RETRY_MS);
}
