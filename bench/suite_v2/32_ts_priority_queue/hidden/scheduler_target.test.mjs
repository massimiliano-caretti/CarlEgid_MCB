import { test } from "node:test";
import assert from "node:assert/strict";
import { PriorityQueue } from "../build/src/queue.js";
import { nextTask, runOrder } from "../build/src/scheduler.js";

test("equal priorities run in submission order", () => {
  assert.deepEqual(runOrder([{ name: "a" }, { name: "b" }, { name: "c", priority: 2 }, { name: "d" }]),
    ["c", "a", "b", "d"]);
  assert.equal(nextTask([{ name: "first" }, { name: "second" }]), "first");
});

test("empty queue", () => {
  assert.equal(nextTask([]), undefined);
  const queue = new PriorityQueue();
  assert.equal(queue.peek(), undefined);
  assert.equal(queue.pop(), undefined);
});
