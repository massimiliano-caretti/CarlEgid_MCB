// @ts-check
/**
 * "Talk with" in the chat header: the front piece of an optional local add-on (protocol 1, the owner only).
 * app_shell.js imports this module only when GET /api/config says `container: true` (the owner, with
 * extensions.container.url set): with nothing configured it is never fetched and nothing here runs.
 *
 *   handshake   GET <engine>/api/ext/container/api/host_kit/hello?protocol=1 through CarlEgid's own connector
 *               (engine/api/routes/integrations/container_ext.py), with CarlEgid's own headers
 *   compatible  the kit is imported from this page's own origin (/api/ext/container/<kit>: script-src 'self' holds;
 *               the interface server forwards the kit's static files) and mounted in the two empty slots of
 *               index.html: #talk-with (in header.topbar) and #ext-chat (beside #chat-scroll). SYSTEM is CarlEgid,
 *               first and chosen; the kit hides CarlEgid's chat area and its chat bar AS A WHOLE (hostChat) while
 *               another entry is chosen and shows them again for SYSTEM; nothing of CarlEgid's chat is changed
 *   otherwise   SYSTEM alone (CarlEgid's icon and a one-entry disabled list), the reason in the console, and the
 *               handshake again every 60 s while the page is visible: the kit mounts as soon as it answers
 *
 * The kit owns everything inside the slots: the add-on's entries of its list (its last one opens the add-on's own
 * window in #ext-chat), the pictures, its own chat view. CarlEgid adds, removes or filters none.
 *
 * The kit draws inside shadow roots of the slots; its look follows CarlEgid's theme through the --hk-* custom
 * properties of css/talk_with.css. A configuration without `container: true` (signed out, another account, switched
 * off) removes everything this module drew and gives CarlEgid's chat back.
 *
 * Temporary mode: the kit reads `temporary` at each new chat (CarlEgid's temporary mode on, or a temporary chat open);
 * when CarlEgid's temporary chat ends (CANC, or the mode switched off: the TEMPORARY_ENDED window event) the kit's
 * endTemporary() ends the add-on's temporary chats at once; the ones it could not end stay to the add-on's own sweep.
 */

import { currentLanguage, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { TEMPORARY_ENDED } from "./temporary_delete.js";
import { el } from "../utils/dom.js";

export const PROTOCOL = 1;
const CONNECTOR = "/api/ext/container/";                 // the connector's prefix (a route of CarlEgid's engine)
const RETRY_MS = 60_000;
const STYLE_ID = "talk-with-style";
const SYSTEM_LABEL = "CarlEgid";                         // SYSTEM is CarlEgid itself: its own name, logo and initials
const SYSTEM_INITIALS = "CE";                            // the kit's shield when the logo is missing or does not load
const KIT_PATH = /^js\/[A-Za-z0-9_\-/]+\.js$/;           // a module of the kit, relative to the connector

/** @type {null | {client: any, importKit: (url: string) => Promise<any>, retryMs: number, mounted: any,
 *   trying: boolean, timer: any, on: boolean}} */
let state = null;

const slot = (/** @type {string} */ id) => document.getElementById(id);
/** @returns {HTMLElement[]} */
const hostChat = () => /** @type {HTMLElement[]} */ (
  [slot("chat-scroll"), document.querySelector("footer.composer-area")].filter(Boolean));

/** The stylesheet, once (the --hk-* theme mapping and the two slots' layout). */
function loadStyle() {
  if (!document.head || document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/talk_with.css" }));
}

/** CarlEgid's icon as an absolute address (the kit draws it inside its shadow root). */
function systemIcon() {
  try { return new URL("assets/carlegid.svg", document.baseURI || location.href).href; } catch (_) { return "assets/carlegid.svg"; }
}

/** SYSTEM alone: CarlEgid's icon and a list with its one entry, disabled (the container is down, off or older). */
function drawSystemAlone() {
  const header = slot("talk-with");
  if (!header) return;
  const select = /** @type {HTMLSelectElement} */ (el("select.talk-with-select", { disabled: true, "aria-label": t("Talk with") },
    [el("option", { value: "system", selected: true }, [SYSTEM_LABEL])]));
  header.replaceChildren(el("img.talk-with-icon", { src: systemIcon(), alt: "", width: 20, height: 20 }), select);
  header.title = t("Talk with");
}

/** The handshake: the answer when the kit may be mounted, else null (the reason said in the console). */
async function handshake(client) {
  let hello = null;
  try {
    const response = await fetch(`${client.baseUrl}${CONNECTOR}api/host_kit/hello?protocol=${PROTOCOL}`,
      { headers: client.authHeaders(), cache: "no-store" });
    if (!response.ok) { console.info(`Talk with: the container answered ${response.status}, CarlEgid alone`); return null; }
    hello = await response.json();
  } catch (error) {
    console.info("Talk with: the container is not reachable, CarlEgid alone", error);
    return null;
  }
  const accepts = Array.isArray(hello?.accepts) ? hello.accepts : [hello?.protocol];
  if (hello?.compatible !== true || !accepts.includes(PROTOCOL)) {
    console.warn(`Talk with: the container speaks protocol ${hello?.protocol} (accepts ${accepts}), CarlEgid speaks ${PROTOCOL}: CarlEgid alone`);
    return null;
  }
  if (typeof hello.kit !== "string" || !KIT_PATH.test(hello.kit) || hello.kit.split("/").includes("..")) {
    console.warn("Talk with: the container named no valid kit module, CarlEgid alone");
    return null;
  }
  return hello;
}

/** The kit's mount options: the two slots, CarlEgid's chat as hostChat, the connector, CarlEgid as SYSTEM. */
function mountOptions(client) {
  return {
    header: slot("talk-with"),
    chat: slot("ext-chat"),
    hostChat: hostChat(),
    base: `${client.baseUrl}${CONNECTOR.slice(0, -1)}`,
    headers: () => client.authHeaders(),
    system: { label: SYSTEM_LABEL, icon: systemIcon(), initials: SYSTEM_INITIALS },
    lang: currentLanguage(),
    temporary: () => Boolean(appState.get("temporaryChat") || appState.get("currentConversation")?.temporary),
    onChange: (/** @type {any} */ entry) => document.body.classList.toggle("talk-with-entry", Boolean(entry) && entry.kind !== "system"),
  };
}

/** CarlEgid's temporary chat ended: the kit ends its own temporary chats (the ids it could not end, in the console). */
async function endTemporary() {
  try {
    const left = await state?.mounted?.endTemporary?.();
    if (Array.isArray(left) && left.length) console.warn("Talk with: temporary chats left to the add-on's sweep", left);
  } catch (error) {
    console.warn("Talk with: the kit could not end its temporary chats", error);
  }
}

/** One attempt: handshake, import, mount; SYSTEM alone when any step fails. */
async function attempt() {
  if (!state || state.trying || state.mounted || !state.on) return;
  state.trying = true;
  try {
    const hello = await handshake(state.client);
    if (!hello || !state.on) return;
    const kit = await state.importKit(new URL(`${CONNECTOR}${hello.kit}`, location.origin).href);
    if (!state.on || typeof kit?.mount !== "function") return;
    slot("talk-with")?.replaceChildren();
    state.mounted = kit.mount(mountOptions(state.client)) || { refresh() {}, destroy() {} };
  } catch (error) {
    console.warn("Talk with: the container's kit did not start, CarlEgid alone", error);
    state.mounted = null;
    drawSystemAlone();
  } finally {
    if (state) state.trying = false;
  }
}

/** Every RETRY_MS while the page is visible and the kit is not mounted. */
function startRetry() {
  if (!state || state.timer) return;
  state.timer = setInterval(() => {
    if (document.visibilityState !== "hidden") attempt();
  }, state.retryMs);
}

/** Shown: SYSTEM at once, then the kit when the container answers. Hidden: everything removed, CarlEgid's chat back. */
function follow(config) {
  if (!state) return;
  const on = config?.container === true;
  const header = slot("talk-with");
  const chat = slot("ext-chat");
  if (on && state.on) { state.mounted?.refresh?.(); return; }       // signed in again: the kit asks again
  state.on = on;
  if (on) {
    if (header) header.hidden = false;
    drawSystemAlone();
    startRetry();
    attempt();
    return;
  }
  clearInterval(state.timer);
  state.timer = null;
  try { state.mounted?.destroy?.(); } catch (_) { /* the kit's own problem: CarlEgid's chat comes back anyway */ }
  state.mounted = null;
  for (const node of hostChat()) node.hidden = false;
  document.body.classList.remove("talk-with-entry");
  if (header) { header.replaceChildren(); header.hidden = true; }
  if (chat) { chat.replaceChildren(); chat.hidden = true; }
}

/**
 * Starts "Talk with" once (app_shell.js, on the first configuration with `container: true`).
 * @param {any} client  CarlEgid's EngineClient (its address and its own headers)
 * @param {{importKit?: (url: string) => Promise<any>, retryMs?: number}} [options]  tests: a fake import, a short retry
 */
export function startTalkWith(client, { importKit = (url) => import(url), retryMs = RETRY_MS } = {}) {
  if (state) return;
  state = { client, importKit, retryMs, mounted: null, trying: false, timer: null, on: false };
  loadStyle();
  window.addEventListener(TEMPORARY_ENDED, endTemporary);
  loadPageCatalog("talk_with").finally(() => {           // its few words: interface/i18n/pages/talk_with/
    appState.on("config", follow);
    follow(appState.get("config"));
  });
}
