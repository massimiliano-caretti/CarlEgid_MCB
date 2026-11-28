import { test } from "node:test";
import assert from "node:assert/strict";
import { Store } from "../src/store.js";

test("change events", () => {
  const store = new Store({ count: 0 });
  const seen = [];
  store.subscribe((change) => seen.push(change));
  assert.equal(store.set("count", 1), true);
  assert.equal(store.set("count", 1), false);
  assert.deepEqual(seen, [{ key: "count", value: 1, previous: 0 }]);
});
