"use strict";
// A message written while a turn is past its last safe point (engine answers queued: false) is sent as a new
// turn once the current one ends, instead of being lost.

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

test("an interjection refused by the engine becomes a new turn after the current one", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const app = new CarlEgidApp(context);
    let finish;
    const running = { promise: new Promise((resolve) => { finish = resolve; }), controller: new AbortController() };
    running.promise.then(() => { app.turn = null; });
    app.turn = running;
    app.client.request = async () => ({ queued: false });
    const started = [];
    app.runTurn = async (text) => { started.push(text); };
    const users = [];
    app.on("user", (message) => users.push(message));
    const pending = app.interject("one more thing");
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.deepEqual(started, []);                     // still waiting for the running turn
    finish();
    await pending;
    assert.deepEqual(started, ["one more thing"]);
    assert.equal(users.length, 1);
    assert.ok(!users[0].interjection);                // shown once, as a normal message
  });
});

test("an accepted interjection is shown as such and starts nothing", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const app = new CarlEgidApp(context);
    app.turn = { promise: new Promise(() => {}), controller: new AbortController() };
    app.client.request = async () => ({ queued: true });
    let started = 0;
    app.runTurn = async () => { started += 1; };
    const users = [];
    app.on("user", (message) => users.push(message));
    await app.interject("also check the tests");
    assert.equal(started, 0);
    assert.equal(users.length, 1);
    assert.ok(users[0].interjection);
  });
});
