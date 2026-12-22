import { TextDocument } from "./document.js";

export class Editor {
  constructor(text = "") {
    this.doc = new TextDocument(text);
    this.cursor = this.doc.length;
  }

  get text() {
    return this.doc.text;
  }

  moveCursor(pos) {
    this.cursor = Math.max(0, Math.min(pos, this.doc.length));
  }

  type(str) {
    this.doc.insert(this.cursor, str);
    this.cursor += str.length;
  }

  paste(str) {
    this.type(str);
  }

  backspace() {
    if (this.cursor === 0) return "";
    const removed = this.doc.delete(this.cursor - 1, 1);
    this.cursor -= 1;
    return removed;
  }

  deleteRange(start, end) {
    const [from, to] = start <= end ? [start, end] : [end, start];
    const removed = this.doc.delete(from, to - from);
    this.cursor = from;
    return removed;
  }
}
