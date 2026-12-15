// @ts-check
/**
 * What the phone shared to CarlEgid (RG-11, interface.share_target): service-worker.js kept the link, text or files
 * in this browser (Cache Storage "carlegid-share-inbox", never sent anywhere) and opened #/share/<id>. Here, after
 * the start-up's sign-in (the owner at this computer or a signed-in account, never a visitor), a card above the
 * message box shows it:
 *
 *   [share icon] Shared with CarlEgid           received 10:42
 *   the title, text and link, the files with their size
 *   Nothing is sent until you press Send.
 *   [ New chat with it ]  [ Discard ]
 *
 * "New chat with it" opens a new chat and fills the message box through its own API (setText, addFiles: the files
 * upload as attachments of that chat); nothing is sent. The message box itself is not changed. The item is removed
 * from the browser once used or discarded (the worker drops any left after a day). With interface.share_target off
 * the item is dropped unseen.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, formatBytes, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";

export const SHARE_CACHE = "carlegid-share-inbox";
const CARD_ID = "share-inbox-card";
const STYLE_ID = "share-inbox-style";

/** The signed-in user may receive it: the owner at this computer, or an account signed in from the network. */
export function mayReceive() {
  const config = appState.get("config");
  return Boolean(config && (config.access?.owner === true || appState.get("user")));
}

/**
 * The text a shared item puts in the message box: its title, text and link, each once.
 * @param {{ title?: string, text?: string, url?: string }} meta
 */
export function sharedText(meta) {
  const parts = [];
  for (const value of [meta.title, meta.text, meta.url]) {
    const text = String(value || "").trim();
    if (text && !parts.some((part) => part.includes(text))) parts.push(text);
  }
  return parts.join("\n");
}

/** @param {string} id */
async function readItem(id) {
  const cache = await caches.open(SHARE_CACHE);
  const answer = await cache.match(`/share-inbox/${id}/meta`);
  if (!answer) return null;
  const meta = await answer.json();
  const files = [];
  for (const [index, info] of (meta.files || []).entries()) {
    const saved = await cache.match(`/share-inbox/${id}/file/${index}`);
    if (saved) files.push(new File([await saved.blob()], info.name || "file", { type: info.type || "" }));
  }
  return { meta, files };
}

/** @param {string} id */
async function forget(id) {
  try {
    const cache = await caches.open(SHARE_CACHE);
    await Promise.all((await cache.keys()).filter((request) => new URL(request.url).pathname.startsWith(`/share-inbox/${id}/`))
      .map((request) => cache.delete(request)));
  } catch (_) { /* nothing kept */ }
}

function leaveShareHash() {
  const chat = appState.get("currentConversationId");
  history.replaceState(null, "", `${location.pathname}${location.search}${chat ? `#/c/${chat}` : ""}`);
}

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/share_inbox.css" }));
}

/**
 * The card above the message box.
 * @param {{ meta: any, files: File[] }} item
 * @param {{ onUse: () => void, onDiscard: () => void }} actions
 */
export function shareCard(item, actions) {
  const { meta, files } = item;
  const received = meta.received_at ? new Date(meta.received_at) : null;
  const text = sharedText(meta);
  return el(`section.share-inbox-card#${CARD_ID}`, { role: "region", "aria-label": t("Shared with CarlEgid") }, [
    el("header.share-inbox-header", {}, [
      icon(LUCIDE.share2),
      el("strong", { text: t("Shared with CarlEgid") }),
      received ? el("span.share-inbox-when", { text: t("received {time}", { time: received.toLocaleString() }) }) : null,
    ]),
    text ? el("p.share-inbox-text", { text }) : null,
    files.length ? el("ul.share-inbox-files", {}, files.map((file) => el("li", {}, [
      icon(LUCIDE.inbox), el("span", { text: file.name }), el("span.share-inbox-size", { text: formatBytes(file.size) })]))) : null,
    (meta.skipped || []).length ? el("p.share-inbox-note", {
      text: t("Too large to keep, not received: {names}", { names: meta.skipped.join(", ") }) }) : null,
    el("p.share-inbox-note", { text: t("Nothing is sent until you press Send.") }),
    el("div.share-inbox-actions", {}, [
      el("button.button.accent", { type: "button", text: t("New chat with it"), onclick: actions.onUse }),
      el("button.button", { type: "button", text: t("Discard"), onclick: actions.onDiscard }),
    ]),
  ]);
}

/**
 * Shows the shared item `id` ("unavailable": the share reached the server without the worker, nothing was kept).
 * @param {string} id
 * @param {{ newChat: () => Promise<any>, composer: any, runtime: { share_target?: boolean } }} context
 */
export async function showSharedItem(id, context) {
  if (id === "unavailable") {
    leaveShareHash();
    showToast(t("The share did not reach CarlEgid: open CarlEgid once on this device, then share again"), { error: true });
    return;
  }
  if (!context.runtime?.share_target) {
    await forget(id);
    leaveShareHash();
    showToast(t("Sharing to CarlEgid is off on this computer (interface.share_target): nothing was kept"), { error: true });
    return;
  }
  if (!mayReceive() || !("caches" in window)) return;          // signed out: the item waits for the next start
  const item = await readItem(id).catch(() => null);
  leaveShareHash();
  if (!item) {
    showToast(t("This share is no longer here: it was used, discarded or older than a day"));
    return;
  }
  loadStyle();
  document.getElementById(CARD_ID)?.remove();
  const close = () => { document.getElementById(CARD_ID)?.remove(); forget(id); };
  const card = shareCard(item, {
    onUse: async () => {
      close();
      await context.newChat();
      const text = sharedText(item.meta);
      if (text) context.composer.setText(text);
      if (item.files.length) await context.composer.addFiles(item.files);
    },
    onDiscard: close,
  });
  const box = context.composer.root;
  box?.parentElement?.insertBefore(card, box);
}
