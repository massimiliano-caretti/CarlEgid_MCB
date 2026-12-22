import test from "node:test";
import assert from "node:assert/strict";
import { Editor } from "../src/editor.js";
import { handleKey } from "../src/keys.js";
import { wordCount } from "../src/stats.js";

test("typing and backspace", () => {
  const editor = new Editor();
  editor.type("Hello");
  editor.backspace();
  assert.equal(editor.text, "Hell");
  assert.equal(editor.cursor, 4);
});

test("keys", () => {
  const editor = new Editor("ab");
  assert.equal(handleKey(editor, "Home"), true);
  editor.type("x");
  assert.equal(editor.text, "xab");
  assert.equal(handleKey(editor, "f13"), false);
  assert.equal(wordCount(" a  b\nc "), 3);
});
