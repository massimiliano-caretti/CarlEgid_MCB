import { test } from "node:test";
import assert from "node:assert/strict";
import { Cart } from "../cart.js";
import { renderReceipt } from "../receipt.js";

test("receipt", () => {
  const cart = new Cart().add("Pane", 150, 2).add("Torta", 1800);
  assert.equal(renderReceipt(cart), "Forno Bianchi\nPane x2: 3,00 €\nTorta x1: 18,00 €\nTotale: 21,00 €");
});
