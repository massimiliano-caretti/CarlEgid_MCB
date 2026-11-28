"use strict";

/**
 * The chat's permission mode in VS Code (engine/security/permissions/permission_modes.py): ask | accept_edits |
 * plan. "full" (Approve everything) is never sent from the editor: every permission is asked there.
 */

const EDITOR_MODES = ["ask", "accept_edits", "plan"];

/** The mode a chat was left in (conversation.plan_mode / conversation.permission_mode). */
function chatMode(conversation) {
  if (conversation && conversation.plan_mode) return "plan";
  return conversation && conversation.permission_mode === "accept_edits" ? "accept_edits" : "ask";
}

/** The panel's options of a mode. */
function modeOptions(mode) {
  return { planMode: mode === "plan", acceptEdits: mode === "accept_edits" };
}

module.exports = { EDITOR_MODES, chatMode, modeOptions };
