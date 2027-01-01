"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

test("Undo the turn: an engine answering with no body (204) counts zero files, no TypeError shown", async () => {
  const fake = createFakeVscode();
  fake.vscode.window.showWarningMessage = (...args) => { fake.messages.push(["warning", ...args]); return Promise.resolve(args[2]); };
  await withFakeVscode(fake.vscode, async () => {
    const { ReviewController } = require("../src/review");
    const app = {
      on() {}, conversationId: "c1", busy: false, t: (text, params) => text.replace(/\{(\w+)\}/g, (_, k) => String(params?.[k])),
      client: { has: async () => true, request: async () => null },
    };
    const review = new ReviewController(app, { setPendingHunks() {} });
    review.refresh = async () => {};
    await review.undoTurn(4);
    assert.ok(!fake.messages.some((m) => m[0] === "error"), JSON.stringify(fake.messages));
    assert.deepEqual(fake.messages.at(-1), ["info", "0 files restored"]);
    clearTimeout(review.refreshTimer);
  });
});
