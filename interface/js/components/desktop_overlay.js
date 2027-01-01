// @ts-check
/**
 * DESK-05: the desktop agent's overlay in the CarlEgid window (desktop_agent.overlay). desktop_chip.js imports this
 * module only when the engine answers GET /api/system/desktop-agent/overlay (404 while the switch is off), and only
 * while a chat's Desktop chip is on. Never the composer: the bar floats over the page.
 *   the bar      movable by dragging its grip (the place is remembered), always in view while the chip is on: the
 *                mode, listening, capturing, the target, the next action and what happened last; the execution speed
 *                (deliberate / balanced / fast, apart from the model choice); the ink items, each with its own clear
 *                button, Clear all and Stop
 *   the ink      desktop_ink.js over the shared screen's preview (the fallback of every desktop); the X11 window
 *                draws the same ink on the screen itself where it runs
 *   the engine   a long poll (?since=<version>&wait=25): nothing is asked while nothing changes; a frame fence
 *                (state.fence) hides the ink first, then says so (PUT .../overlay/view)
 *   shortcuts    desktop_agent.overlay_keys (clear, bar, stop), while this window has the focus
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { createInk, spoken } from "./desktop_ink.js";
import { showToast } from "./toast.js";

const PATH = "/api/system/desktop-agent/overlay";
const WAIT_S = 25;
const RETRY_MS = 3000;
const POSITION_KEY = "carlegid.desktopOverlayBar";
const SHOWN_ITEMS = 6;
export const SPEEDS = [
  { id: "deliberate", label: mark("Deliberate"), hint: mark("Deliberate: each next action is shown for about a second before CarlEgid does it.") },
  { id: "balanced", label: mark("Balanced"), hint: mark("Balanced: each next action is shown briefly before CarlEgid does it.") },
  { id: "fast", label: mark("Fast"), hint: mark("Fast: CarlEgid acts without waiting.") },
];
const MODES = { guide: mark("Guide"), simulation: mark("Simulation"), background: mark("In background"), direct: mark("Direct") };
const KIND_WORDS = { pointer: mark("Pointer"), arrow: mark("Arrow"), box: mark("Box"), circle: mark("Circle"),
  highlight: mark("Highlight"), note: mark("Note") };

/** "ctrl+alt+k" matched against a key event. */
export function matches(/** @type {string} */ combo, /** @type {KeyboardEvent} */ event) {
  const parts = String(combo || "").toLowerCase().split("+").map((part) => part.trim()).filter(Boolean);
  if (!parts.length) return false;
  const key = parts[parts.length - 1];
  const want = new Set(parts.slice(0, -1).map((part) => (part === "control" ? "ctrl" : part === "win" ? "super" : part)));
  return (event.key || "").toLowerCase() === key && event.ctrlKey === want.has("ctrl") && event.altKey === want.has("alt")
    && event.shiftKey === want.has("shift") && event.metaKey === want.has("super");
}

/**
 * @param {any} client the EngineClient
 * @param {any} first the first answer of GET /api/system/desktop-agent/overlay
 */
export function startDesktopOverlay(client, first) {
  /** @type {any} */
  let state = first;
  let on = false;
  let polling = false;
  let generation = 0;
  let viewSent = "";
  /** @type {any} */
  let waiting = 0;
  const ink = createInk();
  const status = el("div.desktop-overlay-status", { role: "status", "aria-live": "polite" });
  const lines = el("div.desktop-overlay-lines");
  const items = el("ul.desktop-overlay-items");
  // the choices built once: a long poll's answer never closes the list the owner has open
  const speed = el("select.desktop-overlay-speed", { "aria-label": t("Execution speed") },
    SPEEDS.map((choice) => el("option", { value: choice.id, text: t(choice.label) })));
  const grip = el("span.desktop-overlay-grip", { "aria-hidden": "true", text: "⠿" });
  const clearAll = el("button.secondary.small", { type: "button" });
  const stop = el("button.danger.small", { type: "button" });
  const bar = el("div.desktop-overlay-bar", { role: "region", hidden: true }, [
    el("div.desktop-overlay-head", {}, [grip, status, speed, clearAll, stop]), lines, items]);
  document.body.append(bar);

  /** Calls the engine; an error is shown and null returned. */
  const call = async (/** @type {string} */ path, /** @type {any} */ options) => {
    try { return await client.request(path, options); } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
      return null;
    }
  };

  const tellView = (/** @type {boolean} */ visible) => {
    const fence = Number(state?.fence || 0);
    const key = `${visible}:${fence}`;
    if (key === viewSent) return;
    viewSent = key;
    client.request(`${PATH}/view`, { method: "PUT", body: { visible, fence } }).catch(() => {});
  };

  const render = () => {
    bar.hidden = !on || state?.status?.bar === false;
    bar.setAttribute("aria-label", t("Desktop overlay"));
    grip.title = t("Drag to move");
    const s = state?.status || {};
    const parts = [t(MODES[/** @type {keyof typeof MODES} */ (s.mode)] || "Guide")];
    status.replaceChildren(el("strong", { text: parts[0] }),
      el("span.desktop-overlay-flag", { "data-on": String(Boolean(s.listening)), text: t("Listening") }),
      el("span.desktop-overlay-flag", { "data-on": String(Boolean(s.capturing)), text: t("Capturing") }));
    lines.replaceChildren(...["target", "next", "last"].filter((name) => s[name])
      .map((name) => el(`div.desktop-overlay-line.${name}`, { text: spoken(s[name]) })));
    speed.value = s.speed || "balanced";
    speed.title = t((SPEEDS.find((choice) => choice.id === speed.value) || SPEEDS[1]).hint);
    const list = Array.isArray(state?.items) ? state.items : [];
    items.replaceChildren(...list.slice(-SHOWN_ITEMS).map((/** @type {any} */ item) => el("li", {}, [
      el("span", { text: spoken(item.label || item.text) || t(KIND_WORDS[/** @type {keyof typeof KIND_WORDS} */ (item.kind)] || "Note") }),
      el("button.icon-button.small", { type: "button", "aria-label": t("Clear this ink"), title: t("Clear this ink"), text: "×",
        onclick: async () => { const next = await call(`${PATH}/ink/${encodeURIComponent(item.id)}`, { method: "DELETE" }); if (next) apply(next); } }),
    ])));
    items.hidden = !list.length;
    clearAll.textContent = t("Clear all");
    clearAll.disabled = !list.length;
    stop.textContent = t("Stop");
    stop.title = t("Stop the desktop agent now");
    bar.title = state?.x11 ? t("The ink is also drawn on your screen, never in the way of your clicks")
      : t("The ink is drawn over the shared screen here");
    const visible = on && ink.render(state);
    if (on) tellView(visible);
  };

  const apply = (/** @type {any} */ next) => {
    if (!next) return;
    if (next.fence && !state?.fence) ink.hide();        // the frame is being grabbed: hidden first, then said
    state = next;
    render();
    clearTimeout(waiting);
    lookAgain();
  };

  // ink waiting for a shared screen to draw on: looked for again every 2 s, only then (otherwise no timer at all)
  const lookAgain = () => {
    if (on && state?.items?.length && !ink.count) waiting = setTimeout(() => { render(); lookAgain(); }, 2000);
  };

  const loop = async () => {
    if (polling) return;
    polling = true;
    const mine = (generation += 1);
    while (on && mine === generation) {
      try {
        const lang = encodeURIComponent(currentLanguage());
        const since = state?.version ?? -1, asked = Date.now();
        const next = await client.request(`${PATH}?since=${since}&wait=${WAIT_S}&lang=${lang}`);
        apply(next);
        // an answer with nothing new that came back at once (a proxy, an engine of before): never a busy loop
        if (!(next?.version > since) && Date.now() - asked < 1000) await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
      } catch (_) {
        await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
      }
    }
    polling = false;
  };

  speed.addEventListener("change", async () => apply(await call(`${PATH}/speed`, { method: "PUT", body: { speed: speed.value } })));
  clearAll.addEventListener("click", async () => apply(await call(`${PATH}/ink`, { method: "DELETE" })));
  stop.addEventListener("click", async () => { ink.remove(); apply(await call(`${PATH}/stop`, { method: "POST" })); });

  // movable: dragged by its grip, the place remembered
  let start = /** @type {{x: number, y: number} | null} */ (null);
  const moveTo = (/** @type {number} */ left, /** @type {number} */ top) => {
    const maxLeft = Math.max(0, window.innerWidth - bar.offsetWidth), maxTop = Math.max(0, window.innerHeight - bar.offsetHeight);
    Object.assign(bar.style, { left: `${Math.min(Math.max(0, left), maxLeft)}px`, top: `${Math.min(Math.max(0, top), maxTop)}px`, right: "auto" });
  };
  grip.addEventListener("pointerdown", (/** @type {PointerEvent} */ event) => {
    const box = bar.getBoundingClientRect();
    start = { x: event.clientX - box.left, y: event.clientY - box.top };
    grip.setPointerCapture?.(event.pointerId);
  });
  grip.addEventListener("pointermove", (/** @type {PointerEvent} */ event) => { if (start) moveTo(event.clientX - start.x, event.clientY - start.y); });
  grip.addEventListener("pointerup", () => {
    start = null;
    try { localStorage.setItem(POSITION_KEY, JSON.stringify({ left: bar.offsetLeft, top: bar.offsetTop })); } catch (_) { /* optional */ }
  });
  try {
    const saved = JSON.parse(localStorage.getItem(POSITION_KEY) || "null");
    if (saved) moveTo(saved.left, saved.top);
  } catch (_) { /* the default place */ }

  document.addEventListener("keydown", async (event) => {
    const keys = state?.keys || {};
    if (!on) return;
    if (matches(keys.clear, event)) { event.preventDefault(); apply(await call(`${PATH}/ink`, { method: "DELETE" })); }
    else if (matches(keys.bar, event)) {
      event.preventDefault();
      apply(await call(`${PATH}/bar`, { method: "PUT", body: { show: state?.status?.bar === false } }));
    } else if (matches(keys.stop, event)) { event.preventDefault(); ink.remove(); apply(await call(`${PATH}/stop`, { method: "POST" })); }
  });

  return {
    /** @param {{on: boolean}} next the chat's chip */
    update(next) {
      on = Boolean(next.on);
      if (!on) { generation += 1; ink.remove(); tellView(false); }
      render();
      if (on) loop();
    },
    render,
  };
}
