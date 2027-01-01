import test from "node:test";
import assert from "node:assert/strict";
import { cartSummary, greeting } from "../src/texts.js";

test("greeting and plural cart", () => {
  assert.equal(greeting("Ada"), "Benvenuto, Ada");
  assert.equal(greeting("Ada", "en"), "Welcome, Ada");
  assert.equal(cartSummary([{ quantity: 2, priceCents: 100 }, { quantity: 1, priceCents: 50 }]), "3 articoli");
});
