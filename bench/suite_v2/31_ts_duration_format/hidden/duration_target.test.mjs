import { test } from "node:test";
import assert from "node:assert/strict";
import { formatDuration, parseDuration } from "../build/src/duration.js";

test("hours, minutes and seconds", () => {
  assert.equal(formatDuration(3_723_000), "1h 2m 3s");
  assert.equal(formatDuration(7_200_000), "2h");
  assert.equal(formatDuration(3_660_000), "1h 1m");
  assert.equal(formatDuration(90_061_000), "25h 1m 1s");
});

test("round trip", () => {
  for (const seconds of [1, 59, 60, 61, 3599, 3600, 3601, 7322, 86_399, 90_000]) {
    assert.equal(parseDuration(formatDuration(seconds * 1000)), seconds * 1000, String(seconds));
  }
});
