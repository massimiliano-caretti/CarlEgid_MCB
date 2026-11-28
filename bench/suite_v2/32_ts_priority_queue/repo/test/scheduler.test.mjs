import { test } from "node:test";
import assert from "node:assert/strict";
import { nextTask, runOrder } from "../build/src/scheduler.js";

test("urgent tasks first", () => {
  assert.deepEqual(runOrder([{ name: "a", priority: 1 }, { name: "b", priority: 5 }, { name: "c", priority: 3 }]),
    ["b", "c", "a"]);
  assert.equal(nextTask([{ name: "x", priority: 2 }, { name: "y", priority: 9 }]), "y");
});
