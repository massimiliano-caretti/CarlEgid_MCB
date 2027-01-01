/**
 * "/compact": the chat's main model summarises the conversation now (engine/agents/chat/compaction.py,
 * POST /api/conversations/{id}/compact). The engine's notice is shown as a toast and the summary in a dialog; the
 * messages of the chat are not touched (they all stay in the history). When the model writes no summary the notice
 * says that nothing was compacted.
 */

import { t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { renderMarkdown } from "../utils/markdown.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export async function compactChat(client) {
  const conversationId = appState.get("currentConversationId");
  if (!conversationId) return null;
  showToast(t("Compacting the conversation…"));
  let result;
  try {
    result = await client.request(`/api/conversations/${conversationId}/compact`, { method: "POST" });
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const notice = tEngine(String(result.message || ""), result.message_key, result.message_params);
  showToast(notice, { error: Boolean(result.fallback) });
  if (result.summary) showSummary(result, notice);
  return result;
}

/** The summary the next turns start from (read-only). */
function showSummary(result, notice) {
  const { body } = openDialog({ title: t("Conversation summary"), wide: true });
  body.append(
    el("p.muted", { text: notice }),
    el("div.compact-summary", {}, [renderMarkdown(result.summary)]),
  );
}
