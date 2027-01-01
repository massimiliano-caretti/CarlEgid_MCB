import test from "node:test";
import assert from "node:assert/strict";
import { buildQuery, parseQuery } from "../src/query.js";
import { searchLink, productLink } from "../src/links.js";

test("plain values and arrays", () => {
  assert.equal(buildQuery({ q: "boots", tag: ["red", "wool"], page: 2 }), "q=boots&tag=red&tag=wool&page=2");
  assert.deepEqual(parseQuery("?q=boots&tag=red&tag=wool"), { q: "boots", tag: ["red", "wool"] });
});

test("links", () => {
  assert.equal(searchLink({ q: "hat" }), "https://shop.example.com/search?q=hat");
  assert.equal(searchLink(), "https://shop.example.com/search");
  assert.equal(productLink("A12", { name: "Caffè Crème" }), "https://shop.example.com/p/A12/caffe-creme");
});
