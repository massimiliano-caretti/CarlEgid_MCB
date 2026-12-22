/**
 * The context ring's panel (the owner, 2026-12-22): a click on the ring of the chat bar opens it, like the context
 * view of Claude Code's /context, and the "Compact" button lives inside it (the ring no longer compacts at once).
 *
 *   header    the model and "used of window tokens", the percentage, measured or estimated
 *   grid      10 x 10 squares, one per cent of the window, coloured by part (the hover links a square and its row)
 *   legend    every part with its tokens and share: system prompt, tool definitions, memories, documents, context of
 *             the turn, conversation, tool results, free space, the room kept for the answer (past it the older
 *             part of the chat is summarised automatically)
 *   archive   what the virtual context keeps outside the window (recalled when needed)
 *   Compact   compact_chat.js (POST /api/conversations/{id}/compact); off during an answer or without a chat
 *
 * The numbers: the total is the context_usage event's (`measured`: the model's own count after the call); the split by
 * part is the engine's estimate of the same request (the event's `breakdown`, engine/agents/chat/context_usage.py
 * parts_of), scaled to the total and said to be estimated. A chat just opened has no live event: the split comes from
 * GET /api/conversations/{id}/context (the chat's last request, kept in the engine's memory), else only the total.
 *
 * Loaded on the first click (module, stylesheet css/context_panel.css and the page catalog "context_panel"): the
 * start-up does not carry it. A non-modal popover above the ring: Escape, a click outside or x close it and give the
 * focus back to the ring.
 */

import { currentLocale, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";

const PANEL_ID = "context-panel";
const STYLE_ID = "context-panel-style";
const CELLS = 100;                          // one square per cent of the window

/** The parts in the order of the grid (the engine's PARTS), then the empty room. */
const PARTS = [
  { id: "system", label: () => t("System prompt") },
  { id: "tools", label: () => t("Tool definitions") },
  { id: "memories", label: () => t("Memories") },
  { id: "documents", label: () => t("Documents") },
  { id: "turn_context", label: () => t("Context of the turn"), hint: () => t("Time, place, project map, environment and instructions of this turn") },
  { id: "conversation", label: () => t("Conversation") },
  { id: "tool_results", label: () => t("Tool results") },
];
const ROOM = [
  { id: "free", label: () => t("Free space") },
  { id: "reserve", label: () => t("Kept for the answer"),
    hint: () => t("Room left for the answer: when the chat grows into it, the older part is summarised automatically") },
];

/** Splits `total` into whole numbers proportional to `values` (largest remainder: they add up to `total`). */
export function apportion(values, total) {
  const sum = values.reduce((a, b) => a + b, 0);
  if (!sum || total <= 0) return values.map(() => 0);
  const exact = values.map((value) => (value * total) / sum);
  const whole = exact.map(Math.floor);
  let left = total - whole.reduce((a, b) => a + b, 0);
  const order = exact.map((value, index) => [value - whole[index], index]).sort((a, b) => b[0] - a[0]);
  for (const [, index] of order) { if (left-- <= 0) break; whole[index] += 1; }
  return whole;
}

/**
 * What the panel shows (pure): usage = the controller's last context_usage ({used, window, measured, breakdown,
 * reserve, model, archived_items, archived_tokens} or null), fetched = GET .../context (or null).
 */
export function contextView(usage, fetched = null) {
  const fromRoute = fetched?.available ? fetched : null;
  const window = usage?.window || fromRoute?.num_ctx || 0;
  const used = usage?.window ? Math.max(0, usage.used || 0) : (fromRoute?.total || 0);
  const raw = usage?.breakdown
    || (fromRoute ? Object.fromEntries((fromRoute.parts || []).map((part) => [part.id, part.tokens])) : null);
  const view = { window, used, measured: Boolean(usage?.measured), model: usage?.model || fromRoute?.model || "",
    percent: window ? Math.min(100, Math.round((used / window) * 100)) : 0, split: Boolean(raw), parts: [],
    archived: usage?.archived_items ? { items: usage.archived_items, tokens: usage.archived_tokens || 0 } : null,
    saved: fetched && !fetched.available ? fetched.conversation || 0 : null };
  if (!window) return view;
  const known = raw ? PARTS.filter((part) => raw[part.id] > 0) : [];
  const tokens = raw ? apportion(known.map((part) => raw[part.id]), used) : [];      // the split, scaled to the total
  const room = Math.max(0, window - used);
  const reserve = Math.min(room, Math.max(0, usage?.reserve || 0));
  const rows = [
    ...(raw ? known.map((part, index) => ({ ...part, tokens: tokens[index] }))
      : [{ id: "used", label: () => t("In use"), tokens: used }]),
    { ...ROOM[0], tokens: room - reserve },
    ...(reserve ? [{ ...ROOM[1], tokens: reserve }] : []),
  ];
  const cells = apportion(rows.map((row) => row.tokens), CELLS);
  // A part too small for a square of its own still gets one (taken from the free space): every row has its colour
  const free = rows.findIndex((row) => row.id === "free");
  rows.forEach((row, index) => {
    if (row.tokens > 0 && !cells[index] && index !== free && cells[free] > 0) { cells[index] = 1; cells[free] -= 1; }
  });
  view.parts = rows.map((row, index) => ({ id: row.id, label: row.label(), hint: row.hint?.() || "", tokens: row.tokens,
    share: Math.round((row.tokens / window) * 1000) / 10, cells: cells[index] }));
  return view;
}

const compact = (value) => new Intl.NumberFormat(currentLocale(), { notation: "compact", maximumFractionDigits: 1 })
  .format(Number(value) || 0);
const full = (value) => Number(value || 0).toLocaleString(currentLocale());
const share = (value) => `${new Intl.NumberFormat(currentLocale(), { maximumFractionDigits: 1 }).format(value)}%`;

// ---------------------------------------------------------------- the popover

let open = null;            // { panel, anchor, client, usage(), fetched, compacting }

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/context_panel.css", onload: resolve, onerror: resolve }));
  });
}

/** Opens the panel (or closes it when open). usage: () => the controller's last context_usage. */
export async function toggleContextPanel({ client, anchor, usage }) {
  if (open) { closeContextPanel(true); return; }
  await Promise.all([loadStyle(), loadPageCatalog("context_panel")]);
  if (open) return;
  const panel = el(`div.context-panel#${PANEL_ID}`, { role: "dialog", "aria-modal": "false", "aria-labelledby": "context-panel-title", tabindex: "-1" });
  open = { panel, anchor, client, usage, fetched: null, compacting: false };
  document.body.append(panel);
  render();
  place();
  anchor?.setAttribute("aria-expanded", "true");
  anchor?.setAttribute("aria-controls", PANEL_ID);
  document.addEventListener("pointerdown", onOutside, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", place);
  panel.focus({ preventScroll: true });
  fetchSplit();
}

export function closeContextPanel(focusAnchor = false) {
  if (!open) return;
  const { panel, anchor } = open;
  open = null;
  panel.remove();
  document.removeEventListener("pointerdown", onOutside, true);
  document.removeEventListener("keydown", onKey, true);
  window.removeEventListener("resize", place);
  anchor?.setAttribute("aria-expanded", "false");
  if (focusAnchor) anchor?.focus();
}

/** A new context_usage of the chat on screen (chat_controller.updateContextMeter): the open panel follows it. */
export function updateContextPanel() {
  if (open && !open.compacting) render();
}

function onOutside(event) {
  if (open && !open.panel.contains(event.target) && !open.anchor?.contains(event.target)) closeContextPanel();
}

function onKey(event) {
  if (event.key === "Escape" && open) { event.stopPropagation(); closeContextPanel(true); }
}

/** Above the ring, its right edge on the ring's (below it when the ring is near the top); a sheet on a phone. */
function place() {
  if (!open) return;
  const { panel, anchor } = open;
  const rect = anchor?.getBoundingClientRect?.() || { top: window.innerHeight - 80, bottom: window.innerHeight - 50, right: window.innerWidth - 8 };
  const above = rect.top >= Math.min(420, window.innerHeight - rect.bottom);
  panel.style.bottom = above ? `${Math.max(8, Math.round(window.innerHeight - rect.top + 10))}px` : "";
  panel.style.top = above ? "" : `${Math.round(rect.bottom + 10)}px`;
  panel.style.maxHeight = `${Math.max(200, Math.round((above ? rect.top : window.innerHeight - rect.bottom) - 20))}px`;
  panel.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right - 8))}px`;
}

/** A chat with a live split needs nothing; otherwise the engine's last request of this chat (cheap: in memory). */
async function fetchSplit() {
  const state = open;
  const id = appState.get("currentConversationId");
  if (!state || !id || state.usage()?.breakdown || typeof state.client?.contextBreakdown !== "function") return;
  state.loading = true;
  render();
  try { state.fetched = await state.client.contextBreakdown(id); } catch (_) { state.fetched = null; }
  state.loading = false;
  if (open === state && appState.get("currentConversationId") === id) render();
}

function render() {
  const state = open;
  const view = contextView(state.usage(), state.fetched);
  const close = el("button.context-panel-close", { type: "button", "aria-label": t("Close"), title: t("Close"),
    text: "×", onclick: () => closeContextPanel(true) });
  const header = el("header.context-panel-header", {}, [
    el("div", {}, [el("h2.context-panel-title#context-panel-title", { text: t("Context usage") }),
      view.model ? el("p.context-panel-model", { text: view.model }) : null]),
    close,
  ]);
  const body = view.window ? [summary(view), chart(view), notes(view, state)]
    : [el("p.context-panel-empty", { text: t("Nothing measured yet: the context in use appears after the first answer.") }),
      view.saved ? el("p.context-panel-note", { text: t("The saved conversation is about {tokens} tokens ({count} messages).",
        { tokens: full(view.saved), count: state.fetched?.messages || 0 }) }) : null];
  // A live update keeps the focus where it was (a turn sends one per step) and plays the filling only once
  const focused = state.panel.contains(document.activeElement) && document.activeElement !== state.panel
    ? document.activeElement.classList?.[0] : null;
  state.panel.replaceChildren(header, ...body, footer(state));
  if (focused) state.panel.querySelector(`.${focused}`)?.focus({ preventScroll: true });
  if (!state.shown && view.parts.length) {
    state.shown = true;
    state.panel.classList.add("intro");
    setTimeout(() => state.panel.classList.remove("intro"), 900);
  }
}

function summary(view) {
  return el("div.context-panel-summary", {}, [
    el("p.context-panel-total", {}, [el("strong", { text: compact(view.used) }),
      el("span", { text: t("of {window} tokens", { window: compact(view.window) }) })]),
    el(`span.context-panel-percent${view.percent >= 75 ? ".high" : ""}`, { text: `${view.percent}%` }),
    el(`span.context-panel-badge${view.measured ? ".measured" : ""}`, {
      text: view.measured ? t("Measured by the model") : t("Estimated") }),
  ]);
}

function chart(view) {
  const grid = el("div.context-grid", { role: "img", "aria-label": t("{percent}% of the context in use", { percent: view.percent }) });
  let index = 0;
  for (const part of view.parts) {
    for (let n = 0; n < part.cells; n += 1) {
      grid.append(el(`span.context-cell.part-${part.id}`, { "data-part": part.id, style: `--i:${index}`,
        title: `${part.label}: ${full(part.tokens)}` }));
      index += 1;
    }
  }
  const legend = el("ul.context-legend", {}, view.parts.map((part) => el(`li.context-legend-row`, {
    "data-part": part.id, title: part.hint || null }, [
    el(`span.context-swatch.part-${part.id}`, { "aria-hidden": "true" }),
    el("span.context-legend-label", { text: part.label }),
    el("span.context-legend-tokens", { text: compact(part.tokens) }),
    el("span.context-legend-share", { text: share(part.share) }),
  ])));
  const focus = (id) => {
    for (const node of [...grid.children, ...legend.children]) node.classList.toggle("dim", Boolean(id) && node.dataset.part !== id);
  };
  for (const node of [grid, legend]) {
    node.addEventListener("mouseover", (event) => focus(event.target.closest?.("[data-part]")?.dataset.part));
    node.addEventListener("mouseleave", () => focus(null));
  }
  return el("div.context-panel-chart", {}, [grid, legend]);
}

function notes(view, state) {
  const lines = [];
  if (view.split) {
    lines.push(view.measured ? t("The total is the model's own count; the split by part is estimated from the text.")
      : t("Estimated from the text of the request, before the model reads it."));
  } else {
    lines.push(state.loading ? t("Loading the split by part…") : t("The split by part appears after the next answer."));
  }
  if (view.archived) {
    lines.push(t("{count} earlier items (about {tokens} tokens) are archived: CarlEgid recalls them when they are needed.",
      { count: view.archived.items, tokens: full(view.archived.tokens) }));
  }
  return el("div.context-panel-notes", {}, lines.map((text) => el("p.context-panel-note", { text })));
}

function footer(state) {
  const busy = Boolean(appState.get("busy"));
  const chat = Boolean(appState.get("currentConversationId"));
  const reason = busy ? t("Wait for CarlEgid to finish answering")
    : !chat ? t("There is no conversation to compact yet")
      : t("Summarises the older part of the chat now, so the next answers start lighter. Every message stays in the history.");
  const button = el("button.button.accent.context-panel-compact", { type: "button", disabled: busy || !chat || state.compacting,
    text: state.compacting ? t("Compacting the conversation…") : t("Compact"), onclick: () => runCompact(state) });
  return el("footer.context-panel-footer", {}, [el("p.context-panel-reason", { text: reason }), button]);
}

async function runCompact(state) {
  if (state.compacting || appState.get("busy") || !appState.get("currentConversationId")) return;
  state.compacting = true;
  render();
  let result = null;
  try {
    result = await (await import("./compact_chat.js")).compactChat(state.client);   // its own toast on an error
  } finally {
    state.compacting = false;
  }
  if (result && open === state) closeContextPanel();        // the summary dialog takes over
  else if (open === state) render();
}

// The chat on screen changes: the panel belongs to the old one; an answer starts or ends: the button follows
appState.on("currentConversationId", () => closeContextPanel());
appState.on("busy", () => { if (open && !open.compacting) render(); });
