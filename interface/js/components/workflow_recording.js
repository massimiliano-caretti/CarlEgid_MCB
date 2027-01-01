// @ts-check
/**
 * "/record-workflow": the owner records what he does in a chat (his requests, the tool calls of the turns, the files
 * changed, the commands of a terminal panel when the page has one) and CarlEgid proposes it as a skill (a SKILL.md
 * on the usual proposal card, written only when he confirms: engine/memory/workflow_recording.py).
 *
 * The first "/record-workflow" starts the recording of the open chat, the second stops it; while it runs the status
 * line shows "● Recording a workflow" (registered item "workflow", Settings > Interface > status line).
 * Terminal panels call noteTerminalCommand(command) for each command typed; they are sent with the stop.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { registerStatusItem } from "./status_bar.js";
import { showToast } from "./toast.js";

const MAX_TERMINAL_COMMANDS = 200;

/** The chat being recorded (null = none) and the terminal commands typed meanwhile. */
const state = { conversationId: /** @type {string | null} */ (null), terminal: /** @type {string[]} */ ([]) };
// The status line item, registered once with this module (shown only while the open chat is being recorded)
const refreshStatus = registerStatusItem({
  id: "workflow", label: mark("Workflow recording"),
  text: () => (state.conversationId && state.conversationId === appState.get("currentConversationId")
    ? `● ${t("Recording a workflow")}` : ""),
});

/** For a terminal panel of the page: one command the owner typed (kept only while a recording runs). */
export function noteTerminalCommand(command) {
  if (state.conversationId && String(command || "").trim() && state.terminal.length < MAX_TERMINAL_COMMANDS) {
    state.terminal.push(String(command));
  }
}

/**
 * Starts or stops the recording of the open chat. onProposal(): the proposal card was attached (reload the chat).
 * @param {any} client  EngineClient
 * @param {{ onProposal?: () => void }} [options]
 */
export async function toggleWorkflowRecording(client, { onProposal } = {}) {
  const conversationId = appState.get("currentConversationId");
  if (!conversationId) {
    showToast(t("Open a chat first"));
    return null;
  }
  try {
    const current = await client.workflowRecording(conversationId);
    if (!current.recording) {
      const started = await client.startWorkflowRecording(conversationId);
      state.conversationId = conversationId;
      state.terminal = [];
      showToast(t("Recording the workflow of this chat: do the steps, then /record-workflow again to stop"));
      refreshStatus();
      return started;
    }
    const result = await client.stopWorkflowRecording(conversationId, state.terminal);
    state.conversationId = null;
    state.terminal = [];
    refreshStatus();
    if (result.proposal) {
      showToast(t("Workflow recorded: the proposed skill is below the last answer (saved only if you confirm)"));
      onProposal?.();
    } else {
      showToast(t("Nothing was recorded: no request or tool call since the start"));
    }
    return result;
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
}
