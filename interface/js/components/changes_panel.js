/**
 * Changes panel of the web interface ("/changes", the "Review the changes" button of the verification card and of the
 * delivery report):
 * the files changed by the latest turn with their hunks, as the IDE extensions show them.
 *
 *   Accept       marks the hunk as reviewed (nothing changes on disk)
 *   Reject       puts the original lines back from the turn's restore point; the words typed with the rejection
 *                reach the agent at its next turn ("per-hunk comment")
 *   Keep with a note / Add a note   the change stays (accepted) and the comment ("keep this, but rename X") reaches
 *                the agent at its next turn, with the lines it is about
 *   Accept all / Reject all / Undo the turn act on every file of the restore point
 *
 * The engine validates every rejection against the restore point (engine/integrations/editor_review/), so a
 * hunk that no longer matches the file is refused and the list is reloaded.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const STATUS_TEXT = { added: "new", deleted: "deleted" };

function hunkHeader(hunk) {
  return `@@ -${hunk.old_start},${hunk.old_lines} +${hunk.new_start},${hunk.new_lines} @@`;
}

function hunkLines(hunk) {
  const pre = el("pre.arena-diff.changes-hunk-lines");
  for (const line of hunk.removed || []) pre.append(el("span.diff-line.removed", { text: `-${line.replace(/\r?\n$/, "")}` }));
  for (const line of hunk.added || []) pre.append(el("span.diff-line.added", { text: `+${line.replace(/\r?\n$/, "")}` }));
  return pre;
}

export class ChangesPanel {
  constructor(client, conversationId) {
    this.client = client;
    this.conversationId = conversationId;        // () => current chat id
    this.dialog = null;
    // "Show me the diff" said by voice (chat_voice.js applyTurnCommand)
    globalThis.document?.addEventListener?.("carlegid:open-changes", () => this.open());
  }

  async open() {
    const id = this.conversationId();
    if (!id) {
      showToast(t("Open a chat first"));
      return;
    }
    if (this.dialog) this.dialog.close();
    // Bound to the chat shown: a chat opened meanwhile (Ctrl+K, a notification) must not receive these actions
    this.chatId = id;
    this.dialog = openDialog({ title: t("Changes of the last turn"), wide: true, onClose: () => { this.dialog = null; } });
    this.dialog.body.append(el("p.muted", { text: t("Loading...") }));
    await this.refresh();
  }

  async refresh() {
    if (!this.dialog) return;
    const id = this.chatId;
    let data;
    try {
      data = await this.client.editorChanges(id);
    } catch (error) {
      this.dialog.body.replaceChildren(el("p.error-text", { text: error.message }));
      return;
    }
    this.data = data;
    this.render(data);
  }

  render(data) {
    const { body } = this.dialog;
    const files = (data.files || []).filter((file) => file.status !== "unchanged");
    const point = data.checkpoint;
    if (!point || !files.length) {
      body.replaceChildren(el("p.muted", { text: t("No file changes to review.") }));
      return;
    }
    const header = el("div.changes-header", {}, [
      el("strong", { text: t("Turn #{id}: {label}", { id: point.id, label: String(point.label || "").slice(0, 80) }) }),
      el("span.muted", { text: data.pending ? t("{count} to review", { count: data.pending }) : t("reviewed") }),
      data.busy ? el("span.muted", { text: t("Wait for CarlEgid to finish answering") }) : null,
    ]);
    const all = el("div.choice-chips", {}, [
      el("button.choice-chip", { text: t("Accept all"), onclick: () => this.run(() => this.client.acceptChanges(this.chatId, { checkpoint: point.id })) }),
      el("button.choice-chip", { text: t("Reject all"), onclick: () => this.confirmThen(t("Put every file of this turn back as it was before?"),
        () => this.client.rejectChanges(this.chatId, { checkpoint: point.id })) }),
      el("button.choice-chip", { text: t("Undo the turn"), onclick: () => this.confirmThen(t("Undo every file change of turn #{id} (and of the turns after it)?", { id: point.id }),
        () => this.client.undoTurn(this.chatId, point.id)) }),
    ]);
    body.replaceChildren(header, all, ...files.map((file) => this.fileView(file, point)));
  }

  fileView(file, point) {
    const status = STATUS_TEXT[file.status] ? t(STATUS_TEXT[file.status]) : "";
    const summary = el("summary", {}, [
      el("code", { text: file.relative || file.path }),
      status ? el("span.muted", { text: ` ${status}` }) : null,
      el("span.muted.changes-counts", { text: ` +${file.added || 0} −${file.removed || 0} · ${file.pending ? t("{count} to review", { count: file.pending }) : t("reviewed")}` }),
    ]);
    const details = el("details.changes-file", { open: Boolean(file.pending) }, [summary]);
    if (file.too_large) {
      details.append(el("p.muted", { text: t("File too large for the review: use Undo") }));
      return details;
    }
    const actions = el("div.choice-chips", {}, [
      el("button.choice-chip", { text: t("Accept file"), onclick: () => this.run(() => this.client.acceptChanges(this.chatId, { path: file.path, checkpoint: point.id })) }),
      el("button.choice-chip", { text: t("Reject the file"), onclick: () => this.confirmThen(
        file.status === "added" ? t("Delete {name}, created by CarlEgid?", { name: file.relative || file.path })
          : t("Put {name} back as it was before CarlEgid's turn?", { name: file.relative || file.path }),
        () => this.client.rejectChanges(this.chatId, { path: file.path, checkpoint: point.id })) }),
    ]);
    details.append(actions, ...(file.hunks || []).map((hunk) => this.hunkView(file, hunk, point)));
    return details;
  }

  hunkView(file, hunk, point) {
    const accepted = hunk.status === "accepted";
    const row = el(`div.changes-hunk${accepted ? ".accepted" : ""}`, {}, [
      el("div.changes-hunk-header", {}, [
        el("code", { text: hunkHeader(hunk) }),
        accepted ? el("span.muted", { text: t("Accepted") }) : null,
      ]),
      hunkLines(hunk),
    ]);
    if (!accepted) {
      row.append(el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t("Accept"), onclick: () => this.run(() => this.client.acceptChanges(this.chatId, { path: file.path, hunk_ids: [hunk.id], checkpoint: point.id })) }),
        el("button.choice-chip", { text: t("Keep with a note"), onclick: () => this.noteHunk(file, hunk, point) }),
        el("button.choice-chip", { text: t("Reject"), onclick: () => this.rejectHunk(file, hunk, point) }),
      ]));
    } else {
      row.append(el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t("Add a note"), onclick: () => this.noteHunk(file, hunk, point) }),
      ]));
    }
    return row;
  }

  /** Keep the change and leave a comment for the agent (it reads it at its next turn). */
  noteHunk(file, hunk, point) {
    const input = el("input.changes-reason", { placeholder: t("Your note for CarlEgid (e.g. keep this, but rename X)") });
    const dialog = openDialog({ title: t("Keep this change with a note") });
    dialog.body.append(hunkLines(hunk), input);
    const send = async () => {
      const note = input.value.trim();
      if (!note) {
        input.focus();
        return;
      }
      dialog.close();
      const done = await this.run(() => this.client.acceptChanges(this.chatId, {
        path: file.path, hunk_ids: [hunk.id], checkpoint: point.id, note,
      }));
      if (done) showToast(t("CarlEgid reads your note at its next turn"));
    };
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") send(); });
    dialog.footer.append(
      el("button.button.small", { text: t("Cancel"), onclick: () => dialog.close() }),
      el("button.button.small.primary", { text: t("Keep with a note"), onclick: send }),
    );
    input.focus();
  }

  /** Reject with optional words for the agent (they reach it at its next turn). */
  rejectHunk(file, hunk, point) {
    const input = el("input.changes-reason", { placeholder: t("Why? (optional, CarlEgid reads it at its next turn)") });
    const dialog = openDialog({ title: t("Reject this change") });
    dialog.body.append(hunkLines(hunk), input);
    dialog.footer.append(
      el("button.button.small", { text: t("Cancel"), onclick: () => dialog.close() }),
      el("button.button.small.primary", { text: t("Reject"), onclick: async () => {
        dialog.close();
        await this.run(() => this.client.rejectChanges(this.chatId, {
          path: file.path, hunk_id: hunk.id, checkpoint: point.id, reason: input.value.trim(),
        }));
      } }),
    );
    input.focus();
  }

  async confirmThen(question, action) {
    if (!(await confirmDialog(t("Changes"), question, t("Confirm"), true))) return;
    await this.run(action);
  }

  async run(action) {
    let done = false;
    try {
      const result = await action();
      if (result?.restored !== undefined) showToast(t("{count} files restored", { count: result.restored }));
      done = true;
    } catch (error) {
      showToast(error.message, { error: true });
    }
    await this.refresh();
    return done;
  }
}
