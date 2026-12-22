"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { Board } = require("../lib/board");

test("a new card lands in the backlog", () => {
  const board = new Board([{ name: "backlog" }, { name: "doing", limit: 2 }, { name: "done" }]);
  assert.equal(board.add("Write release notes").column, "backlog");
});
