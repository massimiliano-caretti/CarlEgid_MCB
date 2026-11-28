/**
 * Canvas document editor (side panel): a text the user and CarlEgid refine together.
 *
 *  - edit the Markdown by hand (saved automatically) or read the formatted preview
 *  - select a passage and ask for a change ("shorter", "more formal", free text):
 *    only that passage is rewritten; with no selection the whole text
 *  - every save is a version: any earlier version can be read, compared with the
 *    current text and restored
 *  - export to Markdown, Word, PDF
 */

import { getAssistantName, mark, t } from "../i18n/index.js";
import { clear, copyToClipboard, el, icon } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { ICONS } from "../utils/icons.js";
import { renderMarkdown } from "../utils/markdown.js";
import { showToast } from "./toast.js";

const AUTOSAVE_DELAY_MS = 1500;
const MAX_DIFF_LINES = 1500;
const QUICK_INSTRUCTIONS = [mark("Shorter"), mark("More formal"), mark("Friendlier"), mark("Fix grammar and spelling"),
  mark("Expand with more detail"), mark("Simplify")];
const EXPORT_FORMATS = [["md", "Markdown"], ["docx", "Word"], ["pdf", "PDF"]];

/** Line by line comparison (longest common subsequence): [{ kind: "same" | "added" | "removed", text }]. */
export function diffLines(before, after) {
  const a = before.split("\n").slice(0, MAX_DIFF_LINES);
  const b = after.split("\n").slice(0, MAX_DIFF_LINES);
  const lengths = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      lengths[i][j] = a[i] === b[j] ? lengths[i + 1][j + 1] + 1 : Math.max(lengths[i + 1][j], lengths[i][j + 1]);
    }
  }
  const result = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { result.push({ kind: "same", text: a[i] }); i += 1; j += 1; }
    else if (lengths[i + 1][j] >= lengths[i][j + 1]) { result.push({ kind: "removed", text: a[i] }); i += 1; }
    else { result.push({ kind: "added", text: b[j] }); j += 1; }
  }
  while (i < a.length) { result.push({ kind: "removed", text: a[i] }); i += 1; }
  while (j < b.length) { result.push({ kind: "added", text: b[j] }); j += 1; }
  return result;
}

export class CanvasDocumentView {
  /** @param {{document_id: string}} preview  @param {EngineClient} client */
  constructor(preview, client) {
    this.client = client;
    this.documentId = preview.document_id;
    this.document = null;
    this.mode = "edit";              // "edit" | "preview" | "version"
    this.saveTimer = null;
    this.root = el("div.canvas-document", {}, [el("p.muted", { text: t("Loading the document...") })]);
    this.load();
  }

  async load() {
    try {
      this.document = await this.client.canvasDocument(this.documentId);
      this.mode = this.mode === "version" ? "edit" : this.mode;
      this.render();
    } catch (error) {
      this.root.replaceChildren(el("p.error-box", { text: error.message }));
    }
  }

  /** Called when CarlEgid changed the document while it is open: unsaved text is kept, otherwise it reloads. */
  refresh() {
    if (this.textarea && this.textarea.value !== this.document?.content) {
      showToast(t("CarlEgid updated the document: save or discard your changes to see the new version"));
      return;
    }
    this.load();
  }

  // ------------------------------------------------------------ rendering
  render() {
    const doc = this.document;
    this.status = el("span.canvas-document-status.muted", { text: t("Saved") });
    const versions = el("select", { title: t("Versions of the document") }, doc.versions.map((version) => el("option", {
      value: String(version.number),
      text: `${t("Version {n}", { n: version.number })} · ${version.author === "user" ? t("you") : getAssistantName()} · ${formatTime(version.created_at)}`
        + (version.note ? ` · ${version.note}` : ""),
    })));
    versions.addEventListener("change", () => this.showVersion(Number(versions.value)));

    const exportMenu = el("select", { title: t("Export the document as a file") },
      [el("option", { value: "", text: t("Export...") }), ...EXPORT_FORMATS.map(([value, label]) => el("option", { value, text: label }))]);
    exportMenu.addEventListener("change", async () => {
      const format = exportMenu.value;
      exportMenu.value = "";
      if (!format) return;
      await this.saveNow();
      window.open(this.client.canvasExportUrl(this.documentId, format), "_blank");
    });

    const toggle = el("button.canvas-action", { onclick: () => { this.mode = this.mode === "preview" ? "edit" : "preview"; this.render(); } },
      [icon(this.mode === "preview" ? ICONS.edit : ICONS.play), this.mode === "preview" ? t("Edit") : t("Preview")]);
    const copy = el("button.canvas-action", { onclick: async () => { await copyToClipboard(this.currentText()); showToast(t("Text copied")); } },
      [icon(ICONS.copy), t("Copy")]);

    this.body = el("div.canvas-document-body");
    this.renderBody();
    this.root.replaceChildren(
      el("div.canvas-document-toolbar", {}, [versions, toggle, copy, exportMenu, this.status]),
      this.body,
      this.renderChangeBar(),
    );
  }

  renderBody() {
    clear(this.body);
    if (this.mode === "preview") {
      this.textarea = null;
      this.body.append(el("div.canvas-document-preview", {}, [renderMarkdown(this.document.content)]));
      return;
    }
    this.textarea = el("textarea.canvas-document-text", { value: this.document.content, spellcheck: true });
    this.textarea.addEventListener("input", () => {
      this.status.textContent = t("Unsaved changes");
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => this.saveNow(), AUTOSAVE_DELAY_MS);
    });
    this.body.append(this.textarea);
  }

  /** Bar to ask CarlEgid for a change on the selected passage (or on the whole text). */
  renderChangeBar() {
    const instruction = el("input", { placeholder: t("Select a passage and say how to change it (or leave it unselected for the whole text)") });
    const apply = el("button.button.primary.small", { text: t("Apply") });
    const run = async (text) => {
      if (!text.trim() || this.mode !== "edit") return;
      const start = this.textarea.selectionStart;
      const end = this.textarea.selectionEnd;
      apply.disabled = true;
      this.status.textContent = t("CarlEgid is rewriting...");
      try {
        clearTimeout(this.saveTimer);
        this.document = await this.client.transformCanvasDocument(this.documentId, { start, end, instruction: text, content: this.textarea.value });
        instruction.value = "";
        this.render();
        showToast(t("Passage rewritten: the previous text is in the versions"));
      } catch (error) {
        showToast(error.message, { error: true });
        this.status.textContent = t("Unsaved changes");
      } finally {
        apply.disabled = false;
      }
    };
    apply.addEventListener("click", () => run(instruction.value));
    instruction.addEventListener("keydown", (event) => { if (event.key === "Enter") run(instruction.value); });
    const chips = el("div.choice-chips", {}, QUICK_INSTRUCTIONS.map((label) =>
      el("button.choice-chip.small", { text: t(label), onclick: () => run(label) })));
    const bar = el("div.canvas-document-change", { hidden: this.mode !== "edit" }, [chips, el("div.form-row", {}, [instruction, apply])]);
    return bar;
  }

  /** An earlier version: read-only, compared with the current text, with a button to restore it. */
  async showVersion(number) {
    if (number === this.document.version) { this.mode = "edit"; this.render(); return; }
    await this.saveNow();
    let version;
    try { version = await this.client.canvasVersion(this.documentId, number); } catch (error) { showToast(error.message, { error: true }); return; }
    this.mode = "version";
    this.textarea = null;
    const lines = diffLines(version.content, this.document.content);
    const diff = el("div.canvas-document-diff", {}, lines.map((line) =>
      el(`div.diff-line.${line.kind}`, { text: `${line.kind === "added" ? "+ " : line.kind === "removed" ? "− " : "  "}${line.text}` })));
    clear(this.body).append(
      el("div.form-row", {}, [
        el("span.muted", { text: t("Version {n} compared with the current text (− only in this version, + only in the current one)", { n: number }) }),
        el("button.button.small.primary", {
          text: t("Restore this version"),
          onclick: async () => {
            try {
              this.document = await this.client.restoreCanvasVersion(this.documentId, number);
            } catch (error) {
              showToast(error.message, { error: true });
              return;
            }
            this.mode = "edit";
            this.render();
            showToast(t("Version restored"));
          },
        }),
        el("button.button.small", { text: t("Back to the current text"), onclick: () => { this.mode = "edit"; this.render(); } }),
      ]),
      diff,
    );
    this.root.querySelector(".canvas-document-change").hidden = true;
  }

  // ------------------------------------------------------------ saving
  currentText() {
    return this.textarea ? this.textarea.value : this.document.content;
  }

  async saveNow() {
    clearTimeout(this.saveTimer);
    if (!this.textarea || this.textarea.value === this.document.content) return;
    try {
      const saved = await this.client.saveCanvasDocument(this.documentId, this.textarea.value);
      this.document = saved;
      this.status.textContent = t("Saved");
    } catch (error) {
      this.status.textContent = t("Not saved: {error}", { error: error.message });
    }
  }
}
