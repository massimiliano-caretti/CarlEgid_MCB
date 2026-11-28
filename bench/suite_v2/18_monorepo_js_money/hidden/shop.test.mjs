import { test } from "node:test";
import assert from "node:assert/strict";
import { Cart } from "../packages/shop/cart.js";
import { renderReceipt } from "../packages/shop/receipt.js";

test("receipt in euro", () => {
  const cart = new Cart().add("Pane", 150, 2).add("Torta nuziale", 125000);
  assert.equal(renderReceipt(cart), "Forno Bianchi\nPane x2: 3,00 €\nTorta nuziale x1: 1.250,00 €\nTotale: 1.253,00 €");
  assert.equal(renderReceipt(new Cart(), { title: "X" }), "X\nTotale: 0,00 €");
});

test("cart rules unchanged", () => {
  assert.throws(() => new Cart().add("x", 1, 0), RangeError);
  assert.equal(new Cart().add("a", 10, 3).totalCents(), 30);
});
