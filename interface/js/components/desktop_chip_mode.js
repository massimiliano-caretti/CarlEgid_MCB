// @ts-check
/**
 * The mode picker next to the chat's Desktop chip in the top bar (#desktop-mode; never the composer). Shown while the
 * chat's chip is on, so the mode is always in view while CarlEgid may use the desktop:
 *   Guida          CarlEgid shows where to click and what to type; it sends nothing
 *   Simulazione    CarlEgid plans every step and shows it with its safety verdict; it sends nothing
 *   In background  only through the app's accessibility: the owner's mouse, keyboard and focus are left alone
 *   Diretta        the real mouse and keyboard; greyed out, with the reason, where the engine does not offer it
 * The mode belongs to the chat's desktop session and only the local owner changes it here (PUT
 * /api/system/desktop-agent/mode): the model never does. Imported by desktop_chip.js only (desktop_agent on).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const PATH = "/api/system/desktop-agent/mode";
export const MODES = [
  { id: "guide", label: mark("Guide"),
    hint: mark("Guide: CarlEgid shows you where to click and what to type, and sends nothing.") },
  { id: "simulation", label: mark("Simulation"),
    hint: mark("Simulation: CarlEgid plans every step and shows it with its safety check, and sends nothing.") },
  { id: "background", label: mark("In background"),
    hint: mark("In background: CarlEgid acts only through the app's accessibility; your mouse, keyboard and focus stay yours.") },
  { id: "direct", label: mark("Direct"),
    hint: mark("Direct: CarlEgid moves the real mouse and keyboard; risky steps wait for your confirmation.") },
];
const DIRECT_WHY = {
  off: mark("Direct is off: turn on desktop_agent.direct_control in the settings."),
  takeover: mark("Direct needs a desktop that can tell your mouse from CarlEgid's (X11; not a Wayland desktop)."),
};

/**
 * @param {any} select the #desktop-mode element
 * @param {any} client the EngineClient
 * @param {() => Promise<string>} chatId the current chat (created when it does not exist yet)
 */
export function createModePicker(select, client, chatId) {
  /** @type {{mode: string, direct: string, on: boolean}} */
  let state = { mode: "guide", direct: "", on: false };
  let busy = false;

  const render = () => {
    select.hidden = !state.on;
    select.disabled = busy;
    select.setAttribute("aria-label", t("Desktop mode"));
    select.setAttribute("aria-busy", String(busy));
    select.dataset.mode = state.mode;
    const options = MODES.map((mode) => {
      const blocked = mode.id === "direct" && Boolean(state.direct);
      return el("option", { value: mode.id, disabled: blocked,
        text: blocked ? t("Direct (not available)") : t(mode.label) });
    });
    select.replaceChildren(...options);
    select.value = state.mode;
    const current = MODES.find((mode) => mode.id === state.mode) || MODES[0];
    const why = state.direct ? `\n${t(DIRECT_WHY[state.direct] || DIRECT_WHY.takeover)}` : "";
    select.title = `${t(current.hint)}${why}`;
  };

  select.addEventListener("change", async () => {
    const wanted = select.value;
    if (busy || wanted === state.mode) return;
    busy = true;
    render();
    try {
      const chat = await chatId();
      const answer = await client.request(PATH, { method: "PUT", body: { conversation_id: chat, mode: wanted } });
      state = { mode: String(answer?.mode || state.mode), direct: String(answer?.direct || ""), on: Boolean(answer?.on ?? state.on) };
      const picked = MODES.find((mode) => mode.id === state.mode) || MODES[0];
      showToast(t("Desktop mode: {mode}", { mode: t(picked.label) }));
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
    } finally {
      busy = false;
      render();
    }
  });

  return {
    /** @param {any} answer the engine's state of the chat (GET / PUT /api/system/desktop-agent/chat) */
    update(answer) {
      state = { mode: String(answer?.mode || "guide"), direct: String(answer?.direct || ""), on: Boolean(answer?.on) };
      render();
    },
    render,
  };
}
