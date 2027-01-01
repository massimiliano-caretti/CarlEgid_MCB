// @ts-check
/**
 * The status line item of the owner's own script ("Your status line script", Settings > Interface > status line):
 * interface.status_line_command runs in the engine (engine/coding/workspace/status_line.py, the hooks' sandbox, a
 * JSON on stdin) and its first stdout line is shown here, as text (never HTML).
 *
 * Asked (POST /api/status-line) when the chat changes, at the end of every turn, and every interval_s seconds the
 * engine gives while the page is visible; the engine answers configured=false when there is no script (or for a
 * network user): the item stays empty and nothing more is asked for that chat until the next turn ends.
 * The status bar starts it (status_bar.js), passing registerStatusItem, so this module does not import it back.
 */

import { mark } from "../i18n/index.js";
import { appState } from "../state/app_state.js";

export const SCRIPT_ITEM_ID = "script";

/**
 * @param {any} client  EngineClient
 * @param {(item: object) => () => void} registerStatusItem
 * @param {{ setInterval?: Function, clearInterval?: Function, visible?: () => boolean }} [timers]
 */
export function startScriptStatus(client, registerStatusItem, timers = {}) {
  const every = timers.setInterval || globalThis.setInterval;
  const stopEvery = timers.clearInterval || globalThis.clearInterval;
  const visible = timers.visible || (() => globalThis.document?.visibilityState !== "hidden");
  const state = { text: "", model: "", context: null, lastSeconds: 0, seconds: 0, timer: null, interval: 0, asked: 0 };

  const ask = async () => {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId || !selected()) { state.text = ""; refresh(); return; }
    const ticket = ++state.asked;                       // an older answer arriving late never wins
    try {
      const result = await client.statusLine({
        conversation_id: conversationId, model: state.model || appState.get("preferences").model || null,
        context_used: state.context?.used ?? null, context_window: state.context?.window ?? null,
        seconds: state.seconds || null, last_seconds: state.lastSeconds || null,
        effort: appState.get("preferences").effort || null,
      });
      if (ticket !== state.asked || appState.get("currentConversationId") !== conversationId) return;
      state.text = result.configured ? String(result.text || "") : "";
      schedule(result.configured ? Number(result.interval_s) || 0 : 0);
    } catch (_) {
      if (ticket === state.asked) state.text = "";
    }
    refresh();
  };

  const schedule = (seconds) => {
    if (seconds === state.interval && state.timer) return;
    if (state.timer) stopEvery(state.timer);
    state.timer = null;
    state.interval = seconds;
    if (seconds > 0) state.timer = every(() => { if (visible()) ask(); }, seconds * 1000);
  };

  const selected = () => {
    const chosen = appState.get("preferences").statusLine;
    return Array.isArray(chosen) && chosen.includes(SCRIPT_ITEM_ID);
  };

  /** Every chat event (the status bar passes them on): the data of the stdin JSON, and the end of a turn. */
  const observe = (event) => {
    if (event.type === "message_start" && event.model) state.model = event.model;
    else if (event.type === "context_usage") state.context = { used: event.used, window: event.window };
    else if (event.type === "activity" && event.phase === "done") {
      state.lastSeconds = Number(event.turn?.elapsed_s ?? event.elapsed_s) || 0;
      state.seconds += state.lastSeconds;
      ask();                                            // the end of a turn
    }
  };
  const refresh = registerStatusItem({ id: SCRIPT_ITEM_ID, label: mark("Your status line script"), text: () => state.text, observe });
  appState.on("currentConversationId", () => {
    Object.assign(state, { text: "", model: "", context: null, lastSeconds: 0, seconds: 0 });
    schedule(0);
    ask();
  });
  appState.on("preferences", () => { if (selected() && !state.timer) ask(); });
  return { ask, observe, state };
}
