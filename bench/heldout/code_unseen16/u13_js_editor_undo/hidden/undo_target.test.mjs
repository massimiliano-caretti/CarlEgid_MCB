import test from "node:test";
import assert from "node:assert/strict";
import { Editor } from "../src/editor.js";
import { handleKey } from "../src/keys.js";

function typeEach(editor, text) {
  for (const ch of text) editor.type(ch);
}

test("nothing to undo or redo", () => {
  const editor = new Editor("abc");
  assert.equal(editor.canUndo, false);
  assert.equal(editor.canRedo, false);
  assert.equal(editor.undo(), false);
  assert.equal(editor.redo(), false);
  assert.equal(editor.text, "abc");
});

test("typing is undone word by word", () => {
  const editor = new Editor();
  typeEach(editor, "hello world");
  assert.equal(editor.undo(), true);
  assert.equal(editor.text, "hello ");
  assert.equal(editor.cursor, 6);
  assert.equal(editor.undo(), true);
  assert.equal(editor.text, "");
  assert.equal(editor.cursor, 0);
  assert.equal(editor.undo(), false);
  assert.equal(editor.redo(), true);
  assert.equal(editor.text, "hello ");
  assert.equal(editor.redo(), true);
  assert.equal(editor.text, "hello world");
  assert.equal(editor.cursor, 11);
  assert.equal(editor.canRedo, false);
});

test("a cursor move or another edit ends the typing step", () => {
  const editor = new Editor("XY");
  editor.moveCursor(1);
  typeEach(editor, "ab");
  editor.moveCursor(4);
  typeEach(editor, "cd");
  assert.equal(editor.text, "XabYcd");
  editor.undo();
  assert.equal(editor.text, "XabY");
  assert.equal(editor.cursor, 4);
  editor.undo();
  assert.equal(editor.text, "XY");
  assert.equal(editor.cursor, 1);
  const other = new Editor();
  typeEach(other, "ab");
  other.backspace();
  typeEach(other, "c");
  assert.equal(other.text, "ac");
  other.undo();
  assert.equal(other.text, "a");
  other.undo();
  assert.equal(other.text, "ab");
  assert.equal(other.cursor, 2);
  other.undo();
  assert.equal(other.text, "");
});

test("multi-character type, paste and deleteRange are single steps", () => {
  const editor = new Editor("0123456789");
  editor.deleteRange(7, 2);
  assert.equal(editor.text, "01789");
  assert.equal(editor.cursor, 2);
  editor.paste("--");
  editor.type("ab");
  assert.equal(editor.text, "01--ab789");
  editor.undo();
  assert.equal(editor.text, "01--789");
  editor.undo();
  assert.equal(editor.text, "01789");
  assert.equal(editor.cursor, 2);
  editor.undo();
  assert.equal(editor.text, "0123456789");
  assert.equal(editor.cursor, 10);
  editor.redo();
  assert.equal(editor.text, "01789");
  assert.equal(editor.cursor, 2);
});

test("backspace undo puts the cursor back", () => {
  const editor = new Editor("abc");
  editor.moveCursor(2);
  editor.backspace();
  editor.backspace();
  assert.equal(editor.text, "c");
  editor.undo();
  assert.equal(editor.text, "ac");
  assert.equal(editor.cursor, 1);
  editor.undo();
  assert.equal(editor.text, "abc");
  assert.equal(editor.cursor, 2);
  editor.backspace();
  editor.moveCursor(0);
  editor.backspace();
  assert.equal(editor.undo(), true);
  assert.equal(editor.text, "abc");
});

test("a new edit clears redo", () => {
  const editor = new Editor();
  editor.type("one");
  editor.type("two");
  editor.undo();
  assert.equal(editor.canRedo, true);
  editor.type("!");
  assert.equal(editor.canRedo, false);
  assert.equal(editor.redo(), false);
  assert.equal(editor.text, "one!");
});

test("newline ends the step and history is limited", () => {
  const editor = new Editor();
  typeEach(editor, "ab\ncd");
  editor.undo();
  assert.equal(editor.text, "ab\n");
  const small = new Editor("", { maxHistory: 3 });
  for (const word of ["a", "b", "c", "d", "e"]) small.paste(word);
  let undone = 0;
  while (small.undo()) undone += 1;
  assert.equal(undone, 3);
  assert.equal(small.text, "ab");
  const big = new Editor();
  for (let i = 0; i < 120; i++) big.paste("x");
  let count = 0;
  while (big.undo()) count += 1;
  assert.equal(count, 100);
});

test("keyboard shortcuts", () => {
  const editor = new Editor();
  editor.type("abc");
  assert.equal(handleKey(editor, "Ctrl+Z"), true);
  assert.equal(editor.text, "");
  assert.equal(handleKey(editor, "ctrl+y"), true);
  assert.equal(editor.text, "abc");
  handleKey(editor, "ctrl+z");
  assert.equal(handleKey(editor, "Ctrl+Shift+Z"), true);
  assert.equal(editor.text, "abc");
});
