"use strict";
// D11: "Approve and run" and Testing "Run with CarlEgid" during a running turn are QUEUED and sent as a new turn
// when the current one ends (never an interjection); a plain message still interjects as before.

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

/** An app with a running turn that ends when finish() is called; requests and started turns recorded. */
function busyApp(CarlEgidApp, CHAT_KEY, context) {
  const app = new CarlEgidApp(context);
  let finish;
  const running = { promise: new Promise((resolve) => { finish = resolve; }), controller: new AbortController() };
  running.promise.then(() => { app.turn = null; });
  app.turn = running;
  const requests = [];
  app.client.request = async (path, options = {}) => { requests.push({ path, body: options.body }); return { queued: true, status: "approved" }; };
  const started = [];
  app.runTurn = async (text, options) => { started.push({ text, planApproved: Boolean(options.planApproved) }); };
  const users = [];
  app.on("user", (message) => users.push(message));
  const events = [];
  app.on("event", (event) => events.push(event));
  return { app, finish: () => finish(), requests, started, users, events };
}

test("a queued send waits for the running turn and becomes a new turn (no interjection)", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const s = busyApp(CarlEgidApp, CHAT_KEY, context);
    let onStart = 0;
    const pending = s.app.send("1. do it", { planApproved: true, queue: true, onStart: () => { onStart += 1; } });
    await tick();
    assert.deepEqual(s.started, []);                                   // still waiting
    assert.ok(!s.requests.some((r) => r.path.endsWith("/interject")), "never an interjection");
    assert.ok(s.events.some((e) => e.type === "status" && /Queued/.test(e.text)));
    s.finish();
    await pending;
    assert.deepEqual(s.started, [{ text: "1. do it", planApproved: true }]);
    assert.equal(onStart, 1);
    assert.equal(s.users.length, 1);
    assert.ok(!s.users[0].interjection);
  });
});

test("a queued send cancelled while waiting never starts", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const s = busyApp(CarlEgidApp, CHAT_KEY, context);
    let cancelled = false;
    const pending = s.app.send("run the tests", { queue: true, cancelled: () => cancelled });
    await tick();
    cancelled = true;
    s.finish();
    await pending;
    assert.deepEqual(s.started, []);
    assert.equal(s.users.length, 0);
  });
});

test("a plain message during a turn still interjects (unchanged)", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const s = busyApp(CarlEgidApp, CHAT_KEY, context);
    await s.app.send("also check the tests");
    assert.ok(s.requests.some((r) => r.path === "/api/chat/c1/interject"));
    assert.deepEqual(s.started, []);
    assert.ok(s.users[0].interjection);
  });
});

test("Approve and run during a turn is queued as a new plan-approved turn", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const s = busyApp(CarlEgidApp, CHAT_KEY, context);
    const panel = new ChatPanel(s.app, {});
    s.app.client.request = async (path, options = {}) => {
      s.requests.push({ path, body: options.body });
      return { id: "p1", message_id: "m1", text: "1. a", status: "approved" };
    };
    await panel.onMessage({ type: "plan", action: "approve", message: "m1", attachment: "p1", text: "1. a" });
    await tick();
    assert.ok(!s.requests.some((r) => r.path.endsWith("/interject")));
    assert.deepEqual(s.started, []);
    s.finish();
    while (!s.started.length) await tick();
    assert.deepEqual(s.started, [{ text: "1. a", planApproved: true }]);
  });
});

test("Run with CarlEgid during a turn is queued; cancelling it does not stop the other turn", async () => {
  const fake = createFakeVscode();
  fake.vscode.TestMessage = class { constructor(message) { this.message = message; } };
  const makeCollection = () => {
    const map = new Map();
    return { add: (item) => map.set(item.id, item), forEach: (fn) => map.forEach((item) => fn(item)),
      replace: (items) => { map.clear(); items.forEach((item) => map.set(item.id, item)); } };
  };
  fake.vscode.tests = { createTestController: () => ({ items: makeCollection(), createRunProfile() {},
    createTestItem: (id, label, uri) => ({ id, label, uri, children: makeCollection() }),
    createTestRun: () => ({ enqueued() {}, passed() {}, failed() {}, errored() {}, skipped() {}, end() {} }), dispose() {} }) };
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp, CHAT_KEY } = require("../src/app");
    const { TestingController } = require("../src/testing");
    const context = fakeContext();
    await context.workspaceState.update(CHAT_KEY, "c1");
    const s = busyApp(CarlEgidApp, CHAT_KEY, context);
    const testing = new TestingController(s.app, () => {});
    testing.feed = async () => ({ tests: [] });
    let stops = 0;
    s.app.stop = async () => { stops += 1; };
    let cancel;
    const token = { isCancellationRequested: false,
      onCancellationRequested: (fn) => { cancel = () => { token.isCancellationRequested = true; fn(); }; } };
    const pending = testing.runWithCarlEgid({ include: [] }, token);
    await tick();
    assert.ok(!s.requests.some((r) => r.path.endsWith("/interject")));
    cancel();                                                          // while queued: dropped, the running turn goes on
    assert.equal(stops, 0);
    s.finish();
    await pending;
    assert.deepEqual(s.started, []);

    // Not cancelled: it runs as its own turn after the current one
    const again = busyApp(CarlEgidApp, CHAT_KEY, context);
    const testing2 = new TestingController(again.app, () => {});
    testing2.feed = async () => ({ tests: [] });
    const quiet = { isCancellationRequested: false, onCancellationRequested() {} };
    const second = testing2.runWithCarlEgid({ include: [] }, quiet);
    await tick();
    assert.deepEqual(again.started, []);
    again.finish();
    await second;
    assert.equal(again.started.length, 1);
    assert.ok(!again.users[0].interjection);
  });
});
