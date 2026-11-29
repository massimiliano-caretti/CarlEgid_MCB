/**
 * The chat's permission mode (engine/security/permissions/permission_modes.py): one selector in place of the
 * "Plan first" and "Approve everything" switches, and Shift+Tab in the message box cycles it (as Claude Code does).
 *   ask           every action that needs a permission asks, as always (the default)
 *   accept_edits  file edits and new files inside the project run without asking; deletes and the rest still ask
 *   plan          "Plan first": read-only exploration, the answer is a plan to approve
 *   full          "Approve everything" (owner only, never remembered): outward actions, installs, deletes still ask
 *   auto          Claude Code's Auto (owner only, only with agent.auto_mode on: config.auto_mode): the permission
 *                 guardian approves the low-risk, reversible, in-project actions; everything else asks as in ask
 * The mode lives in four preferences the rest of the interface already reads (planMode, fullAccess, acceptEdits, autoMode);
 * the turn sends it as permission_mode. A network user only has ask and plan.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export const PERMISSION_MODES = [
  { value: "ask", label: mark("Ask"), title: mark("Ask: every action that needs a permission asks you first") },
  { value: "accept_edits", label: mark("Accept edits"), ownerOnly: true,
    title: mark("Accept edits: file edits and new files inside the project run without asking; deletes, commands and everything else still ask") },
  { value: "plan", label: mark("Plan first"),
    title: mark("Plan first: CarlEgid only explores (read-only tools) and proposes a plan; nothing changes until you approve it") },
  { value: "full", label: mark("Approve everything"), ownerOnly: true, danger: true,
    title: mark("Runs the actions without asking for permission in this chat") },
  { value: "auto", label: mark("Auto"), ownerOnly: true, needsAutoMode: true,
    title: mark("Auto: the permission guardian approves by itself only the low-risk, reversible actions inside the project; everything else asks as in Ask") },
];

// --------------------------------------------------------------------------- //
// The mode in the preferences
// --------------------------------------------------------------------------- //

/** The mode the preferences say (plan first, then approve everything, then accept edits). */
export function modeOf(preferences = appState.get("preferences")) {
  if (preferences.planMode) return "plan";
  if (preferences.fullAccess) return "full";
  if (preferences.autoMode && autoModeOffered()) return "auto";
  return preferences.acceptEdits ? "accept_edits" : "ask";
}

export function setMode(mode) {
  appState.setPreference("planMode", mode === "plan");
  appState.setPreference("fullAccess", mode === "full");
  appState.setPreference("acceptEdits", mode === "accept_edits");
  appState.setPreference("autoMode", mode === "auto");
}

/** agent.auto_mode on (GET /api/config auto_mode): the mode auto is offered. */
export function autoModeOffered() {
  return appState.get("config")?.auto_mode === true;
}

export function isOwner() {
  return appState.get("config")?.access?.owner !== false;
}

export function availableModes(owner = isOwner()) {
  return PERMISSION_MODES.filter((mode) => (owner || !mode.ownerOnly) && (!mode.needsAutoMode || autoModeOffered()));
}

export function nextMode(current, owner = isOwner()) {
  const values = availableModes(owner).map((mode) => mode.value);
  return values[(values.indexOf(current) + 1) % values.length];
}

/** The mode a chat was left in (conversation.permission_mode / plan_mode); approve everything is never remembered. */
export function conversationMode(conversation) {
  if (conversation?.plan_mode) return "plan";
  if (conversation?.permission_mode === "auto" && autoModeOffered()) return "auto";
  return conversation?.permission_mode === "accept_edits" ? "accept_edits" : "ask";
}

/** A chat just created by the engine: the mode its profile starts it in, when the user chose nothing else. */
export function adoptStartingMode(conversation) {
  const mode = conversationMode(conversation);
  if (mode !== "ask" && modeOf() === "ask") setMode(mode);
}

// --------------------------------------------------------------------------- //
// The controls
// --------------------------------------------------------------------------- //

/** Shift+Tab in the message box: the next mode, said in a toast. True when it handled the key. */
export function handleModeShortcut(event) {
  if (event.key !== "Tab" || !event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return false;
  event.preventDefault();
  const mode = nextMode(modeOf());
  setMode(mode);
  const spec = PERMISSION_MODES.find((item) => item.value === mode);
  showToast(t("Permission mode: {mode}", { mode: t(spec.label) }));
  return true;
}

/** The selector of the Modes menu / the classic bar. */
export function modeSelect(owner = isOwner()) {
  const current = modeOf();
  const select = el(`select.profile-select.permission-mode-select${current === "full" ? ".danger" : ""}`, {
    title: t("Permission mode of the chat (Shift+Tab in the message box changes it)"),
  }, availableModes(owner).map((mode) => el("option", { value: mode.value, text: t(mode.label), title: t(mode.title),
    selected: mode.value === current })));
  select.addEventListener("change", () => setMode(select.value));
  return select;
}

/** The mode next to the message box when it is not "ask"; a click goes to the next one. */
export function modeChip() {
  const chip = el("button.toggle-chip.on.composer-mode-chip", { type: "button", hidden: true });
  const render = () => {
    const mode = modeOf();
    const spec = PERMISSION_MODES.find((item) => item.value === mode);
    chip.hidden = mode === "ask";
    chip.classList.toggle("danger", Boolean(spec.danger));
    chip.textContent = t(spec.label);
    chip.title = `${t(spec.title)} · ${t("Shift+Tab changes the mode")}`;
  };
  chip.addEventListener("click", () => setMode(nextMode(modeOf())));
  appState.on("preferences", render);
  render();
  return chip;
}
