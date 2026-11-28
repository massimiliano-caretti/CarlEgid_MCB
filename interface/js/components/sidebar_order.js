// @ts-check
/**
 * Reordering the pinned chats of the sidebar (UNS-19), loaded by sidebar.js at the first press on a chat that can be
 * dragged, or the first move (never at start-up). The order is kept per user on the engine (PUT /api/conversations/order,
 * engine/storage/conversation_store/chat_order.py), so every device shows it.
 *
 *   mouse      drag a pinned chat above or below another pinned one; drag any other chat onto the pinned ones (or
 *              onto "Drop here to pin" when none is pinned yet) and it is pinned at that place
 *   keyboard   Alt+↑ / Alt+↓ on a pinned chat moves it one place (a live line says where it went)
 *   menu       "Move up" / "Move down" in a pinned chat's menu (phones and touch screens)
 *
 * The date groups below stay chronological: their labels say when a chat was last used. Not offered while the
 * history is filtered by a search or shows the archived chats (the order of a partial list would be ambiguous).
 *
 * Pure helpers (tested in node): pinnedIds, placeAt, moveBy, applyOrder.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const STYLE_ID = "sidebar-order-style";
const ORDER_URL = "/api/conversations/order";

// -------------------------------------------------------------------------------------------- pure helpers

/** The ids of the pinned chats, in the order shown. @param {any[]} conversations */
export function pinnedIds(conversations) {
  return conversations.filter((chat) => chat.pinned).map((chat) => chat.id);
}

/**
 * The pinned order once `id` is dropped next to `targetId` (null: at the top), before it or after it.
 * @param {string[]} ids @param {string} id @param {string|null} targetId @param {boolean} after
 */
export function placeAt(ids, id, targetId, after) {
  const rest = ids.filter((item) => item !== id);
  if (targetId === null || targetId === id) return targetId === id ? ids.slice() : [id, ...rest];
  const at = rest.indexOf(targetId);
  if (at < 0) return [...rest, id];
  rest.splice(after ? at + 1 : at, 0, id);
  return rest;
}

/** The pinned order with `id` moved by `delta` places (clamped). @param {string[]} ids @param {string} id @param {number} delta */
export function moveBy(ids, id, delta) {
  const from = ids.indexOf(id);
  if (from < 0) return ids.slice();
  const to = Math.max(0, Math.min(ids.length - 1, from + delta));
  const moved = ids.filter((item) => item !== id);
  moved.splice(to, 0, id);
  return moved;
}

/**
 * The history with these chats pinned in this order on top, the others as they were (what the engine returns next).
 * @param {any[]} conversations @param {string[]} ids
 */
export function applyOrder(conversations, ids) {
  const byId = new Map(conversations.map((chat) => [chat.id, chat]));
  const placed = ids.filter((id) => byId.has(id)).map((id, index) => ({ ...byId.get(id), pinned: true, sort_order: index }));
  const listed = new Set(ids);
  return [...placed, ...conversations.filter((chat) => !listed.has(chat.id))];
}

// ------------------------------------------------------------------------------------------------ the sidebar

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head?.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/sidebar_order.css" }));
}

/** True when the history shows the whole list (no search, not the archived chats). */
export function reorderable() {
  return !appState.get("showArchived") && !appState.get("search");
}

/**
 * Wires the drag, the keys and the menu moves on the sidebar's list once; returns { move, onKey }.
 * @param {any} sidebar  the Sidebar (its list, client, render and reload)
 */
export function enableReorder(sidebar) {
  if (sidebar.reorder) return sidebar.reorder;
  loadStyle();
  loadPageCatalog("sidebar_order");               // its few texts (i18n/pages/sidebar_order), never at start-up
  const list = sidebar.list;
  const live = el("div.visually-hidden", { role: "status", "aria-live": "polite" });
  list.parentNode?.append(live);
  let dragged = null;           // the id being dragged
  let zone = null;              // "Drop here to pin" while an unpinned chat is dragged

  const save = async (ids, focusId) => {
    const before = appState.get("conversations");
    appState.set({ conversations: applyOrder(before, ids) });          // at once; the engine confirms below
    if (focusId) list.querySelector?.(`[data-id="${focusId}"] .conversation-title`)?.focus?.();
    try {
      await sidebar.client.request(ORDER_URL, { method: "PUT", body: { ids } });
    } catch (error) {
      showToast(t("The order of the chats was not saved: {error}", { error: error.message }), { error: true });
      sidebar.reload();
    }
  };
  const move = (id, delta) => {
    const ids = pinnedIds(appState.get("conversations"));
    const next = moveBy(ids, id, delta);
    const place = next.indexOf(id) + 1;
    if (next.join() === ids.join()) {
      live.textContent = delta < 0 ? t("Already the first pinned chat") : t("Already the last pinned chat");
      return;
    }
    live.textContent = t("Moved to place {place} of {count}", { place, count: next.length });
    save(next, id);
  };
  const clearMarks = () => {
    list.querySelectorAll(".drop-before, .drop-after, .dragging").forEach((node) => node.classList.remove("drop-before", "drop-after", "dragging"));
  };
  const endDrag = () => { dragged = null; clearMarks(); zone?.remove(); zone = null; };
  const targetOf = (event) => {
    const node = event.target?.closest?.(".conversation-item[data-pinned], .pin-drop-zone");
    if (!node || !dragged) return null;
    if (node.classList.contains("pin-drop-zone")) return { node, id: null, after: false };
    const rect = node.getBoundingClientRect();
    return { node, id: node.dataset.id, after: event.clientY > rect.top + rect.height / 2 };
  };

  /** The start of a drag (also the one begun before this module arrived, sidebar.js pendingDrag). */
  const begin = (item) => {
    dragged = item.dataset.id;
    item.classList.add("dragging");
    if (!item.dataset.pinned && !list.querySelector(".conversation-item[data-pinned]")) {
      zone = el("div.pin-drop-zone", { text: t("Drop here to pin") });
      list.prepend(zone);
    }
  };
  list.addEventListener("dragstart", (event) => {
    const item = event.target?.closest?.(".conversation-item[draggable='true']");
    if (!item || !reorderable()) { event.preventDefault?.(); return; }
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", item.textContent || "");
    }
    begin(item);
  });
  list.addEventListener("dragover", (event) => {
    const target = targetOf(event);
    if (!target) return;
    event.preventDefault();                        // a drop is allowed here
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    clearMarks();
    list.querySelector(`[data-id="${dragged}"]`)?.classList.add("dragging");
    if (target.id === null) target.node.classList.add("over");
    else target.node.classList.add(target.after ? "drop-after" : "drop-before");
  });
  list.addEventListener("drop", (event) => {
    const target = targetOf(event);
    const id = dragged;
    endDrag();
    if (!target || !id) return;
    event.preventDefault();
    const next = placeAt(pinnedIds(appState.get("conversations")), id, target.id, target.after);
    live.textContent = t("Moved to place {place} of {count}", { place: next.indexOf(id) + 1, count: next.length });
    save(next, null);
  });
  list.addEventListener("dragend", endDrag);
  const pending = sidebar.pendingDrag && list.querySelector?.(`[data-id="${sidebar.pendingDrag}"]`);
  sidebar.pendingDrag = null;
  if (pending && reorderable()) begin(pending);

  /** Alt+↑ / Alt+↓ on a pinned chat (sidebar.js passes the first one, pressed before this module was loaded). */
  const onKey = (event) => {
    if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown") || !reorderable()) return;
    const item = event.target?.closest?.(".conversation-item[data-pinned]");
    if (!item) return;
    event.preventDefault?.();
    move(item.dataset.id, event.key === "ArrowUp" ? -1 : 1);
  };
  list.addEventListener("keydown", onKey);
  sidebar.reorder = { move, onKey };
  return sidebar.reorder;
}
