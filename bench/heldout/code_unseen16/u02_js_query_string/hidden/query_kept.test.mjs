import test from "node:test";
import assert from "node:assert/strict";
import { buildQuery, parseQuery } from "../src/query.js";
import { productLink, searchLink } from "../src/links.js";

test("null and undefined are left out, order kept", () => {
  assert.equal(buildQuery({ b: 1, a: null, c: undefined, d: "x" }), "b=1&d=x");
  assert.equal(buildQuery({}), "");
  assert.equal(buildQuery({ a: null }), "");
});

test("arrays repeat the key", () => {
  assert.equal(buildQuery({ size: [38, 39], color: "blue" }), "size=38&size=39&color=blue");
});

test("links unchanged for plain values", () => {
  assert.equal(searchLink({ q: "hat", page: 3 }), "https://shop.example.com/search?q=hat&page=3");
  assert.equal(productLink("Z9"), "https://shop.example.com/p/Z9");
  assert.equal(productLink("Z9", { ref: "mail" }), "https://shop.example.com/p/Z9?ref=mail");
  assert.deepEqual(parseQuery(""), {});
  assert.deepEqual(parseQuery("flag"), { flag: "" });
});
