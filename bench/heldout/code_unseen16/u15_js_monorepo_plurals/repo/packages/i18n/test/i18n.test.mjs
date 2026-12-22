import test from "node:test";
import assert from "node:assert/strict";
import { createTranslator } from "../index.js";

test("interpolation and missing keys", () => {
  const t = createTranslator({ hello: "Ciao {name}!" }, "it");
  assert.equal(t("hello", { name: "Ada" }), "Ciao Ada!");
  assert.equal(t("hello"), "Ciao {name}!");
  assert.equal(t("nope"), "nope");
  assert.equal(t.locale, "it");
});
