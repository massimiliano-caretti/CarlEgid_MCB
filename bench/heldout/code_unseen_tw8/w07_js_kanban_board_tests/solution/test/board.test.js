"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { Board, BoardError, WipLimitReached } = require("../lib/board");

function setup() {
  let now = new Date("2026-04-07T09:00:00Z");
  const clock = () => new Date(now);
  const advance = (minutes) => { now = new Date(now.getTime() + minutes * 60000); };
  const board = new Board([{ name: "backlog", limit: 1 }, { name: "doing", limit: 2 }, { name: "review", limit: 1 },
    { name: "done", limit: 1 }], clock);
  return { board, advance };
}

test("cards: ids, titles, backlog", () => {
  const { board } = setup();
  const first = board.add("  Fix login timeout ");
  const second = board.add("Update docs");
  assert.equal(first.id, "T-1");
  assert.equal(second.id, "T-2");
  assert.equal(first.title, "Fix login timeout");
  assert.equal(first.column, "backlog");
  assert.throws(() => board.add("   "), TypeError);
  assert.throws(() => board.add(""), TypeError);
  assert.throws(() => new Board([{ name: "a" }, { name: "b" }]), BoardError);
});

test("WIP limits; never on the first and last column", () => {
  const { board } = setup();
  const [a, b, c, d] = ["a", "b", "c", "d"].map((t) => board.add(t));
  board.move(a.id, "doing");
  board.move(b.id, "doing");
  assert.throws(() => board.move(c.id, "doing"), WipLimitReached);
  board.move(a.id, "done");
  board.move(b.id, "done");
  assert.deepEqual(board.summary().map((s) => [s.column, s.cards, s.limit]),
    [["backlog", 2, null], ["doing", 0, 2], ["review", 0, 1], ["done", 2, null]]);
  board.move(c.id, "doing");
  board.move(d.id, "doing");
});

test("errors: unknown card or column, same column, blocked", () => {
  const { board } = setup();
  const card = board.add("task");
  assert.throws(() => board.move("T-9", "doing"), BoardError);
  assert.throws(() => board.move(card.id, "nowhere"), BoardError);
  assert.throws(() => board.move(card.id, "backlog"), BoardError);
  assert.throws(() => board.block(card.id, ""), BoardError);
  board.block(card.id, "waiting for the API key");
  assert.equal(card.blocked, true);
  assert.throws(() => board.move(card.id, "doing"), /blocked/);
  board.unblock(card.id);
  assert.equal(card.blocked, false);
  assert.equal(board.move(card.id, "doing").column, "doing");
});

test("start, done, reopen and cycle time", () => {
  const { board, advance } = setup();
  const card = board.add("task");
  board.move(card.id, "doing");
  const started = card.startedAt.getTime();
  advance(30);
  board.move(card.id, "backlog");
  advance(30);
  board.move(card.id, "doing");
  assert.equal(card.startedAt.getTime(), started);
  advance(120);
  board.move(card.id, "done");
  assert.equal(board.cycleHours(card.id), 3);
  board.move(card.id, "review");
  assert.equal(card.doneAt, null);
  assert.equal(board.cycleHours(card.id), null);
  advance(30);
  board.move(card.id, "done");
  assert.equal(board.cycleHours(card.id), 3);                              // 3 h 30 min, rounded down
  assert.deepEqual(card.moves.map((m) => `${m.from}>${m.to}`),
    ["backlog>doing", "doing>backlog", "backlog>doing", "doing>done", "done>review", "review>done"]);
});
