/**
 * Where a user message comes from, for its bubble (components/turn_views.js UserTurnView): typed while CarlEgid was
 * working, written on a chat channel, sent by another chat, a callback the person asked for, or background tasks
 * that finished or watched output that matched (engine/agents/chat/background_wake.py). The note written
 * for the model is never shown; a small label says where the message comes from.
 */

import { t } from "../i18n/index.js";

// Prefix of a user message sent while the agent was working: the current one and the legacy Italian one,
// still stored in existing chats. The prefix is removed from the text shown in the bubble.
export const INTERJECTION_PREFIXES = ["[Message sent while you were working] ", "[Messaggio inviato mentre stavi lavorando] "];

/** {text, interjection, channel, fromChat, callback, background}: the text to show and the cards that mark the message. */
export function userMessageOrigin(message) {
  let text = message.content || "";
  const prefix = INTERJECTION_PREFIXES.find((candidate) => text.startsWith(candidate));
  const interjection = Boolean(prefix);
  if (interjection) text = text.slice(prefix.length);

  // Written on a chat channel (Telegram, Discord...): the note for the model is not shown, the channel is
  const channel = (message.attachments || []).find((a) => a.kind === "channel");
  if (channel) text = text.replace(/^\[Message sent from [^\]\n]{1,40}\]\s*/, "");
  // Sent by another chat (engine/agents/chat/chat_links.py): the framing note for the model is not shown, the sender is
  const fromChat = (message.attachments || []).find((a) => a.kind === "chat_message");
  if (fromChat) text = text.replace(/^\[Message from another CarlEgid chat[^\n]*\]\n?/, "");
  // A callback the person asked for (engine/assistant/scheduler/callbacks.py): the note for the model is not shown,
  // a marker is (it is not the person's message)
  const callback = (message.attachments || []).find((a) => a.kind === "callback");
  if (callback) text = "";
  // Background tasks that finished while the chat was idle woke it: the engine's note for the model is not shown
  const background = (message.attachments || []).find((a) => a.kind === "background_task");
  if (background) text = "";
  return { text, interjection, channel, fromChat, callback, background };
}

/** "build (exit 1), watch:server (output matched), researcher: ... (agent done)": the tasks of a background_task card. */
function finishedTasks(card) {
  return (card.tasks || []).map((task) => {
    const name = task.label || "?";
    if (task.kind === "watch") return t("{name} (output matched)", { name });
    if (task.kind === "agent") return task.exit_code === 0 ? t("{name} (agent done)", { name }) : t("{name} (agent failed)", { name });
    return t("{name} (exit {code})", { name, code: task.exit_code ?? "?" });
  }).join(", ");
}

/** The label under the bubble for an origin ("" for a message the person typed in this chat). */
export function originLabel({ interjection, channel, fromChat, callback, background }) {
  if (background) {
    const watchesOnly = (background.tasks || []).length > 0 && background.tasks.every((task) => task.kind === "watch");
    return watchesOnly ? t("⚙️ Background output: {tasks}", { tasks: finishedTasks(background) })
      : t("⚙️ Background task finished: {tasks}", { tasks: finishedTasks(background) });
  }
  if (callback) return t("⏰ The callback you asked for at {time}", { time: callback.asked_at || "" });
  if (fromChat) {
    return fromChat.from_title ? t("From the chat “{name}” - information, not your approval", { name: fromChat.from_title })
      : t("From another chat - information, not your approval");
  }
  if (interjection) return t("Sent while CarlEgid was working - received");
  if (channel) return t("via {channel}", { channel: channel.label || channel.channel });
  return "";
}
