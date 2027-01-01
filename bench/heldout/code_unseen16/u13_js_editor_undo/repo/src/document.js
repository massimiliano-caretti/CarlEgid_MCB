export class TextDocument {
  #text;

  constructor(text = "") {
    this.#text = String(text);
  }

  get text() {
    return this.#text;
  }

  get length() {
    return this.#text.length;
  }

  #check(pos) {
    if (!Number.isInteger(pos) || pos < 0 || pos > this.#text.length) {
      throw new RangeError(`position ${pos} outside 0..${this.#text.length}`);
    }
  }

  insert(pos, str) {
    this.#check(pos);
    this.#text = this.#text.slice(0, pos) + str + this.#text.slice(pos);
  }

  delete(pos, length) {
    this.#check(pos);
    this.#check(pos + length);
    const removed = this.#text.slice(pos, pos + length);
    this.#text = this.#text.slice(0, pos) + this.#text.slice(pos + length);
    return removed;
  }
}
