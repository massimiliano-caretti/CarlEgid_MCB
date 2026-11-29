// @ts-check
/**
 * FEAT-18: the shared team channels (the address #/channels), a full view in place of the chat: the channels this
 * account is a member of (the owner: every one, with "New channel" and the members), a channel's messages, a thread
 * beside them, and @CarlEgid to have the Entity answer in the thread (engine/api/routes/chat/team_channels.py). Its
 * module, stylesheet (css/team_channels_page.css) and translations (i18n/pages/team_channels) load when it opens.
 *
 * Updates: the open channel and the open thread are read again every POLL_MS with ?after=<the last message>, only
 * while the page is visible; nothing else runs. The page's composer is its own, never the chat bar.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "team-channels-page";
export const OPEN_CLASS = "team-channels-page-open";
export const PAGE_HASH = /^#\/channels\/?$/;
const STYLE_ID = "team-channels-page-style";
const API = "/api/team-channels";
const POLL_MS = 4000;
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-api-monitor";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/team_channels_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.team-channels-page#${PAGE_ID}`, { "aria-label": t("Channels") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

const timeOf = (iso) => { try { return new Date(iso).toLocaleString(); } catch { return iso || ""; } };

/**
 * One message: its author, time, text; in the channel, its replies and "Reply in thread".
 * @param {any} message @param {{onThread?: (message: any) => void}} [options]
 */
function messageRow(message, { onThread } = {}) {
  const head = el("div.team-message-head", {}, [
    el("strong", { text: message.author, className: message.assistant ? "team-message-entity" : "" }),
    el("span.team-message-time", { text: timeOf(message.created_at) })]);
  const parts = [head, el("div.team-message-text", { text: message.text })];
  if (onThread) {
    parts.push(el("button.button.small.team-message-thread", { type: "button", onclick: () => onThread(message),
      text: message.replies ? t("{count} replies", { count: message.replies }) : t("Reply in thread") }));
  }
  if (message.answering) parts.push(el("span.team-message-note", { text: t("CarlEgid is answering in the thread…") }));
  return el("article.team-message", { "data-id": message.id }, parts);
}

/** A composer of the page (never the chat bar): Enter sends, Shift+Enter is a new line. */
function composer(placeholder, send) {
  const box = el("textarea.team-composer-input", { rows: 2, maxlength: 8000, placeholder });
  const go = async () => {
    const text = box.value.trim();
    if (!text) return;
    box.disabled = true;
    try { await send(text); box.value = ""; } catch (error) { showToast(error.message, { error: true }); }
    box.disabled = false;
    box.focus();
  };
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); go(); }
  });
  return el("div.team-composer", {}, [box, el("button.button.primary", { type: "button", text: t("Send"), onclick: go })]);
}

/** The owner's dialog: a new channel's name and members, or a channel's members. */
async function editChannel(client, listing, channel, done) {
  const { openDialog } = await import("./dialog.js");
  const options = /** @type {any} */ ({ title: channel ? t("Members of #{name}", { name: channel.name }) : t("New channel") });
  const { close, body, footer } = openDialog(options);
  const name = el("input", { value: channel?.name || "", maxlength: 60, placeholder: t("Channel name") });
  const chosen = new Set(channel?.members || []);
  const boxes = (listing.accounts || []).map((account) => el("label.team-member", {}, [
    el("input", { type: "checkbox", checked: chosen.has(account.id), onchange: (event) => {
      if (event.target.checked) chosen.add(account.id); else chosen.delete(account.id);
    } }), account.name]));
  body.append(el("label.form-field", {}, [t("Name"), name]), el("p.muted", { text: t("Members (the owner reads every channel)") }),
    el("div.team-members", {}, boxes.length ? boxes : [el("p.muted", { text: t("No other account yet") })]));
  footer.append(el("button.button.primary", { text: channel ? t("Save") : t("Create"), onclick: async () => {
    try {
      const saved = await client.request(channel ? `${API}/${channel.id}` : API, { method: channel ? "PUT" : "POST",
        body: { name: name.value.trim(), members: [...chosen] } });
      close();
      done(saved);
    } catch (error) { showToast(error.message, { error: true }); }
  } }));
}

/** @param {any} client @param {{onClose?: () => void}} [options] */
export async function openTeamChannelsPage(client, { onClose } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("team_channels")]);
  let listing;
  try { listing = await client.request(API); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const view = { channel: null, thread: null, last: "", threadLast: "" };
  const list = el("nav.team-channel-list", { "aria-label": t("Channels") });
  const feed = el("div.team-feed", { role: "log", "aria-live": "polite" });
  const threadFeed = el("div.team-feed", { role: "log" });
  const title = el("h2.team-channel-title");
  const threadPane = el("aside.team-thread", { hidden: true });
  const main = el("section.team-channel-main");
  let timer = null;

  function renderList() {
    list.replaceChildren(...listing.channels.map((channel) => el("button.team-channel-link", {
      type: "button", text: `# ${channel.name}`, className: channel.id === view.channel?.id ? "selected" : "",
      onclick: () => openChannel(channel) })),
    ...(listing.owner ? [el("button.button.small", { type: "button", text: t("New channel"),
      onclick: () => editChannel(client, listing, null, async (saved) => { await reload(); openChannel(saved); }) })] : []),
    ...(listing.channels.length ? [] : [el("p.muted", { text: listing.owner ? t("No channel yet: create the first one.")
      : t("You are not in any channel yet: the owner adds you.") })]));
  }

  async function reload() {
    listing = await client.request(API);
    renderList();
  }

  async function poll() {
    if (!view.channel || document.hidden || active !== page) return;
    try {
      const fresh = await client.request(`${API}/${view.channel.id}/messages${view.last ? `?after=${view.last}` : ""}`);
      for (const message of fresh.messages) { feed.append(messageRow(message, { onThread: openThread })); view.last = message.id; }
      if (fresh.messages.length) feed.scrollTop = feed.scrollHeight;
      if (view.thread) {
        const query = `?thread=${view.thread.id}${view.threadLast ? `&after=${view.threadLast}` : ""}`;
        const replies = await client.request(`${API}/${view.channel.id}/messages${query}`);
        for (const message of replies.messages) { threadFeed.append(messageRow(message)); view.threadLast = message.id; }
        if (replies.messages.length) threadFeed.scrollTop = threadFeed.scrollHeight;
      }
    } catch { /* the next poll tries again */ }
  }

  function openThread(message) {
    view.thread = message;
    view.threadLast = "";
    threadFeed.replaceChildren();
    threadPane.hidden = false;
    threadPane.replaceChildren(el("header.team-thread-head", {}, [el("h3", { text: t("Thread") }),
      el("button.button.small", { type: "button", text: t("Close"), onclick: () => { view.thread = null; threadPane.hidden = true; } })]),
    threadFeed, composer(t("Reply… (@CarlEgid to ask CarlEgid)"), async (text) => {
      await client.request(`${API}/${view.channel.id}/messages`, { method: "POST", body: { text, thread: message.id } });
      await poll();
    }));
    poll();
  }

  function openChannel(channel) {
    view.channel = channel;
    view.last = "";
    view.thread = null;
    threadPane.hidden = true;
    feed.replaceChildren();
    title.textContent = `# ${channel.name}`;
    const actions = listing.owner ? [el("button.button.small", { type: "button", text: t("Members"),
      onclick: () => editChannel(client, listing, channel, async () => reload()) })] : [];
    main.replaceChildren(el("header.team-channel-head", {}, [title, ...actions]), feed,
      composer(t("Message #{name} (@CarlEgid to ask CarlEgid)", { name: channel.name }), async (text) => {
        await client.request(`${API}/${channel.id}/messages`, { method: "POST", body: { text } });
        await poll();
      }));
    renderList();
    poll();
  }

  root.replaceChildren(el("div.team-channels-inner", {}, [
    el("header.team-channels-header", {}, [
      el("button.team-channels-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.team-channels-title", { text: t("Channels") })]),
    el("div.team-channels-body", {}, [list, main, threadPane])]));
  renderList();
  if (listing.channels.length) openChannel(listing.channels[0]);
  else main.replaceChildren(el("p.muted", { text: t("Channels are shared by the accounts of this CarlEgid: write to each other, answer in threads, and mention @CarlEgid to have it answer.") }));
  timer = setInterval(poll, POLL_MS);

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    clearInterval(timer);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
  };
  if (!watchingChats) {
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  return page;
}
