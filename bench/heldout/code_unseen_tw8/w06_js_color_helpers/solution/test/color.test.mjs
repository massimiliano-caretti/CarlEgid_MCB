import { test } from "node:test";
import assert from "node:assert/strict";
import { contrast, mix, parseHex, readableText, toHex, toHsl } from "../src/color.js";

test("parseHex: long, short, case, optional hash", () => {
  assert.deepEqual(parseHex("#1e90ff"), { r: 30, g: 144, b: 255 });
  assert.deepEqual(parseHex("1E90FF"), { r: 30, g: 144, b: 255 });
  assert.deepEqual(parseHex(" #f80 "), { r: 255, g: 136, b: 0 });
  for (const bad of ["#12345", "#ggg", "", "#1234567", "rgb(1,2,3)"]) {
    assert.throws(() => parseHex(bad), TypeError);
  }
});

test("toHex: padding, rounding, clamping", () => {
  assert.equal(toHex({ r: 1, g: 2, b: 3 }), "#010203");
  assert.equal(toHex({ r: 30, g: 144, b: 255 }), "#1e90ff");
  assert.equal(toHex({ r: 300, g: -4, b: 127.6 }), "#ff0080");
  assert.equal(toHex({ r: 10.4, g: 10.5, b: 0 }), "#0a0b00");
});

test("mix", () => {
  const red = { r: 255, g: 0, b: 0 }, blue = { r: 0, g: 0, b: 255 };
  assert.deepEqual(mix(red, blue), { r: 128, g: 0, b: 128 });
  assert.deepEqual(mix(red, blue, 0.25), { r: 191, g: 0, b: 64 });
  assert.deepEqual(mix(red, blue, 0), red);
  assert.deepEqual(mix(red, blue, 1), blue);
  assert.throws(() => mix(red, blue, 1.2), RangeError);
  assert.throws(() => mix(red, blue, -0.1), RangeError);
});

test("toHsl", () => {
  assert.deepEqual(toHsl({ r: 255, g: 0, b: 0 }), { h: 0, s: 100, l: 50 });
  assert.deepEqual(toHsl({ r: 255, g: 0, b: 128 }), { h: 330, s: 100, l: 50 });
  assert.deepEqual(toHsl({ r: 0, g: 128, b: 0 }), { h: 120, s: 100, l: 25 });
  assert.deepEqual(toHsl({ r: 128, g: 128, b: 128 }), { h: 0, s: 0, l: 50 });
});

test("contrast and readable text", () => {
  const black = { r: 0, g: 0, b: 0 }, white = { r: 255, g: 255, b: 255 };
  assert.equal(contrast(white, black), 21);
  assert.equal(contrast(black, white), 21);
  assert.equal(contrast({ r: 0, g: 255, b: 0 }, black), 15.3);
  assert.equal(readableText(parseHex("#ffff00")), "#000000");
  assert.equal(readableText(parseHex("#000080")), "#ffffff");
  assert.equal(readableText(parseHex("#00aa00")), "#000000");
});
