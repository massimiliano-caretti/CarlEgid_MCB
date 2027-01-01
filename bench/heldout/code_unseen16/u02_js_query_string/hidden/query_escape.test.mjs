import test from "node:test";
import assert from "node:assert/strict";
import { buildQuery, parseQuery } from "../src/query.js";
import { searchLink } from "../src/links.js";

test("zero, false and empty string are kept", () => {
  assert.equal(buildQuery({ minPrice: 0, inStock: false, q: "" }), "minPrice=0&inStock=false&q=");
  assert.equal(searchLink({ minPrice: 0 }), "https://shop.example.com/search?minPrice=0");
});

test("keys and values are escaped", () => {
  assert.equal(buildQuery({ q: "fish & chips" }), "q=fish%20%26%20chips");
  assert.equal(buildQuery({ "a=b": "c/d?e" }), "a%3Db=c%2Fd%3Fe");
  assert.equal(buildQuery({ tag: ["50%", "x+y"] }), "tag=50%25&tag=x%2By");
});

test("round trip gives strings back", () => {
  const params = { q: "tè & pasticcini", minPrice: 0, inStock: false, tag: ["a b", "c&d"], note: "=?" };
  assert.deepEqual(parseQuery(buildQuery(params)),
    { q: "tè & pasticcini", minPrice: "0", inStock: "false", tag: ["a b", "c&d"], note: "=?" });
});
