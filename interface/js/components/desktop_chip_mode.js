// @ts-check
/**
 * The mode picker next to the chat's Desktop chip in the top bar (#desktop-mode; never the composer). Shown while the
 * chat's chip is on, so the mode is always in view while CarlEgid may use the desktop:
 *   Guida          CarlEgid shows where to click and what to type; it sends nothing
 *   Simulazione    CarlEgid plans every step and shows it with its safety verdict; it sends nothing
 *   In background  only through the app's accessibility: the owner's mouse, keyboard and focus are left alone
 *   Diretta        the real mouse and keyboard; greyed out, with the reason, where the engine does not offer it
 * In background and Diretta are greyed out where this desktop's capability matrix does not confirm what they need
 * (DESK-15); the matrix itself is in the picker's tooltip, in plain words (platformText).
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
  platform: mark("Direct needs a keyboard and a mouse this desktop has confirmed; here they are not verified."),
};
const BACKGROUND_WHY = mark("In background needs this desktop to confirm the app's accessibility; here it is not confirmed.");
// This desktop's capability matrix (DESK-15: engine/tools/desktop/platforms/), in plain words
export const CAPABILITIES = {
  "capture.screen": mark("See the whole screen"),
  "capture.window": mark("See one chosen window"),
  "input.keyboard": mark("Type with the keyboard"),
  "input.pointer": mark("Move and click the mouse"),
  "input.accessible": mark("Act through the app's accessibility"),
  "a11y.tree": mark("Read the apps' accessibility tree"),
  "windows.list": mark("List the open windows"),
  "windows.focus": mark("Know the focused window"),
  overlay: mark("Ink over the apps, clicks passing through"),
};
const STATES = { real: mark("works here"), simulated: mark("simulated"), absent: mark("not here"),
  not_verified: mark("not verified") };
const STATE_MARKS = { real: "✔", simulated: "≈", absent: "✖", not_verified: "?" };
const PLATFORMS = { "linux-x11": "Linux X11", "gnome-wayland": mark("GNOME on Wayland"),
  "kde-wayland": mark("KDE Plasma on Wayland"), "wlroots-wayland": mark("wlroots on Wayland"),
  "other-wayland": mark("another Wayland desktop"), "linux-none": mark("no graphical session"),
  windows: "Windows", macos: "macOS" };

/**
 * The matrix as lines of plain words: "This desktop: GNOME on Wayland", then "✔ Read the apps' accessibility tree:
 * works here" per capability ("" without a matrix).
 * @param {any} platform the engine's chat state's "platform"
 */
export function platformText(platform) {
  if (!platform || !Array.isArray(platform.capabilities)) return "";
  const name = PLATFORMS[platform.id] ? t(PLATFORMS[platform.id]) : String(platform.label || platform.id || "");
  const lines = platform.capabilities.map((/** @type {any} */ item) => {
    const title = CAPABILITIES[item.id] ? t(CAPABILITIES[item.id]) : String(item.id);
    return `${STATE_MARKS[item.state] || "?"} ${title}: ${t(STATES[item.state] || STATES.not_verified)}`;
  });
  return [t("This desktop: {platform}", { platform: name }), ...lines].join("\n");
}

/**
 * @param {any} select the #desktop-mode element
 * @param {any} client the EngineClient
 * @param {() => Promise<string>} chatId the current chat (created when it does not exist yet)
 */
export function createModePicker(select, client, chatId) {
  /** @type {{mode: string, direct: string, background: string, platform: any, on: boolean}} */
  let state = { mode: "guide", direct: "", background: "", platform: null, on: false };
  let busy = false;

  const render = () => {
    select.hidden = !state.on;
    select.disabled = busy;
    select.setAttribute("aria-label", t("Desktop mode"));
    select.setAttribute("aria-busy", String(busy));
    select.dataset.mode = state.mode;
    const options = MODES.map((mode) => {
      const direct = mode.id === "direct" && Boolean(state.direct);
      const background = mode.id === "background" && Boolean(state.background);
      const text = direct ? t("Direct (not available)") : background ? t("In background (not available)") : t(mode.label);
      return el("option", { value: mode.id, disabled: direct || background, text });
    });
    select.replaceChildren(...options);
    select.value = state.mode;
    const current = MODES.find((mode) => mode.id === state.mode) || MODES[0];
    const why = [state.background ? t(BACKGROUND_WHY) : "",
      state.direct ? t(DIRECT_WHY[state.direct] || DIRECT_WHY.takeover) : ""].filter(Boolean);
    const matrix = platformText(state.platform);
    select.title = [t(current.hint), ...why, ...(matrix ? ["", matrix] : [])].join("\n");
    if (matrix) select.setAttribute("aria-description", matrix);
    else select.removeAttribute("aria-description");
  };
  /** @param {any} answer */
  const read = (answer) => ({ mode: String(answer?.mode || "guide"), direct: String(answer?.direct || ""),
    background: String(answer?.background || ""), platform: answer?.platform || null, on: Boolean(answer?.on) });

  select.addEventListener("change", async () => {
    const wanted = select.value;
    if (busy || wanted === state.mode) return;
    busy = true;
    render();
    try {
      const chat = await chatId();
      const answer = await client.request(PATH, { method: "PUT", body: { conversation_id: chat, mode: wanted } });
      state = { ...read(answer), mode: String(answer?.mode || state.mode), on: Boolean(answer?.on ?? state.on) };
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
      state = read(answer);
      render();
    },
    render,
  };
}
