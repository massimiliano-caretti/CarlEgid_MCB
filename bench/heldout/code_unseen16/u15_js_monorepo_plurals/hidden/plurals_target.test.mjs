import test from "node:test";
import assert from "node:assert/strict";
import { createTranslator } from "../packages/i18n/index.js";
import { cartSummary, unreadBadge } from "../packages/app/src/texts.js";

const ITEMS = { "=0": "vuoto", one: "{count} articolo", other: "{count} articoli" };

test("plural category by locale", () => {
  const it = createTranslator({ items: ITEMS }, "it");
  assert.equal(it("items", { count: 0 }), "vuoto");
  assert.equal(it("items", { count: 1 }), "1 articolo");
  assert.equal(it("items", { count: 2 }), "2 articoli");
  assert.equal(it("items", { count: 12345 }), "12.345 articoli");
  const en = createTranslator({ files: { one: "{count} file in {dir}", other: "{count} files in {dir}" } }, "en");
  assert.equal(en("files", { count: 1, dir: "/tmp" }), "1 file in /tmp");
  assert.equal(en("files", { count: 0, dir: "/tmp" }), "0 files in /tmp");
  assert.equal(en("files", { count: 12345, dir: "x" }), "12,345 files in x");
});

test("exact forms and fallback to other", () => {
  const en = createTranslator({ seats: { "=1": "last seat!", "=2": "two left", other: "{count} left" },
                                odd: { few: "few", other: "{count} things" } }, "en");
  assert.equal(en("seats", { count: 1 }), "last seat!");
  assert.equal(en("seats", { count: 2 }), "two left");
  assert.equal(en("seats", { count: 7 }), "7 left");
  assert.equal(en("odd", { count: 1 }), "1 things");
});

test("count is formatted in plain messages too", () => {
  const it = createTranslator({ n: "Hai {count} punti e {other} bonus" }, "it");
  assert.equal(it("n", { count: 2500000, other: 1000000 }), "Hai 2.500.000 punti e 1000000 bonus");
});

test("app texts in both languages", () => {
  assert.equal(cartSummary([]), "Il carrello è vuoto");
  assert.equal(cartSummary([{ quantity: 1, priceCents: 999 }]), "1 articolo");
  assert.equal(cartSummary([{ quantity: 1, priceCents: 1 }, { quantity: 2, priceCents: 1 }]), "3 articoli");
  assert.equal(cartSummary([{ quantity: 1, priceCents: 1 }], "en"), "1 item");
  assert.equal(unreadBadge(0), "No new messages");
  assert.equal(unreadBadge(1), "1 new message");
  assert.equal(unreadBadge(5), "5 new messages");
  assert.equal(unreadBadge(1, "it"), "1 nuovo messaggio");
});
