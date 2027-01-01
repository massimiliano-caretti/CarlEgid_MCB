/**
 * Chat controller, the actions on one message (part of ChatController: chat_controller.js copies these methods onto
 * its prototype): edit and resend, rating, the branches and answer versions (< 1/2 >), the bin (delete one message,
 * after a confirmation) and "continue in a new chat from here".
 */

import { t } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { showToast } from "./components/toast.js";
import { confirmDialog } from "./components/dialog.js";

export class ChatMessageMethods {
  editMessage(message, text) {
    if (appState.get("busy")) {
      showToast(t("Wait for the answer to finish or stop it with Stop"));
      return;
    }
    this.composer.startEditing(message.id, text, message.attachments || []);
  }

  async rateMessage(messageId, rating, comment) {
    try {
      await this.client.sendFeedback(messageId, rating, comment);
      showToast(rating === "up" ? t("Thanks for the feedback!") : t("Feedback saved: CarlEgid will take it into account"));
    } catch (error) {
      showToast(t("Feedback not saved: {error}", { error: error.message }), { error: true });
    }
  }

  /** Shows another branch of the conversation (created by editing a message). */
  async selectBranch(userMessageId, position) {
    const conversationId = appState.get("currentConversationId");
    if (appState.get("busy") || !conversationId) return;
    try {
      await this.client.selectBranch(conversationId, userMessageId, position);
      await this.reloadConversation(conversationId);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /**
   * The bin under a message: after an explicit confirmation the engine deletes that user message, or the whole answer
   * turn (with its tool steps and earlier versions), never what follows; then the chat is drawn again.
   */
  async deleteMessage(messageId, role) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId || !messageId) return;
    if (appState.get("busy")) {
      showToast(t("Wait for the answer to finish or stop it with Stop"));
      return;
    }
    const question = role === "user" ? t("Only this message is deleted: the answer and the rest of the chat stay.")
      : t("The whole answer is deleted, with its steps and earlier versions: the rest of the chat stays.");
    if (!await confirmDialog(t("Delete this message?"), question, t("Delete"), true)) return;
    try {
      await this.client.deleteMessage(conversationId, messageId);
      await this.reloadConversation(conversationId);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /**
   * "Continue in a new chat from here": the engine copies the history up to the end of that message's turn into a new
   * chat with the same folder and settings (the original chat is not changed), which opens.
   */
  async forkFrom(messageId, title = null) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId || !messageId) return;
    if (appState.get("busy")) {
      showToast(t("Wait for the answer to finish or stop it with Stop"));
      return;
    }
    try {
      const fork = await this.client.forkConversation(conversationId, messageId, title);
      await this.openConversation(fork.id);
      this.sidebar.reload();
      showToast(t("New chat from here: the original chat is unchanged"));
      // Files that could not get their own copy in the fork stay the original chat's (deleting it removes them)
      if (fork.attachments_shared?.length) {
        showToast(t("These files are still shared with the original chat: {files}", { files: fork.attachments_shared.join(", ") }));
      }
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /** Shows another version of the answer (< 1/2 >). */
  async selectVariant(userMessageId, position) {
    const conversationId = appState.get("currentConversationId");
    if (appState.get("busy") || !conversationId) return;
    try {
      await this.client.selectVariant(conversationId, userMessageId, position);
      await this.reloadConversation(conversationId);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }
}
