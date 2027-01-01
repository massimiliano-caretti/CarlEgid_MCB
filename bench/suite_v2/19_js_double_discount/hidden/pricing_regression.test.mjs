import { test } from "node:test";
import assert from "node:assert/strict";
import { applyDiscount, discountFor, shippingFor } from "../src/pricing.js";
import { Cart } from "../src/cart.js";
import { checkoutTotal } from "../src/checkout.js";

test("pricing unchanged", () => {
  assert.equal(applyDiscount(5000, "SAVE10"), 4500);
  assert.equal(discountFor(9999, "SAVE20"), 0);
  assert.equal(shippingFor(6000, null), 0);
  assert.throws(() => checkoutTotal(new Cart("BOGUS").add("x", 100)));
});

test("no code", () => {
  assert.deepEqual(checkoutTotal(new Cart().add("x", 1000, 3)), { subtotal: 3000, discount: 0, shipping: 590, total: 3590 });
});
