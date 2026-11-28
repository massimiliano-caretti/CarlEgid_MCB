import { test } from "node:test";
import assert from "node:assert/strict";
import { Emitter } from "../src/emitter.js";
import { Store } from "../src/store.js";

test("once", () => {
  const e = new Emitter();
  let calls = 0;
  e.once("x", () => calls++);
  e.emit("x");
  e.emit("x");
  assert.equal(calls, 1);
  assert.equal(e.listenerCount("x"), 0);
});

test("off and unsubscribe", () => {
  const e = new Emitter();
  const seen = [];
  const a = (v) => seen.push(`a${v}`);
  const b = (v) => seen.push(`b${v}`);
  const unsubscribeA = e.on("x", a);
  e.on("x", b);
  e.emit("x", 1);
  unsubscribeA();
  e.emit("x", 2);
  e.off("x", b);
  e.emit("x", 3);
  assert.deepEqual(seen, ["a1", "b1", "b2"]);
  e.off("x", b);
  e.off("nothing", a);
  assert.equal(typeof unsubscribeA, "function");
});

test("off removes a once listener by its original function", () => {
  const e = new Emitter();
  let calls = 0;
  const fn = () => calls++;
  e.once("x", fn);
  e.off("x", fn);
  e.emit("x");
  assert.equal(calls, 0);
  const unsubscribe = e.once("y", fn);
  unsubscribe();
  e.emit("y");
  assert.equal(calls, 0);
});

test("changes during emit do not affect it", () => {
  const e = new Emitter();
  const seen = [];
  const late = () => seen.push("late");
  const second = () => seen.push("second");
  e.on("x", () => {
    seen.push("first");
    e.on("x", late);
    e.off("x", second);
  });
  e.on("x", second);
  e.emit("x");
  assert.deepEqual(seen, ["first", "second"]);
  e.emit("x");
  assert.deepEqual(seen, ["first", "second", "first", "late"]);
});

test("store unsubscribe", () => {
  const store = new Store({ n: 0 });
  const seen = [];
  const unsubscribe = store.subscribe((c) => seen.push(c.value));
  store.set("n", 1);
  unsubscribe();
  store.set("n", 2);
  assert.deepEqual(seen, [1]);
});
