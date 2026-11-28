/**
 * `@file` / `@folder` mentions in the message box (as in the VS Code extension), from the chat's project folder.
 *
 * While "@file:ma" (or "@folder:sr") is typed anywhere in the box, a list of matching files of the folder opens above
 * the box (the engine lists them: GET /api/conversations/{id}/mentions, owner only); choosing one writes the token
 * ("@file:src/main.py", quoted when it has spaces). "@fi" / "@fo" after other text propose the two kinds; at the start
 * of the box the "@" menu of the custom agents lists them too (main.js).
 * When the message is sent, its mentions are read by the engine (POST .../mentions/resolve: inside the folder only,
 * hidden / secret files and denied paths excluded, secrets redacted) and go with the message as "context" cards, the
 * same cards the extension sends; the tokens stay in the text.
 *
 * The parsing functions are pure (tested in node); the menu reuses the look of the "/" menu (slash-menu classes).
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";

export const FILE_MENTION_KINDS = [
  { kind: "file", description: mark("Attach a file of the project") },
  { kind: "folder", description: mark("Attach the list of files of a folder") },
];
const KIND_NAMES = FILE_MENTION_KINDS.map((item) => item.kind);
const MENTION_PATTERN = /(^|\s)@(file|folder):(?:"([^"\n]+)"|(\S+))/g;
const MAX_MENTIONS = 8;
const DEBOUNCE_MS = 120;

/**
 * The mention being typed at the caret: {start, end, kind, query} ("@file:ma" -> kind "file", query "ma"),
 * {start, end, kind: null, query} for "@fi" after other text (the kinds are proposed), else null.
 */
export function fileMentionAt(text, caret) {
  const source = String(text || "");
  const end = Math.max(0, Math.min(caret ?? source.length, source.length));
  const before = source.slice(0, end);
  // Inside an open quote ('@file:"my no'): the token starts at the word holding that quote, spaces included
  let start = (before.match(/"/g) || []).length % 2 ? before.lastIndexOf("\"") : end;
  while (start > 0 && !/\s/.test(source[start - 1])) start -= 1;
  const token = source.slice(start, end);
  if (!token.startsWith("@")) return null;
  const body = token.slice(1);
  const colon = body.indexOf(":");
  if (colon < 0) {
    // At the very start of the box "@..." is the custom agents' menu (which lists file / folder itself)
    if (start === 0 || !body || !KIND_NAMES.some((kind) => kind.startsWith(body.toLowerCase()))) return null;
    return { start, end, kind: null, query: body.toLowerCase() };
  }
  const kind = body.slice(0, colon).toLowerCase();
  if (!KIND_NAMES.includes(kind)) return null;
  return { start, end, kind, query: body.slice(colon + 1).replace(/^"/, "").replace(/"$/, "") };
}

/** The @file / @folder mentions of a message, in order, without duplicates: [{kind, value}]. */
export function parseFileMentions(text) {
  const found = [];
  for (const match of String(text || "").matchAll(MENTION_PATTERN)) {
    const value = (match[3] || match[4] || "").replace(/[.,;:!?)\]]+$/, "");
    if (value && !found.some((item) => item.kind === match[2] && item.value === value)) found.push({ kind: match[2], value });
    if (found.length >= MAX_MENTIONS) break;
  }
  return found;
}

/** The box text with the token at [start, end) replaced, and the caret after it. */
export function replaceToken(text, start, end, insert) {
  const before = text.slice(0, start);
  const after = text.slice(end);
  const spacer = insert.endsWith(":") || after.startsWith(" ") ? "" : " ";
  return { text: `${before}${insert}${spacer}${after}`, caret: before.length + insert.length + spacer.length };
}

export class FileMentionMenu {
  /**
   * @param {{ textarea: HTMLTextAreaElement, container: HTMLElement, available: () => boolean,
   *           suggest: (kind: string, query: string) => Promise<{label, detail, insert}[]>, onChange?: () => void }} options
   */
  constructor({ textarea, container, available, suggest, onChange = null }) {
    this.textarea = textarea;
    this.available = available;
    this.suggest = suggest;
    this.onChange = onChange;
    this.root = el("div.slash-menu", { role: "listbox", "aria-label": t("Files of the project"), hidden: true });
    this.items = [];
    this.active = -1;
    this.found = null;
    this.sequence = 0;
    this.timer = null;
    container.append(this.root);
    this.root.addEventListener("mousedown", (event) => event.preventDefault());
  }

  get open() {
    return !this.root.hidden;
  }

  refresh() {
    clearTimeout(this.timer);
    const found = this.available() ? fileMentionAt(this.textarea.value, this.textarea.selectionStart) : null;
    this.found = found;
    if (!found) return this.close();
    if (!found.kind) {
      return this.render(FILE_MENTION_KINDS.filter((item) => item.kind.startsWith(found.query))
        .map((item) => ({ label: `@${item.kind}:`, detail: t(item.description), insert: `@${item.kind}:` })));
    }
    const sequence = ++this.sequence;
    this.timer = setTimeout(async () => {
      let items = [];
      try { items = await this.suggest(found.kind, found.query); } catch (_) { items = []; }
      if (sequence === this.sequence && this.found === found) this.render(items);
    }, DEBOUNCE_MS);
    return undefined;
  }

  render(items) {
    clear(this.root);
    this.items = [];
    if (!items.length) return this.close();
    items.forEach((item, index) => {
      const node = el("button.slash-item", { type: "button", role: "option", id: `file-mention-${index}` }, [
        el("span.slash-name", { text: item.label }),
        item.detail ? el("span.slash-description", { text: item.detail }) : null,
      ]);
      const entry = { node, item };
      node.addEventListener("click", () => this.choose(entry));
      this.items.push(entry);
      this.root.append(node);
    });
    this.root.hidden = false;
    this.setActive(0);
    return undefined;
  }

  setActive(index) {
    this.active = index;
    this.items.forEach((entry, position) => {
      entry.node.setAttribute("aria-selected", String(position === index));
      entry.node.classList.toggle("active", position === index);
      if (position === index) entry.node.scrollIntoView?.({ block: "nearest" });
    });
  }

  close() {
    this.root.hidden = true;
    this.items = [];
    this.active = -1;
  }

  /** Arrows, Enter / Tab and Escape while the list is open; true when the key was used here. */
  handleKeydown(event) {
    if (!this.open || event.isComposing || !this.items.length) return false;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      this.setActive((this.active + step + this.items.length) % this.items.length);
      return true;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      this.close();
      return true;
    }
    if ((event.key === "Enter" && !event.shiftKey) || event.key === "Tab") {
      event.preventDefault();
      this.choose(this.items[Math.max(0, this.active)]);
      return true;
    }
    return false;
  }

  choose(entry) {
    const found = this.found;
    if (!entry || !found) return;
    const { text, caret } = replaceToken(this.textarea.value, found.start, found.end, entry.item.insert);
    this.textarea.value = text;
    this.textarea.setSelectionRange?.(caret, caret);
    this.textarea.focus?.();
    this.close();
    if (this.onChange) this.onChange();
    if (entry.item.insert.endsWith(":")) this.refresh();      // a kind was chosen: now the files
  }
}
