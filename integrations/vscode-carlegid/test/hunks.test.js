"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const H = require("../lib/hunks");

const ORIGINAL = "a\nb\nc\nd\ne\n";
const CURRENT = "a\nB\nc\nd\nE\nf\n";

test("hunks and ids are the ones computed by the engine (editor_review.py)", () => {
  const hunks = H.computeHunks(ORIGINAL, CURRENT);
  assert.deepEqual(hunks.map((h) => [h.id, h.old_start, h.old_lines, h.new_start, h.new_lines]),
    [["d44c367d", 2, 1, 2, 1], ["52139bae", 5, 1, 5, 2]]);
  assert.equal(H.fnv1a("hello"), "4f9f2cab");
  assert.equal(H.hunkHeader(hunks[1]), "@@ -5,1 +5,2 @@");
});

test("reverting one hunk restores exactly that part of the original", () => {
  const hunks = H.computeHunks(ORIGINAL, CURRENT);
  const reverted = H.revertHunk(ORIGINAL, CURRENT, hunks[1]);
  assert.equal(reverted, "a\nB\nc\nd\ne\n");
  const left = H.computeHunks(ORIGINAL, reverted);
  assert.equal(left.length, 1);
  assert.equal(left[0].id, hunks[0].id, "the id of the other hunk does not depend on its position");
  assert.equal(H.revertHunk(ORIGINAL, reverted, left[0]), ORIGINAL);
});

test("line endings and a missing final newline are kept byte for byte", () => {
  const original = "one\r\ntwo\r\nthree";
  const current = "one\r\nTWO\r\nthree\r\nfour";
  const hunks = H.computeHunks(original, current);
  assert.equal(H.revertHunks(original, current, hunks), original);
  assert.equal(H.applyHunks(original, hunks), current);
  for (const hunk of hunks) assert.ok(H.revertHunk(original, current, hunk).startsWith("one\r\n"));
});

test("new and deleted files", () => {
  const added = H.computeHunks(null, "x\ny\n");
  assert.deepEqual([added.length, added[0].old_lines, added[0].new_lines, added[0].new_start], [1, 0, 2, 1]);
  assert.equal(H.revertHunk(null, "x\ny\n", added[0]), "");
  const deleted = H.computeHunks("x\n", null);
  assert.deepEqual([deleted[0].old_lines, deleted[0].new_lines], [1, 0]);
  assert.equal(H.revertHunk("x\n", "", deleted[0]), "x\n");
  assert.deepEqual(H.currentRange(deleted[0]), { start: 0, end: 0, deletion: true });
});

test("a stale hunk is refused, never applied somewhere else", () => {
  const hunks = H.computeHunks(ORIGINAL, CURRENT);
  assert.throws(() => H.revertHunk(ORIGINAL, "a\nchanged\nc\nd\nE\nf\n", hunks[0]), (error) => error.code === "stale");
  assert.throws(() => H.revertHunk("other\n", CURRENT, hunks[0]), H.StaleHunkError);
});

test("random edits: apply(original, hunks) == current and reverting every hunk gives the original", () => {
  let seed = 7;
  const random = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const make = () => Array.from({ length: Math.floor(random() * 14) }, () => "abcx"[Math.floor(random() * 4)]
    + (random() < 0.1 ? "\r\n" : "\n")).join("") + (random() < 0.3 ? "tail" : "");
  for (let round = 0; round < 1500; round += 1) {
    const a = make();
    const b = make();
    const hunks = H.computeHunks(a, b);
    assert.equal(H.applyHunks(a, hunks), b);
    assert.equal(H.revertHunks(a, b, hunks), a);
    for (const hunk of hunks) H.revertHunk(a, b, hunk);            // each one alone applies cleanly
  }
});

test("a huge rewrite becomes one bounded replace hunk", () => {
  const a = Array.from({ length: 3000 }, (_, i) => `old ${i}\n`).join("");
  const b = Array.from({ length: 3000 }, (_, i) => `new ${i}\n`).join("");
  const hunks = H.computeHunks(`head\n${a}tail\n`, `head\n${b}tail\n`);
  assert.equal(hunks.length, 1);
  assert.deepEqual([hunks[0].old_start, hunks[0].old_lines, hunks[0].new_lines], [2, 3000, 3000]);
});

test("summaries and previews", () => {
  const hunks = H.computeHunks(ORIGINAL, CURRENT);
  hunks[0].status = "accepted";
  assert.deepEqual(H.summarize(hunks), { added: 3, removed: 2, pending: 1 });
  assert.equal(H.hunkPreview(hunks[1]), "+ E");
});
