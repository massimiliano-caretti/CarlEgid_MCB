import { test } from "node:test";
import assert from "node:assert/strict";
import { Cart } from "../src/cart.js";
import { checkoutTotal } from "../src/checkout.js";

test("SAVE10 once", () => {
  const cart = new Cart("SAVE10").add("bread", 2500, 2);
  assert.equal(cart.subtotalCents(), 5000);
  assert.deepEqual(checkoutTotal(cart), { subtotal: 5000, discount: 500, shipping: 590, total: 5090 });
});

test("FREESHIP has no percentage", () => {
  const cart = new Cart("FREESHIP").add("cake", 3000);
  assert.deepEqual(checkoutTotal(cart), { subtotal: 3000, discount: 0, shipping: 0, total: 3000 });
});

test("SAVE20 minimum on the whole cart", () => {
  const cart = new Cart("SAVE20").add("a", 6000).add("b", 6000);
  assert.deepEqual(checkoutTotal(cart), { subtotal: 12000, discount: 2400, shipping: 0, total: 9600 });
});

test("rounding happens once on the subtotal", () => {
  const cart = new Cart("SAVE10").add("a", 5).add("b", 5).add("c", 5);
  assert.equal(checkoutTotal(cart).discount, 2);
  assert.equal(checkoutTotal(cart).total, 15 - 2 + 590);
});
