import { test } from "node:test";
import assert from "node:assert/strict";
import { Emitter } from "../src/emitter.js";
import { Store } from "../src/store.js";

test("emit and errors unchanged", () => {
  const e = new Emitter();
  assert.equal(e.emit("none"), false);
  assert.throws(() => e.on("x", 42), TypeError);
  const args = [];
  e.on("x", (...a) => args.push(a));
  assert.equal(e.emit("x", 1, 2), true);
  assert.deepEqual(args, [[1, 2]]);
});

test("store unchanged", () => {
  const store = new Store({ a: 1 });
  assert.equal(store.get("a"), 1);
  assert.equal(store.set("a", NaN), true);
  assert.equal(store.set("a", NaN), false);
});
