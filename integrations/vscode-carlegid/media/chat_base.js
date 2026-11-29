/**
 * Chat webview, the base: the shared state of the panel, the small DOM helpers, the header (title, past chats,
 * new chat, more actions) and its menus.
 *
 * Part of the chat webview script: media/chat_base.js, chat_composer.js, chat_popups.js, chat_status.js,
 * chat_turns.js and chat.js are loaded in this order (lib/webview_scripts.js) and share one global scope: the
 * state and the helpers declared in an earlier file are used by the later ones.
 */

"use strict";

const vscode = acquireVsCodeApi();
const R = window.CarlEgidRender;
const M = window.CarlEgidMentions;
const T = window.CarlEgidToolRows;
const C = window.CarlEgidCodeRender;
const I = window.CarlEgidIcons;
const D = window.CarlEgidDayDivider || null;   // the line between two days (lib/day_divider.js, shared with the browser)
const L = window.CarlEgidSpeakerLabel || null; // "First.Last:" before every message (lib/speaker_label.js, shared too)
const header = document.getElementById("header");
const log = document.getElementById("log");
const activityBox = document.getElementById("activity");
const promptBox = document.getElementById("prompt");
const composer = document.getElementById("composer");
const agentsBox = document.getElementById("agents");      // the Agents pill of the box (moved into its row)

let strings = {};
let options = {};
let setup = {};
let busy = false;
let turn = null;              // {root, body, text, answer, cards, footer, thinking}
let activity = null;
let activityAt = 0;
let ticker = null;
let memoryState = null;       // memory clock: the engine warm-state of the chat (null: hidden)
let memoryDeadline = null;    // panel ms at which the model unloads (null: not counting down)
let memoryTicker = null;
let agents = [];              // running sub-agents (last "agents" event)
let agentsOffset = 0;         // panel seconds - engine seconds, from the last "agents" event
let agentsExpanded = false;
let agentsTicker = null;
let agentsBlocked = false;        // the Agents pill: sub-agents blocked for this user (red), /api/system/agents-block
let agentsBlockChanging = false;  // a block / unblock asked from the pill is under way
let memoryOff = false;            // the memory clock switched off in the settings (the only case it is hidden)
let remotePoller = null;          // the same for the R button of the remote control (Telegram)
let powerPoller = null;           // state of the Model pill asked once a minute (one poller, even if init repeats)
let modelPower = null;            // the Model pill: the engine's /api/ollama/power state (null: hidden)
let modelPowerChanging = false;   // a load / unload asked from the pill is under way
let clockLoaded = null;           // the chat's model loaded or not, as the memory clock last saw it
let renderFrame = null;
let mentionSeq = 0;
let popup = null;             // {kind: "mention" | "command", start, end, query, items, index, node}
let sent = [];                // your messages of this session, for ArrowUp
let pinned = false;           // the open chat is bookmarked
let historyTime = null;       // while a stored chat is drawn: the time of the message being drawn (else: now)
let days = D ? new D.DayTracker() : null;   // the last message drawn: a message on a later day gets the day line
let speakerLabels = null;     // the chat's speaker labels {assistant, user} (null: the engine names no interlocutor)
let currentModel = "";         // the model that answered last (from the activity events / stored messages)
let attachments = [];         // files added with + (or pasted images): {id, name, mime} uploaded to the chat
let uploadSeq = 0;            // keys of the uploads in progress (placeholder <-> "attached" answer)
let voice = "idle";           // microphone: idle | recording | transcribing
let recall = -1;
const rows = new Map();       // call_id -> row element of a running tool call

const t = (text, params) => R.fill(strings[text] || text, params);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(icon, title, onClick, className = "") {
  const node = el("button", `icon-button ${className}`.trim());
  node.type = "button";
  node.title = title;
  node.setAttribute("aria-label", title);
  node.innerHTML = I[icon];
  node.addEventListener("click", onClick);
  return node;
}

// A forced scroll (a chat opened, a message sent) keeps the view at the bottom while the content still grows (code
// colouring, cards, images loading, the panel shown after being hidden): the owner, 2026-10-24 and 2026-10-27, "a chat
// opened starts from the last message". No time limit: changes of the log, images loaded and the panel's size keep it
// there. The person's own scrolling (wheel, touch, keys, the scrollbar) ends it at once.
let stuck = false;

function keepBottom() {
  if (stuck) log.scrollTop = log.scrollHeight;
}

for (const kind of ["wheel", "touchstart", "keydown"]) {
  log.addEventListener(kind, () => { stuck = false; }, { passive: true });
}
// A scroll that leaves the bottom is never one of ours: they all go to the bottom
log.addEventListener("scroll", () => {
  if (log.scrollHeight - log.scrollTop - log.clientHeight >= 160) stuck = false;
}, { passive: true });
log.addEventListener("load", keepBottom, true);           // an image (or a frame) loaded: it took its height
if (typeof MutationObserver === "function") {
  new MutationObserver(keepBottom).observe(log, { childList: true, subtree: true, characterData: true });
}
if (typeof ResizeObserver === "function") new ResizeObserver(keepBottom).observe(log);

function scrollDown(force = false) {
  const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 160;
  if (force) stuck = true;
  if (force || nearBottom) log.scrollTop = log.scrollHeight;
}

// ------------------------------------------------------------------ header
function buildHeader(title) {
  header.replaceChildren();
  // Left: the chat's title; right: bookmarks, past chats (clock), CarlEgid's extra actions, new chat
  const name = el("div", "title");
  name.append(el("span", "title-text", title || "CarlEgid"));
  if (setup.engineVersion) name.append(el("span", "engine-version", `CarlEgid ${setup.engineVersion}`));   // the engine's version
  const actions = el("div", "header-actions");
  const bookmark = iconButton(pinned ? "bookmarkFilled" : "bookmark", t("Bookmarks"), () => vscode.postMessage({ type: "listBookmarks" }),
    pinned ? "bookmarked" : "");
  bookmark.id = "bookmarks";
  const history = iconButton("history", t("Past chats"), () => vscode.postMessage({ type: "listConversations" }));
  history.id = "sessions";
  actions.append(
    bookmark,
    history,
    iconButton("more", t("More actions"), (event) => openMoreMenu(event.currentTarget)),
    iconButton("newChat", t("New chat"), () => vscode.postMessage({ type: "newChat" }), "new-chat"),
  );
  header.append(name, actions);
}

function menu(anchor, items, className = "") {
  closeMenus();
  const list = el("div", `menu ${className}`.trim());
  list.setAttribute("role", "menu");
  for (const item of items) {
    if (item.separator) {
      list.append(el("div", "menu-separator"));
      continue;
    }
    const row = el("button", `menu-item${item.active ? " active" : ""}`);
    row.type = "button";
    row.setAttribute("role", "menuitem");
    if (item.icon) row.insertAdjacentHTML("afterbegin", I[item.icon]);
    row.append(el("span", "menu-label", item.label));
    if (item.detail) row.append(el("span", "menu-detail", item.detail));
    if (item.title) row.title = item.title;          // the longer explanation, on hover
    row.addEventListener("click", () => { closeMenus(); item.run(); });
    list.append(row);
  }
  document.body.append(list);
  const box = anchor.getBoundingClientRect();
  list.style.top = `${Math.round(box.bottom + 4)}px`;
  if (className.includes("from-left")) list.style.left = `${Math.max(8, Math.round(box.left))}px`;
  else list.style.right = `${Math.max(8, Math.round(window.innerWidth - box.right))}px`;
  // Always inside the window: upward when there is no room below (a right click near the input box), and
  // pulled back from the right edge
  requestAnimationFrame(() => {
    const placed = list.getBoundingClientRect();
    if (placed.bottom > window.innerHeight - 8) {
      const above = (box.top ?? box.bottom) - placed.height - 4;
      list.style.top = `${Math.max(8, Math.round(above))}px`;
    }
    if (placed.right > window.innerWidth - 8) list.style.left = `${Math.max(8, Math.round(window.innerWidth - placed.width - 8))}px`;
  });
  setTimeout(() => document.addEventListener("click", closeMenus, { once: true }), 0);
  return list;
}

function closeMenus() {
  document.querySelectorAll(".menu").forEach((node) => node.remove());
}

function command(type, extra = {}) {
  return () => vscode.postMessage({ type, ...extra });
}

function openMoreMenu(anchor) {
  menu(anchor, [
    { icon: "diff", label: t("Review the changes"), run: command("openReview") },
    { icon: "search", label: t("Review my diff"), run: command("command", { name: "reviewDiff" }) },
    { icon: "pulse", label: t("Open the Run page"), run: command("openRun") },
    { separator: true },
    { icon: "globe", label: t("Open the chat in the browser"), run: command("openBrowser") },
  ]);
}

function shortDate(value) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  const today = new Date().toDateString() === date.toDateString();
  return today ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : date.toLocaleDateString();
}

function showConversations(items, current, bookmarks = false) {
  const anchor = bookmarks ? document.getElementById("bookmarks") : document.getElementById("sessions");
  const list = menu(anchor, [], "history-menu");
  if (bookmarks) {
    const toggle = el("button", "menu-item");
    toggle.type = "button";
    toggle.insertAdjacentHTML("afterbegin", pinned ? I.bookmarkFilled : I.bookmark);
    toggle.append(el("span", "menu-label", pinned ? t("Remove the bookmark of this chat") : t("Bookmark this chat")));
    toggle.addEventListener("click", () => { closeMenus(); vscode.postMessage({ type: "bookmark", pinned: !pinned }); });
    list.append(toggle, el("div", "menu-separator"));
  }
  const search = el("input", "menu-search");
  search.placeholder = t("Search chats");
  const body = el("div", "menu-body");
  const fill = () => {
    const query = search.value.trim().toLowerCase();
    body.replaceChildren();
    const shown = (items || []).filter((item) => !query || String(item.title || "").toLowerCase().includes(query));
    if (!shown.length) body.append(el("div", "menu-empty", bookmarks ? t("No bookmarked chats") : t("No chats")));
    for (const item of shown.slice(0, 80)) {
      const row = el("button", `menu-item${item.id === current ? " active" : ""}`);
      row.type = "button";
      if (item.pinned) row.insertAdjacentHTML("afterbegin", I.bookmarkFilled);
      row.append(el("span", "menu-label", item.title || t("New chat")), el("span", "menu-detail", shortDate(item.updated_at)));
      row.addEventListener("click", () => { closeMenus(); vscode.postMessage({ type: "openConversation", id: item.id }); });
      // The trash button beside each chat (the owner, 2026-11-20): the extension asks to confirm, then deletes it
      const remove = iconButton("trash", t("Delete chat"), (event) => {
        event.stopPropagation();
        closeMenus();
        vscode.postMessage({ type: "deleteConversation", id: item.id, title: item.title || "", bookmarks });
      }, "menu-row-delete");
      const line = el("div", "menu-row");
      line.append(row, remove);
      body.append(line);
    }
  };
  search.addEventListener("input", fill);
  search.addEventListener("click", (event) => event.stopPropagation());
  list.append(search, body);
  fill();
  search.focus();
}
