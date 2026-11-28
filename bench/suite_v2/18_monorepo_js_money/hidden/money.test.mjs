import { test } from "node:test";
import assert from "node:assert/strict";
import { formatMoney, sumCents } from "../packages/shared/money.js";

test("euro", () => {
  assert.equal(formatMoney(123456), "1.234,56 €");
  assert.equal(formatMoney(123456, "EUR"), "1.234,56 €");
  assert.equal(formatMoney(5), "0,05 €");
  assert.equal(formatMoney(0), "0,00 €");
  assert.equal(formatMoney(100000000), "1.000.000,00 €");
  assert.equal(formatMoney(-123456), "-1.234,56 €");
  assert.equal(formatMoney(99999), "999,99 €");
});

test("dollar", () => {
  assert.equal(formatMoney(123456, "USD"), "$1,234.56");
  assert.equal(formatMoney(-5, "USD"), "-$0.05");
  assert.equal(formatMoney(100000000, "USD"), "$1,000,000.00");
});

test("errors", () => {
  assert.throws(() => formatMoney(100, "GBP"), RangeError);
  assert.throws(() => formatMoney(1.5), TypeError);
  assert.equal(sumCents([1, 2, 3]), 6);
});
