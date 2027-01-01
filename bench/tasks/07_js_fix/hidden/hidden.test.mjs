import { test } from "node:test";
import assert from "node:assert/strict";
import { capitalizeWords, countWords } from "../textutils.js";

test("capitalize", () => {
  assert.equal(capitalizeWords("ciao mondo"), "Ciao Mondo");
  assert.equal(capitalizeWords("due  spazi"), "Due  Spazi");
  assert.equal(capitalizeWords("èra già"), "Èra Già");
  assert.equal(capitalizeWords(""), "");
});

test("countWords unchanged", () => {
  assert.equal(countWords(" a  b c "), 3);
});
