import { test } from "node:test";
import assert from "node:assert/strict";
import { runOrder } from "../build/src/scheduler.js";

test("distinct priorities", () => {
  assert.deepEqual(runOrder([{ name: "low", priority: -1 }, { name: "high", priority: 10 }]), ["high", "low"]);
  assert.deepEqual(runOrder([]), []);
});
