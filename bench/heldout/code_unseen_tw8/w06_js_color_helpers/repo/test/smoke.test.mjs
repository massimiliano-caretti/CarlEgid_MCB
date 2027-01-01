import { test } from "node:test";
import assert from "node:assert/strict";
import { toHex } from "../src/color.js";

test("black", () => {
  assert.equal(toHex({ r: 0, g: 0, b: 0 }), "#000000");
});
