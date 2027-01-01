import test from "node:test";
import assert from "node:assert/strict";
import { Editor } from "../src/editor.js";
import { TextDocument } from "../src/document.js";
import { handleKey, normaliseKey } from "../src/keys.js";
import { lineCount } from "../src/stats.js";

test("document bounds", () => {
  const doc = new TextDocument("abc");
  assert.throws(() => doc.insert(4, "x"), RangeError);
  assert.throws(() => doc.delete(2, 2), RangeError);
  assert.equal(doc.delete(0, 2), "ab");
  assert.equal(doc.text, "c");
});

test("editor basics unchanged", () => {
  const editor = new Editor("hello");
  assert.equal(editor.cursor, 5);
  editor.moveCursor(99);
  assert.equal(editor.cursor, 5);
  editor.moveCursor(-3);
  assert.equal(editor.cursor, 0);
  assert.equal(editor.backspace(), "");
  editor.moveCursor(5);
  assert.equal(editor.backspace(), "o");
  assert.equal(editor.deleteRange(3, 1), "el");
  assert.equal(editor.text, "hl");
  assert.equal(editor.cursor, 1);
  editor.paste("ZZ");
  assert.equal(editor.text, "hZZl");
});

test("keys unchanged", () => {
  const editor = new Editor("ab");
  handleKey(editor, "LEFT");
  handleKey(editor, "enter");
  assert.equal(editor.text, "a\nb");
  handleKey(editor, "end");
  assert.equal(editor.cursor, 3);
  assert.equal(normaliseKey("Ctrl + Shift + Z"), "ctrl+shift+z");
  assert.equal(lineCount("a\nb"), 2);
  assert.equal(lineCount(""), 0);
});
