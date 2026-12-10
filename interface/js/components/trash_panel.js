/**
 * Trash of the web interface ("/trash", the "Open the Trash" button of the deletion guard card): the deletes the
 * user approved, kept recoverable by CarlEgid for safety.trash_days (engine/storage/trash.py).
 *
 *   Restore        puts the file or folder back where it was (next to it when that name is taken now)
 *   Empty trash    removes every entry for good, after a confirmation (the user's own action)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

function size(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let value = Number(bytes) || 0;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return unit ? `${value.toFixed(1)} ${units[unit]}` : `${value} B`;
}

export class TrashPanel {
  constructor(client) {
    this.client = client;
    this.dialog = null;
    document.addEventListener("carlegid:open-trash", () => this.open());   // the deletion guard card's link
  }

  async open() {
    if (this.dialog) this.dialog.close();
    this.dialog = openDialog({ title: t("Trash"), wide: true, onClose: () => { this.dialog = null; } });
    this.dialog.body.append(el("p.muted", { text: t("Loading...") }));
    await this.refresh();
  }

  async refresh() {
    if (!this.dialog) return;
    let data;
    try {
      data = await this.client.trash();
    } catch (error) {
      this.dialog.body.replaceChildren(el("p.error-text", { text: error.message }));
      return;
    }
    const entries = data.entries || [];
    const intro = el("p.muted", { text: t("Files and folders you approved deleting are kept here for {days} days, then removed.", { days: data.days }) });
    if (!entries.length) {
      this.dialog.body.replaceChildren(intro, el("p.muted", { text: t("The trash is empty.") }));
      return;
    }
    const empty = el("div.choice-chips", {}, [
      el("button.choice-chip", { text: t("Empty the trash"), onclick: () => this.emptyAll(entries.length) }),
    ]);
    const rows = entries.map((entry) => el("div.changes-file", {}, [
      el("div", {}, [
        el("code", { text: entry.original }),
        el("span.muted", { text: ` ${entry.kind === "folder" ? t("folder, {count} entries", { count: entry.count }) : ""} ${size(entry.size)} · ${String(entry.trashed_at || "").slice(0, 16).replace("T", " ")}` }),
      ]),
      entry.reason ? el("p.muted", { text: entry.reason }) : null,
      el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t("Restore"), onclick: () => this.restore(entry) }),
      ]),
    ]));
    this.dialog.body.replaceChildren(intro, empty, ...rows);
  }

  async restore(entry) {
    try {
      const result = await this.client.restoreTrash(entry.id);
      showToast(t("Restored to {path}", { path: result.restored_to }));
    } catch (error) {
      showToast(error.message, { error: true });
    }
    await this.refresh();
  }

  async emptyAll(count) {
    if (!(await confirmDialog(t("Trash"), t("Delete for good the {count} entries of the trash? They cannot be restored afterwards.", { count }), t("Empty the trash"), true))) return;
    try {
      await this.client.emptyTrash();
    } catch (error) {
      showToast(error.message, { error: true });
    }
    await this.refresh();
  }
}
