// @ts-check
/**
 * Script graph pauses waiting for the person (carlegid_sdk.graph, PC-6.2), shown wherever he is in the interface.
 *
 * A pause is a permission dialog of its run's chat, but it streams to the script that asked it, never to a chat turn
 * this page watches: GET /api/graphs/pending (engine/agents/recipes/graph_pauses.py) lists the person's own pauses.
 * Each one gets a card (graph_pause_card.js, its style and its strings loaded only when a pause waits) in a dock under
 * the top bar, outside the chat and the chat bar: it never takes the focus from what the person is typing, a polite
 * announcement says it arrived, Tab reaches it right after the top bar. A pause answered elsewhere (the script's own
 * approver, the terminal), expired or withdrawn leaves at the next look. The bell's notice (the engine's) says the same
 * while the page is in the background, when nothing is asked here.
 *
 * Looks every POLL_MS, every QUICK_MS while a card is shown, and at once when the page comes back to the front.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const ROUTE = "/api/graphs/pending";
const POLL_MS = 10000;
const QUICK_MS = 4000;                   // a card is shown: an answer given elsewhere or an expiry leaves quickly
const SETTLED_MS = 1400;                 // an answered card shows its outcome this long
const STYLE_ID = "graph-pause-style";
const MIN_DOCK_PX = 140;                 // the dock's least height where it meets the chat bar (it scrolls inside)
const GAP_PX = 10;

/** @type {any} */
let client = null;
/** @type {((id: string) => void) | undefined} */
let openChat;
/** @type {HTMLElement | null} */
let dock = null;
/** @type {HTMLElement | null} */
let announcer = null;
/** @type {Map<string, { node: HTMLElement, update: (pause: any) => void, collapse: (on: boolean) => void }>} */
const cards = new Map();
/** @type {Promise<any> | null} */
let loading = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let timer = null;
let looking = false;

/** The card's code, style and strings, once (a failure leaves the bell's notice as the only sign). */
function loadCard() {
  if (!loading) {
    if (!document.getElementById(STYLE_ID)) {
      document.head?.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/graph_pause.css" }));
    }
    loading = Promise.all([import("./graph_pause_card.js"), import("../i18n/page_catalog.js").then((m) => m.loadPageCatalog("graph_pause"))])
      .then(([module]) => module)
      .catch((error) => { loading = null; throw error; });
  }
  return loading;
}

/** The dock, made on first use: right after the top bar (Tab order), drawn over the page's corner. */
function ensureDock() {
  if (dock) return dock;
  announcer = el("p.gp-announcer", { role: "status", "aria-live": "polite" });
  dock = el("section.gp-dock#graph-pause-dock", { hidden: true }, [announcer]);
  const topbar = document.querySelector?.(".topbar");
  if (topbar?.parentNode) topbar.after(dock);
  else document.body.append(dock);
  return dock;
}

/**
 * The dock starts under the top bar and never covers the chat bar: where they share the width it ends above the bar
 * (and scrolls inside). Only read, never changed: the chat bar stays as it is.
 */
function fitDock() {
  if (!dock || dock.hidden) return;
  const topbar = document.querySelector?.(".topbar")?.getBoundingClientRect?.();
  if (topbar) dock.style.top = `${Math.round(topbar.bottom + GAP_PX)}px`;
  const bar = document.querySelector?.(".composer-area")?.getBoundingClientRect?.();
  const own = dock.getBoundingClientRect?.();
  if (!bar || !own) return;
  const shared = bar.left < own.right && bar.right > own.left && bar.top > own.top;
  dock.style.maxHeight = shared ? `${Math.max(MIN_DOCK_PX, bar.top - own.top - GAP_PX)}px` : "";
}

// ---------------------------------------------------------------------------
// Looking at the engine
// ---------------------------------------------------------------------------

/** One look: new pauses get a card, gone ones leave, the others update their expiry. */
export async function refreshGraphPauses() {
  if (!client || looking) return;
  looking = true;
  try {
    const answer = await client.request(ROUTE);
    await show(Array.isArray(answer?.pauses) ? answer.pauses : []);
  } catch (_) {
    /* the engine is away or older: the cards stay as they were, the next look tries again */
  } finally {
    looking = false;
  }
}

/** @param {any[]} pauses */
async function show(pauses) {
  const box = ensureDock();
  const waiting = new Set(pauses.map((pause) => String(pause.request_id)));
  for (const [id, card] of cards) {
    if (!waiting.has(id) && !card.node.classList.contains("settled")) remove(id);
  }
  const fresh = pauses.filter((pause) => !cards.has(String(pause.request_id)));
  if (fresh.length) {
    const module = await loadCard();                   // with the strings: the labels below are translated
    box.setAttribute("aria-label", t("Graph pauses waiting for you"));
    for (const pause of fresh) {
      const card = module.renderGraphPauseCard(pause, { client, openChat, onSettled: settled });
      if (cards.size) card.collapse(true);              // the first pause open, the others folded under it
      cards.set(String(pause.request_id), card);
      box.append(card.node);
    }
    if (announcer) {
      const pause = fresh[0];
      announcer.textContent = t("A graph is waiting for your decision: {graph}, step {node}", { graph: pause.graph, node: pause.node });
    }
  }
  for (const pause of pauses) cards.get(String(pause.request_id))?.update(pause);
  box.hidden = cards.size === 0;
  fitDock();
}

/** @param {string} id */
function remove(id) {
  const first = cards.keys().next().value === id;
  cards.get(id)?.node.remove();
  cards.delete(id);
  if (first) cards.values().next().value?.collapse(false);    // the open one left: the next in line opens
  if (dock) dock.hidden = cards.size === 0;
}

/** An answered card shows its outcome a moment, then leaves; the engine is asked again soon. @param {string} id */
function settled(id) {
  setTimeout(() => remove(id), SETTLED_MS);
  schedule(SETTLED_MS);
}

/** @param {number} [delay] */
function schedule(delay) {
  if (timer) clearTimeout(timer);
  timer = setTimeout(async () => {
    timer = null;
    if (!document.hidden) await refreshGraphPauses();
    schedule();
  }, delay ?? (cards.size ? QUICK_MS : POLL_MS));
}

/** Once, from the app shell. @param {any} sidebar */
export function startGraphPauses(sidebar) {
  client = sidebar.client;
  openChat = (id) => sidebar.handlers?.onSelect?.(id);
  document.addEventListener?.("visibilitychange", () => { if (!document.hidden) refreshGraphPauses(); });
  globalThis.window?.addEventListener?.("resize", fitDock);
  refreshGraphPauses();
  schedule();
}
