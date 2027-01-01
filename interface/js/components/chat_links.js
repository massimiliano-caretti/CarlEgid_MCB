/**
 * Several chats open at once (engine/agents/chat/chat_links.py, engine/api/routes/chat/links.py).
 *
 * Every tab or window follows its own chat (#/c/<id> in the address, its own state in memory), so chats can be
 * opened side by side. This module:
 *  - reports the chat of this tab every few seconds (POST /api/chats/open {current}), so the other tabs can list it;
 *    the answer carries the messages other chats sent to this chat while it was idle: they are drawn at once, marked
 *    as coming from another chat (the running turn gets them on its own stream); a callback CarlEgid wrote here
 *    because the person asked for it (engine/assistant/scheduler/callbacks.py) redraws the chat;
 *  - "/chats": the user's open chats by name with their state (working, waiting for the model, idle): open one here
 *    or in a new tab, or send it a message from this chat;
 *  - "/btw <question>": a side question answered apart (POST /api/chat/<id>/btw); nothing is added to the chat.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { renderMarkdown } from "../utils/markdown.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const REPORT_INTERVAL_MS = 20000;
const MAX_REPORT_INTERVAL_MS = 300000;      // after failures the reports slow down to this
const STATE_LABELS = {
  running: () => t("Working"),
  queued: () => t("Waiting for the model"),
  idle: () => t("Idle"),
};

/** The link that opens a chat in a new tab: the same page, that chat in the address. */
export function chatTabUrl(conversationId) {
  return `${location.pathname}${location.search}#/c/${conversationId}`;
}

/** Starts the reports of this tab; messages from other chats received while idle are drawn in the open chat. */
export function startChatLinks({ client, chatView, onCallback = null }) {
  let delay = REPORT_INTERVAL_MS;
  let timer = null;
  const report = async () => {
    clearTimeout(timer);
    const current = appState.get("currentConversationId");
    try {
      const answer = await client.request("/api/chats/open", { method: "POST", body: { current: current || null } });
      for (const notice of answer.notices || []) showReceived(notice, current, chatView, onCallback);
      delay = REPORT_INTERVAL_MS;
    } catch (_) {
      delay = Math.min(delay * 2, MAX_REPORT_INTERVAL_MS);   // turned off on this engine, or the engine restarting
    }
    timer = setTimeout(report, delay);
  };
  appState.on("currentConversationId", () => report());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) report(); });
  report();
}

function showReceived(notice, conversationId, chatView, onCallback) {
  const message = notice.message;
  if (!message || appState.get("currentConversationId") !== conversationId) return;
  if (notice.kind === "callback") {
    // CarlEgid wrote first, as the person asked (engine/assistant/scheduler/callbacks.py): the chat is redrawn
    if (!appState.get("busy") && onCallback) onCallback(conversationId);
    showToast(t("{assistant} wrote to you"));
    return;
  }
  const messages = appState.get("messages") || [];
  if (!appState.get("busy") && !messages.some((item) => item.id === message.id)) {
    appState.set({ messages: [...messages, message] });
    chatView.appendUserTurn(message);
  }
  showToast(notice.from_title ? t("Message from the chat “{name}”", { name: notice.from_title }) : t("Message from another chat"));
}

function deliveredText(result) {
  if (result.delivered === "live") return t("Sent to “{name}”: it reads it at its next step", { name: result.title });
  if (result.delivered === "after_turn") return t("Sent to “{name}”: it gets it when its answer ends", { name: result.title });
  return t("Sent to “{name}”", { name: result.title });
}

/** Sends `text` to the chat `target` (id or name) from the open chat, or from the list when no chat is open. */
export async function sendToChat(client, target, text) {
  const current = appState.get("currentConversationId");
  const path = current ? `/api/chat/${current}/send-to-chat` : "/api/chats/send";
  const result = await client.request(path, { method: "POST", body: { target, message: text } });
  showToast(deliveredText(result));
  return result;
}

/** "/chats": the user's open chats, with Open / New tab / Send a message. */
export async function openChatsDialog({ client, controller }) {
  const { body, close } = openDialog({ title: t("Open chats") });
  body.append(el("p.muted", { text: t("Each tab or window follows its own chat. A message sent to another chat arrives there marked as coming from this chat: it is information, it never approves anything.") }));
  const list = el("div.open-chats-list", {}, [el("p.muted", { text: t("Loading...") })]);
  body.append(list);
  let chats = [];
  try {
    chats = (await client.request("/api/chats/open")).chats || [];     // read-only: the report keeps the notices
  } catch (error) {
    list.replaceChildren(el("p.muted", { text: t("Not available: {error}", { error: error.message }) }));
    return;
  }
  const current = appState.get("currentConversationId");
  const others = chats.filter((chat) => chat.id !== current);
  if (!others.length) {
    list.replaceChildren(el("p.muted", { text: t("No other chat is open. Open a chat in a new tab (chat menu > Open in a new tab) to work on two at once.") }));
    return;
  }
  list.replaceChildren(...others.map((chat) => chatRow(chat, { client, controller, close })));
}

function chatRow(chat, { client, controller, close }) {
  const state = STATE_LABELS[chat.state] ? STATE_LABELS[chat.state]() : chat.state;
  const form = el("div.open-chat-send", { hidden: true });
  const textarea = el("textarea", { placeholder: t("Message for this chat"), "aria-label": t("Message for this chat") });
  const send = el("button.button.primary.small", {
    text: t("Send"),
    onclick: async () => {
      const text = textarea.value.trim();
      if (!text) return;
      send.disabled = true;
      try {
        await sendToChat(client, chat.id, text);
        textarea.value = "";
        form.hidden = true;
      } catch (error) {
        showToast(t("Message not sent: {error}", { error: error.message }), { error: true });
      } finally {
        send.disabled = false;
      }
    },
  });
  form.append(textarea, el("div", {}, [send]));
  return el("div.open-chat-row", {}, [
    el("span.open-chat-title", { text: chat.title }),
    el(`span.open-chat-state.${chat.state}`, { text: state }),
    el("button.button.small", { text: t("Open here"), onclick: () => { close(); controller.openConversation(chat.id); } }),
    el("button.button.small", { text: t("New tab"), onclick: () => window.open(chatTabUrl(chat.id), "_blank", "noopener") }),
    el("button.button.small", { text: t("Send a message"), onclick: () => { form.hidden = !form.hidden; if (!form.hidden) textarea.focus(); } }),
    form,
  ]);
}

/** "/btw <question>": answered apart, nothing is added to the chat or to the running answer. */
export async function askSideQuestion(client, question) {
  const conversationId = appState.get("currentConversationId");
  if (!conversationId) {
    showToast(t("Open a chat first: the side question is about the open chat"), { error: true });
    return;
  }
  if (!question || !question.trim()) {
    showToast(t("Write the question after /btw"), { error: true });
    return;
  }
  const { body } = openDialog({ title: t("Side question") });
  const answer = el("div.side-answer", {}, [el("p.muted", { text: t("Thinking... (the answer in progress goes on)") })]);
  body.append(el("p", {}, [el("strong", { text: question.trim() })]), answer,
    el("p.muted", { text: t("Answered apart: not added to the chat.") }));
  try {
    const result = await client.request(`/api/chat/${conversationId}/btw`, { method: "POST", body: { question } });
    answer.replaceChildren(renderMarkdown(result.answer || t("No answer")));
  } catch (error) {
    answer.replaceChildren(el("p.muted", { text: t("Not answered: {error}", { error: error.message }) }));
  }
}
