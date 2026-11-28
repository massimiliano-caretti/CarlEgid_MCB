import { test } from "node:test";
import assert from "node:assert/strict";
import { formatDuration, parseDuration } from "../build/src/duration.js";

test("seconds and minutes", () => {
  assert.equal(formatDuration(0), "0s");
  assert.equal(formatDuration(65_000), "1m 5s");
  assert.equal(formatDuration(59_999), "59s");
});

test("parse", () => {
  assert.equal(parseDuration("1m 5s"), 65_000);
  assert.throws(() => parseDuration("soon"), SyntaxError);
  assert.throws(() => formatDuration(-1), RangeError);
});
