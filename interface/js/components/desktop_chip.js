// @ts-check
/**
 * The chat's Desktop chip in the top bar (#desktop-agent; desktop_agent.enabled, DESK-02). main.js imports this module
 * only when the engine's config says the switch is on for the local owner: off, nothing of it loads.
 *   on   this chat may open a desktop session (every action still passes the permission gate)
 *   off  its running session stops at once (inputs released) and no new one starts
 * The state lives in the engine (GET / PUT /api/system/desktop-agent/chat), read again when the chat changes. Next to
 * it, while it is on, the mode picker (#desktop-mode, desktop_chip_mode.js): Guida / Simulazione / In background /
 * Diretta, the owner's choice only. Next to them, with desktop_voice in the config (desktop_agent.voice, DESK-10), the
 * Desktop voice (#desktop-voice, desktop_voice.js, imported only then); after it the Notes button (#desktop-notes,
 * desktop_chip_notes.js, DESK-13): the owner's desktop instructions and notes per program. With the overlay on
 * (desktop_overlay in the config: desktop_agent.overlay), its floating bar and ink (desktop_overlay.js,
 * DESK-05, imported only then) while the chat's chip is on.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { createModePicker } from "./desktop_chip_mode.js";
import { createNotesButton } from "./desktop_chip_notes.js";
import { showToast } from "./toast.js";

const PATH = "/api/system/desktop-agent/chat";

/** @type {{refresh: () => Promise<void>} | null} */
let started = null;

/**
 * @param {any} client the EngineClient
 * @param {() => Promise<string>} ensureConversation creates the chat if it does not exist yet (returns the id)
 * @param {any} [controller] the ChatController (the Desktop voice sends the owner's spoken requests through it)
 */
export function startDesktopChip(client, ensureConversation, controller = null) {
  if (started) return started;
  const button = document.getElementById("desktop-agent");
  if (!button) return null;
  let on = false;
  let busy = false;
  let seq = 0;
  const enabled = () => Boolean(appState.get("config")?.desktop_agent);
  const select = document.getElementById("desktop-mode");
  const picker = select ? createModePicker(select, client, ensureConversation) : null;
  /** @type {any} */
  let voice = null;
  let voiceLoading = false;
  /** @type {any} */
  let overlay = null;
  /** @type {Promise<any> | null} */
  let overlayProbe = null;
  const followOverlay = () => {                                  // DESK-05: asked once (404 = off), loaded only then
    if (overlay) { overlay.update({ on: on && enabled() }); return; }
    if (!on || !enabled() || !appState.get("config")?.desktop_overlay) return;
    overlayProbe ||= client.request("/api/system/desktop-agent/overlay").catch(() => null);
    overlayProbe.then(async (first) => {
      if (typeof first?.version !== "number" || !Array.isArray(first?.items)) return;   // not the overlay's answer
      const module = await import("./desktop_overlay.js");
      overlay ||= module.startDesktopOverlay(client, first);
      overlay.update({ on: on && enabled() });
    }).catch(() => {});
  };
  const followVoice = () => {
    followOverlay();
    const chat = appState.get("currentConversationId") || "";
    if (voice) voice.update({ on: on && enabled(), chat });
    else if (on && controller && appState.get("config")?.desktop_voice && !voiceLoading) {
      voiceLoading = true;                                       // DESK-10: the module only with desktop_voice on
      import("./desktop_voice.js").then((module) => { voice = module.startDesktopVoice(client, controller); followVoice(); })
        .catch(() => {}).finally(() => { voiceLoading = false; });
    }
  };
  const notesButton = document.getElementById("desktop-notes");
  const notes = notesButton ? createNotesButton(notesButton, client, () => appState.get("currentConversationId") || "") : null;

  const render = () => {
    button.hidden = !enabled();
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", String(on));
    button.setAttribute("aria-busy", String(busy));
    button.replaceChildren(icon(ICONS.computer), el("span.chip-label", { text: t("Desktop") }));
    button.title = t("Desktop mode: CarlEgid can work on your PC in this chat. Click to turn it on or off.");
    button.setAttribute("aria-label", on ? t("Desktop mode on") : t("Desktop mode off"));
  };

  const refresh = async () => {
    const mine = seq += 1;
    const chat = appState.get("currentConversationId");
    let state = null;
    if (chat && enabled()) {
      try { state = await client.request(`${PATH}?conversation_id=${encodeURIComponent(chat)}`); } catch (_) { state = null; }
    }
    if (mine !== seq) return;
    on = Boolean(state?.on);
    picker?.update(enabled() ? state : null);
    notes?.update(enabled() ? state : null);
    render();
    followVoice();
  };

  const toggle = async () => {
    if (busy) return;
    busy = true;
    render();
    const wanted = !on;
    try {
      const chat = await ensureConversation();
      const state = await client.request(PATH, { method: "PUT", body: { conversation_id: chat, on: wanted } });
      on = Boolean(state?.on);
      picker?.update(state);
      followVoice();
      notes?.update(state);
      showToast(on ? t("Desktop mode on for this chat") : t("Desktop mode off: CarlEgid stopped acting on your PC"));
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
    } finally {
      busy = false;
      render();
    }
  };

  button.addEventListener("click", toggle);
  appState.on("currentConversationId", refresh);
  appState.on("config", refresh);
  const rerender = () => { render(); picker?.render(); voice?.render(); notes?.render(); overlay?.render(); };
  loadPageCatalog("desktop_agent").then(rerender, rerender);   // its few strings: never in the start-up catalog
  render();
  refresh();
  started = { refresh };
  return started;
}
