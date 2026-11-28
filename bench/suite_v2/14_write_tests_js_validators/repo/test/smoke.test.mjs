import { test } from "node:test";
import assert from "node:assert/strict";
import { validateEmail } from "../src/validate.js";

test("a valid email", () => {
  assert.deepEqual(validateEmail("anna@example.com"), []);
});
