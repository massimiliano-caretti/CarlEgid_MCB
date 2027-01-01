import { test } from "node:test";
import assert from "node:assert/strict";
import { discountFor, shippingFor } from "../src/pricing.js";

test("discountFor", () => {
  assert.equal(discountFor(5000, "SAVE10"), 500);
  assert.equal(discountFor(5000, "SAVE20"), 0);
  assert.equal(discountFor(5000, "FREESHIP"), 0);
  assert.throws(() => discountFor(5000, "NOPE"));
});

test("shipping", () => {
  assert.equal(shippingFor(5000, null), 590);
  assert.equal(shippingFor(5000, "FREESHIP"), 0);
});
