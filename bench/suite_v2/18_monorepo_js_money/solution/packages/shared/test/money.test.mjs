import { test } from "node:test";
import assert from "node:assert/strict";
import { formatMoney, sumCents } from "../money.js";

test("formatMoney", () => {
  assert.equal(formatMoney(123456), "1.234,56 €");
  assert.equal(formatMoney(-123456, "USD"), "-$1,234.56");
  assert.throws(() => formatMoney(1.5), TypeError);
  assert.throws(() => formatMoney(1, "GBP"), RangeError);
});

test("sumCents", () => {
  assert.equal(sumCents([100, 250]), 350);
});
