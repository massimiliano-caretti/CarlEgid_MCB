"use strict";

/**
 * The chat's permission mode in VS Code (engine/security/permissions/permission_modes.py), in Claude Code's order:
 * ask | accept_edits | plan | full | auto.
 *   full  "Approve everything", offered only with the setting carlegid.allowApproveEverything (off by default), as
 *         Claude Code's bypass mode needs its own switch; chosen with each turn, never remembered with the chat. The
 *         engine still asks for outward actions, installs, deletes and hardware
 *   auto  offered only when the engine has agent.auto_mode on (its capability "auto_mode"): the permission guardian
 *         approves the low-risk, reversible, in-project requests; everything else gets the dialog
 */

const EDITOR_MODES = ["ask", "accept_edits", "plan", "full", "auto"];

/** The modes this panel may offer: full with the setting, auto with the engine's capability. */
function offeredModes({ approveEverything = false, autoMode = false } = {}) {
  return EDITOR_MODES.filter((mode) => (mode !== "full" || approveEverything) && (mode !== "auto" || autoMode));
}

/** The mode a chat was left in (conversation.plan_mode / conversation.permission_mode; full is never remembered). */
function chatMode(conversation) {
  if (conversation && conversation.plan_mode) return "plan";
  const stored = conversation && conversation.permission_mode;
  return stored === "accept_edits" || stored === "auto" ? stored : "ask";
}

/** The panel's options of a mode. */
function modeOptions(mode) {
  return { planMode: mode === "plan", acceptEdits: mode === "accept_edits", fullAccess: mode === "full", autoMode: mode === "auto" };
}

/** The mode of the panel's options. */
function modeOf(options) {
  if (!options) return "ask";
  return options.planMode ? "plan" : options.fullAccess ? "full" : options.autoMode ? "auto" : options.acceptEdits ? "accept_edits" : "ask";
}

module.exports = { EDITOR_MODES, offeredModes, chatMode, modeOptions, modeOf };
