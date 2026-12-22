import { TextDocument } from "./document.js";

// One undo step: an insertion or a deletion of `text` at `pos`, with the cursor before and after it.
function step(kind, pos, text, cursorBefore, cursorAfter, open = false) {
  return { kind, pos, text, cursorBefore, cursorAfter, open };
}

export class Editor {
  constructor(text = "", { maxHistory = 100 } = {}) {
    this.doc = new TextDocument(text);
    this.cursor = this.doc.length;
    this.maxHistory = maxHistory;
    this.undoStack = [];
    this.redoStack = [];
  }

  get text() {
    return this.doc.text;
  }

  get canUndo() {
    return this.undoStack.length > 0;
  }

  get canRedo() {
    return this.redoStack.length > 0;
  }

  #closeGroup() {
    const last = this.undoStack[this.undoStack.length - 1];
    if (last) last.open = false;
  }

  #record(entry) {
    this.#closeGroup();
    this.undoStack.push(entry);
    while (this.undoStack.length > this.maxHistory) this.undoStack.shift();
    this.redoStack = [];
  }

  moveCursor(pos) {
    this.#closeGroup();
    this.cursor = Math.max(0, Math.min(pos, this.doc.length));
  }

  type(str) {
    const before = this.cursor;
    this.doc.insert(before, str);
    this.cursor += str.length;
    const last = this.undoStack[this.undoStack.length - 1];
    if (str.length === 1 && last && last.open && last.cursorAfter === before) {
      last.text += str;
      last.cursorAfter = this.cursor;
      this.redoStack = [];
    } else {
      this.#record(step("insert", before, str, before, this.cursor, str.length === 1));
    }
    if (str === " " || str === "\n" || str.length !== 1) this.#closeGroup();
  }

  paste(str) {
    const before = this.cursor;
    this.doc.insert(before, str);
    this.cursor += str.length;
    this.#record(step("insert", before, str, before, this.cursor));
  }

  backspace() {
    if (this.cursor === 0) {
      this.#closeGroup();
      return "";
    }
    const before = this.cursor;
    const removed = this.doc.delete(this.cursor - 1, 1);
    this.cursor -= 1;
    this.#record(step("delete", this.cursor, removed, before, this.cursor));
    return removed;
  }

  deleteRange(start, end) {
    const [from, to] = start <= end ? [start, end] : [end, start];
    const before = this.cursor;
    const removed = this.doc.delete(from, to - from);
    this.cursor = from;
    this.#record(step("delete", from, removed, before, from));
    return removed;
  }

  undo() {
    this.#closeGroup();
    const entry = this.undoStack.pop();
    if (!entry) return false;
    if (entry.kind === "insert") this.doc.delete(entry.pos, entry.text.length);
    else this.doc.insert(entry.pos, entry.text);
    this.cursor = entry.cursorBefore;
    this.redoStack.push(entry);
    return true;
  }

  redo() {
    const entry = this.redoStack.pop();
    if (!entry) return false;
    if (entry.kind === "insert") this.doc.insert(entry.pos, entry.text);
    else this.doc.delete(entry.pos, entry.text.length);
    this.cursor = entry.cursorAfter;
    this.#closeGroup();
    this.undoStack.push(entry);
    return true;
  }
}
