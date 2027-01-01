import test from "node:test";
import assert from "node:assert/strict";
import { createTranslator } from "../packages/i18n/index.js";
import { cartTotal, greeting } from "../packages/app/src/texts.js";

test("plain messages unchanged", () => {
  const t = createTranslator({ a: "{x} and {y}", b: "no vars", c: "{n} / {n}" }, "en");
  assert.equal(t("a", { x: 1, y: "two" }), "1 and two");
  assert.equal(t("a", { x: 1 }), "1 and {y}");
  assert.equal(t("b", { x: 1 }), "no vars");
  assert.equal(t("c", { n: 12345 }), "12345 / 12345");
  assert.equal(t("missing.key", { count: 3 }), "missing.key");
  assert.equal(createTranslator({}).locale, "en");
});

test("other app texts unchanged", () => {
  assert.equal(greeting("Lia", "it"), "Benvenuto, Lia");
  assert.equal(cartTotal([{ quantity: 2, priceCents: 1250 }], "en"), "Total: €25.00");
  assert.equal(cartTotal([{ quantity: 2, priceCents: 1250 }], "it"), "Totale: 25,00\u00a0€");
});
