// @ts-check
/**
 * The browser pane beside the chat (UNS-26): what CarlEgid's browser does in this chat, live and read-only, with the
 * controls to stop it or take the page over, and an address bar of its own on the same browser.
 * Loaded on demand (the first browser step of a chat: chat_events.js; or /browser: slash_commands.js), with its own
 * stylesheet and translations (i18n/pages/browser_pane); nothing of it at start-up. The engine side is
 * engine/api/routes/integrations/browser_pane.py (owner only).
 *
 *   picture     the page as the engine's stream sends it (GET .../stream, Server-Sent Events: pictures after every
 *               step and, while the pane is shown, on every repaint, throttled by the engine); no polling, and the
 *               stream is closed while the pane is hidden or the tab is in the background
 *   address     the address bar opens a page in the same browser, under the same web rules (sites, WEB button,
 *               temporary chat); "Open in your browser" hands the address to the user's own browser
 *   Stop        stops the answer in progress (as the chat's Stop)
 *   Take over   the user holds the page: clicks, keys, text and the wheel on the picture go to the page, CarlEgid
 *               waits until "Hand back"
 *   Steps       every step with who did it, its time and its picture (a click shows it; "Back to live" returns)
 *   chip        a "Browser" chip in the top bar once loaded (never hidden afterwards); its dot is lit while the
 *               chat's browser is open
 *   phone       under PHONE_WIDTH the pane is a sheet over the lower part of the chat (css/browser_pane.css)
 */

import { getAssistantName, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { showToast } from "./toast.js";
import { emptyView, keyInput, mergeState, notesOf, openable, pointerFraction, stepTime, whoDid } from "./browser_pane_view.js";

export const PANE_ID = "browser-pane";
export const CHIP_ID = "browser-pane-chip";
const STYLE_ID = "browser-pane-style";
export const PHONE_WIDTH = 768;
const TEXT_FLUSH_MS = 350;                 // characters typed on the held page go together
const WHEEL_FLUSH_MS = 150;

/** @type {BrowserPane | null} */
let pane = null;
const dismissed = new Set();               // chats whose pane the user closed: a browser step does not reopen it

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/browser_pane.css", onload: resolve, onerror: resolve }));
  });
}

const isPhone = () => typeof window !== "undefined" && Number(window.innerWidth) > 0 && window.innerWidth < PHONE_WIDTH;
const base = (chat) => `/api/browser-pane/${encodeURIComponent(chat)}`;

/** Reads the pane's stream until it ends or `signal` aborts; onEvent(kind, data) for every event. */
export async function followStream(client, chat, onEvent, signal) {
  const response = await fetch(client.url(`${base(chat)}/stream`), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onEvent(message.event || "message", JSON.parse(message.data));
  });
}

const svg = (paths) => {
  const node = el("span.browser-pane-icon", { "aria-hidden": "true" });
  node.innerHTML = `<svg viewBox="0 0 24 24">${paths}</svg>`;
  return node;
};
const ICONS = {
  globe: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15 15 0 0 1 0 20a15 15 0 0 1 0-20"/>',
  close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  external: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
};

class BrowserPane {
  /** @param {any} client @param {{follow?: typeof followStream}} options */
  constructor(client, { follow = followStream } = {}) {
    this.client = client;
    this.follow = follow;
    this.chat = "";
    this.view = emptyView();
    this.shown = false;
    this.reader = null;                    // the AbortController of the open stream
    this.failure = "";                     // why the stream ended (shown with "Connect again")
    this.picture = "";                     // the newest live picture (data: URL)
    this.viewing = null;                   // {n, url}: a step's picture shown instead of the live one
    this.typed = "";
    this.typedTimer = null;
    this.wheel = 0;
    this.wheelTimer = null;
    this.build();
    document.addEventListener("visibilitychange", () => { if (document.hidden) this.stop(); else if (this.shown) this.connect(); });
    appState.on("currentConversationId", (id) => this.follows(id || ""));
  }

  // ---------------------------------------------------------------- the DOM
  build() {
    const button = (text, onclick, extra = {}) => el("button.button.small.browser-pane-button", { type: "button", text, onclick, ...extra });
    this.address = el("input.browser-pane-address", { type: "url", placeholder: t("Address"), "aria-label": t("Address"),
      spellcheck: false, autocomplete: "off", onkeydown: (event) => { if (event.key === "Enter") this.openAddress(); } });
    this.go = button(t("Go"), () => this.openAddress());
    this.external = el("button.icon-button.browser-pane-external", { type: "button", title: t("Open in your browser"),
      "aria-label": t("Open in your browser"), onclick: () => this.openOutside() }, [svg(ICONS.external)]);
    this.notes = el("div.browser-pane-notes", { role: "status", "aria-live": "polite" });
    this.image = el("img.browser-pane-picture", { alt: t("The page in CarlEgid's browser"), draggable: "false" });
    this.empty = el("p.browser-pane-empty", { text: t("No picture yet") });
    this.banner = el("div.browser-pane-banner", { hidden: true }, [el("span.browser-pane-banner-text"),
      button(t("Back to live"), () => this.backToLive())]);
    this.stage = el("div.browser-pane-stage", { tabindex: "0", "aria-label": t("The page in CarlEgid's browser"),
      onclick: (event) => this.click(event), onwheel: (event) => this.scroll(event), onkeydown: (event) => this.key(event) },
    [this.image, this.empty]);
    this.stopButton = button(t("Stop"), () => this.post("stop", undefined, (view) => showToast(view.stopped
      ? t("CarlEgid stopped") : t("Nothing was running"))), { title: t("Stop the answer in progress") });
    this.holdButton = button(t("Take over"), () => this.post("hold", { on: !this.view.held }),
      { title: t("Hold the page yourself: CarlEgid waits until you hand it back") });
    this.pageButtons = el("div.browser-pane-held-tools", { hidden: true }, [
      button(t("Back"), () => this.input({ kind: "back" })), button(t("Forward"), () => this.input({ kind: "forward" })),
      button(t("Reload"), () => this.input({ kind: "reload" })),
      el("input.browser-pane-type", { type: "text", placeholder: t("Type on the page"), "aria-label": t("Type on the page"),
        onkeydown: (event) => this.typeBox(event) }),
      button(t("Enter"), () => this.input({ kind: "key", key: "Enter" })), button(t("Tab"), () => this.input({ kind: "key", key: "Tab" }))]);
    this.closeBrowser = button(t("Close the browser"), () => this.post("close"));
    this.steps = el("ol.browser-pane-steps", { "aria-label": t("Steps") });
    this.root = el(`aside.browser-pane#${PANE_ID}`, { hidden: true, role: "region", "aria-label": t("Browser"),
      onkeydown: (event) => { if (event.key === "Escape" && !this.view.held) { event.stopPropagation(); this.hide(true); } } }, [
      el("header.browser-pane-header", {}, [svg(ICONS.globe), el("h2.browser-pane-title", { text: t("Browser") }),
        this.live = el("span.browser-pane-live"),
        el("button.icon-button.browser-pane-close", { type: "button", title: t("Close the pane"), "aria-label": t("Close the pane"),
          onclick: () => this.hide(true) }, [svg(ICONS.close)])]),
      el("div.browser-pane-bar", {}, [this.address, this.go, this.external]),
      this.notes,
      el("div.browser-pane-controls", {}, [this.stopButton, this.holdButton, this.closeBrowser]),
      this.pageButtons, this.banner, this.stage,
      el("details.browser-pane-history", { open: !isPhone() }, [el("summary", { text: t("Steps") }), this.steps]),
    ]);
    const host = document.querySelector?.(".app") || document.body;
    host.append(this.root);
    this.chip = el(`button.toggle-chip.browser-pane-chip#${CHIP_ID}`, { type: "button", title: t("Show or hide the browser pane"),
      "aria-controls": PANE_ID, "aria-pressed": "false", onclick: () => (this.shown ? this.hide(true) : this.show()) },
    [el("span.web-activity-led"), t("Browser")]);
    const spacer = document.querySelector?.(".topbar .topbar-spacer");
    if (spacer?.parentNode) spacer.parentNode.insertBefore(this.chip, spacer); else host.append(this.chip);
    this.render();
  }

  // ---------------------------------------------------------------- showing and following a chat
  show(chat = appState.get("currentConversationId") || this.chat) {
    this.shown = true;
    this.root.hidden = false;
    this.chip.setAttribute("aria-pressed", "true");
    document.body.classList.add("browser-pane-open");
    if (chat) dismissed.delete(chat);
    this.follows(chat || "");
  }

  hide(byUser = false) {
    if (this.view.held) this.post("hold", { on: false });   // a page the user held goes back with the pane
    this.shown = false;
    this.root.hidden = true;
    this.chip.setAttribute("aria-pressed", "false");
    document.body.classList.remove("browser-pane-open");
    if (byUser && this.chat) dismissed.add(this.chat);
    this.stop();                                     // nothing runs while the pane is hidden
  }

  follows(chat) {
    if (chat === this.chat && (this.reader || !this.shown)) return;
    if (chat !== this.chat) {
      this.stop();                                   // the other chat's stream ends first
      this.chat = chat;
      this.view = emptyView();
      this.picture = "";
      this.backToLive();
      this.render();
    }
    if (this.shown) this.connect();
  }

  stop() {
    this.reader?.abort();
    this.reader = null;
  }

  connect() {
    if (!this.chat || this.reader || document.hidden || typeof fetch !== "function" && this.follow === followStream) return;
    const controller = new AbortController();
    this.reader = controller;
    this.failure = "";
    const chat = this.chat;
    const ended = (error) => {                       // the engine ended the stream (a restart) or it broke
      if (this.reader === controller) this.reader = null;
      if (controller.signal.aborted || this.chat !== chat) return;
      this.failure = t("The live view stopped: {error}", { error: error?.message || "" });
      this.render();
    };
    this.follow(this.client, chat, (kind, data) => { if (this.chat === chat) this.event(kind, data); }, controller.signal)
      .then(() => ended(null), ended);
  }

  /** @param {string} kind @param {Record<string, any>} data */
  event(kind, data) {
    this.view = mergeState(this.view, kind, data);
    if (kind === "frame" && data.image) this.picture = `data:image/jpeg;base64,${data.image}`;
    if (kind === "closed") { this.picture = ""; this.backToLive(); }
    this.render();
  }

  // ---------------------------------------------------------------- drawing
  render() {
    const view = this.view;
    const notes = notesOf(view).map((note) => el(`p.browser-pane-note${note.tone ? `.${note.tone}` : ""}`, { text: note.text }));
    if (this.failure) notes.push(el("p.browser-pane-note.warn", {}, [this.failure, " ", el("button.button.small",
      { type: "button", text: t("Connect again"), onclick: () => this.connect() })]));
    this.notes.replaceChildren(...notes);
    if (document.activeElement !== this.address) this.address.value = view.url || "";
    this.external.disabled = !openable(view.url);
    this.stopButton.disabled = !this.chat;
    this.holdButton.disabled = !view.open;
    this.holdButton.textContent = view.held ? t("Hand back") : t("Take over");
    this.closeBrowser.disabled = !view.open;
    this.pageButtons.hidden = !view.held;
    this.root.classList[view.held ? "add" : "remove"]("held");
    this.chip.classList[view.open ? "add" : "remove"]("on");
    this.live.textContent = view.held ? t("You hold it") : view.open ? t("Watching live") : "";
    const source = this.viewing?.url || this.picture;
    this.image.hidden = !source;
    if (source && this.image.src !== source) this.image.src = source;
    this.empty.hidden = Boolean(source);
    this.empty.textContent = view.open ? t("No picture yet") : t("No browser is open");
    this.drawSteps();
  }

  drawSteps() {
    const assistant = getAssistantName();
    this.steps.replaceChildren(...[...this.view.steps].reverse().map((step) => el(
      `li.browser-pane-step.by-${step.by}${this.viewing?.n === step.n ? ".viewing" : ""}`, {}, [
      el("span.browser-pane-step-time", { text: stepTime(step.at) }),
      el("span.browser-pane-step-who", { text: whoDid(step, assistant) }),
      el("span.browser-pane-step-text", { text: step.text, title: step.url || null }),
      step.frame ? el("button.button.small.browser-pane-step-picture", { type: "button", text: t("Picture"),
        title: t("Show the picture of this step"), onclick: () => this.showStep(step) }) : null,
    ])));
  }

  async showStep(step) {
    try {
      const response = await fetch(this.client.url(`${base(this.chat)}/frames/${step.frame}`), { headers: this.client.authHeaders(), cache: "no-store" });
      if (!response.ok) throw new Error(t("This picture is no longer kept"));
      const url = URL.createObjectURL(await response.blob());
      this.backToLive();
      this.viewing = { n: step.n, url };
      this.banner.hidden = false;
      this.banner.querySelector(".browser-pane-banner-text").textContent = t("Step {n}: {text}", { n: step.n, text: step.text });
      this.render();
    } catch (error) { showToast(error.message, { error: true }); }
  }

  backToLive() {
    if (this.viewing?.url) URL.revokeObjectURL?.(this.viewing.url);
    this.viewing = null;
    if (this.banner) this.banner.hidden = true;
    if (this.image) this.render();
  }

  // ---------------------------------------------------------------- the user's actions
  async post(action, body, after = null) {
    if (!this.chat) return null;
    try {
      const view = await this.client.request(`${base(this.chat)}/${action}`, { method: "POST", body });
      this.view = mergeState(this.view, "state", view);
      if ((view.blocked || []).length) showToast(t("Blocked: {what}", { what: view.blocked.join("; ") }), { error: true });
      after?.(view);
      this.render();
      return view;
    } catch (error) {
      showToast(error.message, { error: true });
      return null;
    }
  }

  async openAddress() {
    const url = this.address.value.trim();
    if (!url) return;
    if (!this.chat) {
      showToast(t("Open or start a chat first"), { error: true });
      return;
    }
    this.address.blur?.();
    await this.post("open", { url });
  }

  openOutside() {
    if (openable(this.view.url)) window.open(this.view.url, "_blank", "noopener,noreferrer");
  }

  input(values) {
    if (!this.view.held) return Promise.resolve(null);
    return this.post("input", values);
  }

  click(event) {
    if (!this.view.held || this.viewing || !this.image.getBoundingClientRect) return;
    const point = pointerFraction(event.clientX, event.clientY, this.image.getBoundingClientRect());
    if (point) this.input({ kind: "click", ...point });
  }

  scroll(event) {
    if (!this.view.held || this.viewing) return;
    event.preventDefault();
    this.wheel += Number(event.deltaY) || 0;
    if (this.wheelTimer) return;
    this.wheelTimer = setTimeout(() => {
      const dy = Math.round(this.wheel);
      this.wheel = 0;
      this.wheelTimer = null;
      if (dy) this.input({ kind: "scroll", dy });
    }, WHEEL_FLUSH_MS);
  }

  key(event) {
    if (!this.view.held || this.viewing) return;
    const typed = keyInput(event);
    if (!typed) return;
    event.preventDefault();
    event.stopPropagation();                         // the chat's own shortcuts stay out of the held page
    if (typed.kind === "text") {
      this.typed += typed.text;
      clearTimeout(this.typedTimer);
      this.typedTimer = setTimeout(() => this.flushTyped(), TEXT_FLUSH_MS);
      return;
    }
    this.flushTyped().then(() => this.input(typed));
  }

  flushTyped() {
    clearTimeout(this.typedTimer);
    const text = this.typed;
    this.typed = "";
    return text ? this.input({ kind: "text", text }) : Promise.resolve(null);
  }

  typeBox(event) {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const box = event.target;
    const text = String(box.value || "");
    box.value = "";
    if (text) this.input({ kind: "text", text });
  }
}

/**
 * The pane, made on first use (its catalog and stylesheet with it).
 * @param {any} client @param {{follow?: typeof followStream}} [options]
 */
export async function browserPane(client, options = {}) {
  if (!pane) {
    await Promise.all([loadStyle(), loadPageCatalog("browser_pane")]);
    if (!pane) pane = new BrowserPane(client, options);
  }
  return pane;
}

/**
 * "/browser [address]": shows the pane of the current chat, and opens the address in its browser when one is given.
 * @param {any} client @param {{url?: string, follow?: typeof followStream}} [options]
 */
export async function openBrowserPane(client, { url = "", follow } = {}) {
  const shown = await browserPane(client, follow ? { follow } : {});
  shown.show();
  if (url) {
    shown.address.value = url;
    await shown.openAddress();
  }
  return shown;
}

/** The first browser step of a chat (chat_events.js): the pane opens beside the chat, on a phone only its chip lights. */
export async function onBrowserStep(client, options = {}) {
  const shown = await browserPane(client, options);
  const chat = appState.get("currentConversationId") || "";
  if (shown.shown || !chat) return shown;
  if (!isPhone() && !dismissed.has(chat)) shown.show(chat);
  else shown.chip.classList.add("on");
  return shown;
}

/** Tests: forget the pane. */
export function resetBrowserPane() {
  pane?.stop();
  pane?.root.remove();
  pane?.chip.remove();
  pane = null;
  dismissed.clear();
}
