import { test } from "node:test";
import assert from "node:assert/strict";
import { formatDuration, parseDuration } from "../build/src/duration.js";

test("short durations", () => {
  assert.equal(formatDuration(999), "0s");
  assert.equal(formatDuration(120_000), "2m");
  assert.equal(parseDuration("2h 3s"), 7_203_000);
});
