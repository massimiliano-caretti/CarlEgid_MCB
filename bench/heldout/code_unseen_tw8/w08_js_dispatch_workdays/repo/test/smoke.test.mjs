import { test } from "node:test";
import assert from "node:assert/strict";
import { isWorkingDay } from "../src/workdays.js";

test("a Wednesday is a working day", () => {
  assert.equal(isWorkingDay("2026-09-16"), true);
});
