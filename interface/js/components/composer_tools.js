// @ts-check
/**
 * The tools menu of the message box (the sliders button next to "+") and the pills of the row. Every entry drives a
 * setting CarlEgid already has, through the code that owns it (nothing is duplicated, no fake switch):
 *   Web search          the WEB button of the top bar (web_activity.js): off = the Internet blocked for this user
 *   Agents-W               the Agents-W button (web_activity.js): CarlEgid may use MCP servers of the Internet
 *   Think harder        the answer effort (state/effort_levels.js): on = Deep, off = Auto; CarlEgid has no separate
 *                       thinking switch (chat_controller.js sends think: false, the effort decides the reasoning)
 *   Effort, Style, Behaviour, Permissions   the selectors of the Modes menu (toolbar.js, permission_mode.js)
 *   Documents only, Computer                the preferences of the same name
 *   On this computer    the buttons that were chips in the row: the Model pill (model_pill.js) and the remote
 *                       control through Telegram (remote_control.js, its setup with the gear); their buttons keep their logic and are
 *                       clicked from here (they stay in the row, visible with Settings > Interface > Classic controls)
 * A setting away from its usual state is a pill in the row (like the modes chips of the top bar): a click on it puts
 * it back. Permission mode and Documents only / Computer already have their chips (composer and top bar).
 */

import { t } from "../i18n/index.js";
import { DEFAULT_PREFERENCES, appState } from "../state/app_state.js";
import { EFFORT_LEVELS } from "../state/effort_levels.js";
import { featureOn } from "../state/features.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { isOwner, modeSelect } from "./permission_mode.js";
import { artifactKindPill } from "./composer_artifact_kind.js";

const WAIT_MS = 4000;
const DEEP_EFFORTS = ["deep", "heavy"];

/** The buttons the tools menu clicks (looked up when needed: they are built by other components). */
export const targets = {
  web: () => document.getElementById("web-activity"),
  mcp: () => document.getElementById("mcp-web"),
  model: () => /** @type {HTMLElement|null} */ (document.querySelector(".composer .model-pill")),
  remote: () => /** @type {HTMLElement|null} */ (document.querySelector(".composer .remote-switch")),
  modes: () => /** @type {HTMLElement|null} */ (document.querySelector(".modes-button")),
};

const shown = (node) => Boolean(node && !node.hidden);
const lit = (node) => Boolean(node && node.classList.contains("on") && !node.classList.contains("busy"));

/** The state of the settings the menu and the pills show. */
export function toolState() {
  const preferences = appState.get("preferences");
  const web = targets.web(), mcp = targets.mcp(), model = targets.model(), remote = targets.remote();
  return {
    effort: preferences.effort || "auto",
    style: preferences.outputStyle || "default",
    webShown: shown(web), webOn: shown(web) && !web.classList.contains("blocked"),
    mcpShown: shown(mcp), mcpOn: Boolean(mcp?.classList.contains("enabled")),
    modelShown: shown(model), modelOn: lit(model), modelBusy: Boolean(model?.classList.contains("busy")),
    remoteShown: shown(remote), remoteOn: Boolean(remote?.classList.contains("on") || remote?.classList.contains("error")),
    remoteError: Boolean(remote?.classList.contains("error")),
  };
}

/** Clicks a button of another component and waits until `read()` changes (or WAIT_MS): its new value. */
export function clickAndWait(node, read) {
  const before = read();
  node?.click();
  return new Promise((resolve) => {
    const started = Date.now();
    const tick = () => {
      const now = read();
      if (now !== before || Date.now() - started > WAIT_MS) resolve(now);
      else setTimeout(tick, 100);
    };
    setTimeout(tick, 100);
  });
}

function selectOf(options, current, title, onChange) {
  const select = el("select.profile-select", { title }, options.map((option) => el("option", {
    value: option.value, text: option.text, title: option.title || null, selected: option.value === current })));
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

/** A gear next to a switch: the right-click of its button (its panel or its setup). */
function settingsGear(node, title, eventName = "contextmenu") {
  return el("button.icon-button.composer-menu-gear", { type: "button", title, "aria-label": title, onclick: (event) => {
    event.stopPropagation();
    node?.dispatchEvent(new MouseEvent(eventName, { bubbles: true, cancelable: true }));
  } }, [icon(LUCIDE.settings)]);
}

/** The sections of the tools menu. */
export function toolSections() {
  const state = toolState();
  const preferences = appState.get("preferences");
  const config = appState.get("config") || {};
  const owner = isOwner();
  const setEffort = (value) => appState.setPreference("effort", value);
  const styles = appState.get("outputStyles") || [];
  const profiles = appState.get("profiles") || [];
  return [
    { items: [
      { label: t("Web search"), svg: LUCIDE.globe, checked: state.webOn, hidden: !state.webShown,
        hint: t("Off: {assistant} does not go online for your chats and tools"),
        toggle: () => clickAndWait(targets.web(), () => toolState().webOn) },
      { label: t("Internet MCP servers (Agents-W)"), svg: LUCIDE.cable, checked: state.mcpOn, hidden: !state.mcpShown,
        toggle: () => clickAndWait(targets.mcp(), () => toolState().mcpOn) },
      { label: t("Think harder"), svg: LUCIDE.brain, checked: DEEP_EFFORTS.includes(state.effort),
        hint: t("On: the Deep effort (strongest model, reasoning, verification); off: Auto"),
        toggle: (on) => { setEffort(on ? "deep" : "auto"); return on; } },
      { label: t("Effort"), control: selectOf(EFFORT_LEVELS.map((level) => ({ value: level.value, text: t(level.label),
        title: t(level.title) })), state.effort, t("How much effort to put into the answer"), setEffort) },
      { label: t("Style"), hidden: !styles.length, control: selectOf(styles.map((s) => ({ value: s.id,
        text: s.builtin ? t(s.label) : s.label })), state.style, t("Output style of the answers"),
        (value) => appState.setPreference("outputStyle", value)) },
      { label: t("Behaviour"), hidden: !profiles.length, control: selectOf(profiles.map((p) => ({ value: p.id,
        text: p.builtin ? t(p.label) : p.label })), preferences.profile, t("Behaviour profile of the chat"),
        (value) => appState.setPreference("profile", value)) },
      { label: t("Permissions"), control: modeSelect(owner) },
      { label: t("Documents only"), svg: LUCIDE.fileSearch, checked: Boolean(preferences.documentsOnly),
        hidden: !featureOn(config, "knowledge"), toggle: (on) => { appState.setPreference("documentsOnly", on); return on; } },
      { label: t("Computer"), svg: LUCIDE.monitor, checked: Boolean(preferences.computerAccess), hidden: !owner,
        hint: t("Allows code, shell, desktop and email (always with permission)"),
        toggle: (on) => { appState.setPreference("computerAccess", on); return on; } },
    ] },
    { title: t("On this computer"), items: [
      { label: t("Local model (Ollama)"), svg: LUCIDE.power, checked: state.modelOn, hidden: !state.modelShown,
        hint: targets.model()?.title, toggle: () => clickAndWait(targets.model(), () => toolState().modelOn) },
      { label: t("Remote control (Telegram)"), svg: LUCIDE.send, checked: state.remoteOn, hidden: !state.remoteShown,
        hint: targets.remote()?.title, danger: state.remoteError,
        toggle: () => clickAndWait(targets.remote(), () => toolState().remoteOn),
        extra: settingsGear(targets.remote(), t("Remote control settings")) },
    ] },
    { items: [{ label: t("All modes..."), svg: LUCIDE.slidersHorizontal, hidden: !targets.modes(),
      run: () => setTimeout(() => targets.modes()?.click()) }] },
  ];
}

/**
 * The settings away from their usual state: [{key, label, svg, title, danger, off, turnsOn}] (off() puts one back;
 * turnsOn: putting it back switches something on, e.g. loads the model, so the pill has no "×").
 */
export function toolPills(state = toolState()) {
  const pills = [];
  const artifact = artifactKindPill();                           // the kind the next message makes (one message)
  if (artifact) pills.push(artifact);
  const level = EFFORT_LEVELS.find((item) => item.value === state.effort);
  if (state.effort !== DEFAULT_PREFERENCES.effort && level) {
    pills.push({ key: `effort:${state.effort}`, label: t("Effort: {level}", { level: t(level.label) }), svg: LUCIDE.brain,
      title: t(level.title), off: () => appState.setPreference("effort", DEFAULT_PREFERENCES.effort) });
  }
  const style = (appState.get("outputStyles") || []).find((item) => item.id === state.style);
  if (state.style !== "default" && style) {
    pills.push({ key: `style:${state.style}`, label: style.builtin ? t(style.label) : style.label, svg: LUCIDE.penLine,
      title: t("Output style of the answers"), off: () => appState.setPreference("outputStyle", "default") });
  }
  if (state.webShown && !state.webOn) {
    pills.push({ key: "web", label: t("Internet blocked"), svg: LUCIDE.globe, danger: true, title: targets.web()?.title,
      off: () => targets.web()?.click() });
  }
  // No "Model off" pill here: the Model button itself reads "Model off", grey (the owner, 2026-11-16)
  if (state.remoteShown && state.remoteOn) {
    pills.push({ key: `remote:${state.remoteError}`, label: t("Remote control"), svg: LUCIDE.send, danger: state.remoteError,
      title: targets.remote()?.title, off: () => targets.remote()?.click() });
  }
  return pills;
}

/** Draws the pills into `holder` when they changed (the key list): no needless DOM writes on every poll. */
export function renderPills(holder) {
  const pills = toolPills();
  const key = pills.map((pill) => pill.key).join("|");
  if (holder.dataset.key === key) return;
  holder.dataset.key = key;
  holder.replaceChildren(...pills.map((pill) => el(`button.composer-pill${pill.danger ? ".danger" : ""}`, {
    type: "button", title: pill.title || pill.label, "aria-label": t("{mode}: click to put it back as usual", { mode: pill.label }),
    onclick: pill.off,
  }, [icon(pill.svg), el("span.composer-pill-label", { text: pill.label }), pill.turnsOn ? null : icon(LUCIDE.x)])));
}
