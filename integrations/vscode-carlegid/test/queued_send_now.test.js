"use strict";
// The owner, 2026-11-21: like the browser chat, a message written while CarlEgid works can be sent with priority.
// It waits in the engine's queue with "send now" (the bolt) and a bin next to it: both take it back (POST
// /api/chat/{id}/interject/withdraw, the browser's endpoint); "send now" then stops the answer in progress and sends
// it as the next turn at once. Once a safe point read it (user_interjection) the actions go.

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");
const { loadWebview } = require("./support_webview");

/** An app with a running turn (finished by finish()); requests answered by `reply(path)`, users and turns recorded. */
async function busyApp(reply) {
  const { CarlEgidApp, CHAT_KEY } = require("../src/app");
  const context = fakeContext();
  await context.workspaceState.update(CHAT_KEY, "c1");
  const app = new CarlEgidApp(context);
  let finish;
  app.turn = { promise: new Promise((resolve) => { finish = resolve; }), controller: new AbortController() };
  app.turn.promise.then(() => { app.turn = null; });
  const requests = [], users = [], events = [], started = [];
  app.client.request = async (path, options = {}) => { requests.push({ path, body: options.body }); return reply(path); };
  app.runTurn = async (text) => { started.push(text); };
  app.on("user", (message) => users.push(message));
  app.on("event", (event) => events.push(event));
  return { app, requests, users, events, started, finish: () => finish() };
}

test("a queued message carries its id; read by the turn, it has no actions any more", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const s = await busyApp(() => ({ queued: true }));
    await s.app.send("also check the tests");
    assert.equal(s.users.length, 1);
    assert.ok(s.users[0].interjection);
    const id = s.users[0].queuedId;
    assert.ok(id, "the webview can offer send now / the bin");
    s.app.handleEvent({ type: "user_interjection", message: { content: "also check the tests" } });
    assert.equal(s.events.at(-1).queued_id, id);
    assert.equal(await s.app.withdrawInterjection(id), null, "read: nothing to take back");
    assert.ok(!s.requests.some((r) => r.path.endsWith("/withdraw")));
  });
});

test("a message from another chat read by the turn leaves the queued ones alone", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const s = await busyApp(() => ({ queued: true }));
    await s.app.send("later");
    s.app.handleEvent({ type: "user_interjection", message: { content: "x", attachments: [{ kind: "chat_message" }] } });
    assert.equal(s.events.at(-1).queued_id, undefined);
    assert.equal(s.app.pendingInterjections.length, 1);
  });
});

test("a refused interjection (queued: false) offers no actions", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const s = await busyApp(() => ({ queued: false }));
    const pending = s.app.send("one more thing");
    s.finish();
    await pending;
    assert.ok(s.users.every((user) => !user.queuedId));
    assert.deepEqual(s.app.pendingInterjections, []);
  });
});

/** A panel over a busy app; `withdrawn`: the engine's answer to the withdraw request. */
async function panelRun(action, withdrawn) {
  const s = await busyApp((path) => (path.endsWith("/withdraw") ? { withdrawn } : { queued: true }));
  const { ChatPanel } = require("../src/chat_panel");
  const panel = new ChatPanel(s.app, {});
  const posted = [];
  panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
  panel.ready = true;
  let stops = 0;
  s.app.stop = async () => { stops += 1; s.finish(); };
  await s.app.send("do this first");
  const id = s.users[0].queuedId;
  await panel.onMessage({ type: "queuedMessage", action, id });
  return { ...s, posted, stops, id };
}

test("send now: taken back, the answer in progress is stopped, then it is the next turn", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const r = await panelRun("sendNow", true);
    const withdraw = r.requests.find((q) => q.path === "/api/chat/c1/interject/withdraw");
    assert.deepEqual(withdraw.body, { message: "do this first", attachment_ids: [] });
    assert.ok(r.posted.some((m) => m.type === "queuedState" && m.id === r.id && m.state === "withdrawn"));
    assert.equal(r.stops, 1);
    assert.deepEqual(r.started, ["do this first"]);
    assert.ok(!r.users.at(-1).interjection, "sent as a normal message");
  });
});

test("the bin: taken back, nothing stopped or sent", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const r = await panelRun("withdraw", true);
    assert.ok(r.posted.some((m) => m.type === "queuedState" && m.state === "withdrawn"));
    assert.ok(r.posted.some((m) => m.type === "notice" && m.text === "Queued message deleted"));
    assert.equal(r.stops, 0);
    assert.deepEqual(r.started, []);
  });
});

test("send now on a message already read: a notice, the answer goes on", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const r = await panelRun("sendNow", false);
    assert.ok(r.posted.some((m) => m.type === "queuedState" && m.state === "read"));
    assert.ok(r.posted.some((m) => m.type === "notice" && /Already read/.test(m.text)));
    assert.equal(r.stops, 0);
    assert.deepEqual(r.started, []);
  });
});

test("webview: the bolt and the bin of a queued message, labelled; taken back it goes, read its actions go", () => {
  const chat = loadWebview();
  chat.post({ type: "user", text: "first", interjection: true, queuedId: "q1" });
  chat.post({ type: "user", text: "second", interjection: true, queuedId: "q2" });
  const bubbles = () => chat.log.querySelectorAll("message");
  const [first] = bubbles();
  const buttons = first.querySelector("queued-actions").children;
  assert.deepEqual(buttons.map((b) => b.getAttribute("aria-label")),
    ["Send it now: stop the answer in progress", "Delete this queued message"]);
  assert.deepEqual(buttons.map((b) => b.title), buttons.map((b) => b.getAttribute("aria-label")));
  buttons[0].click();
  assert.equal(JSON.stringify(chat.posted.at(-1)), JSON.stringify({ type: "queuedMessage", action: "sendNow", id: "q1" }));
  assert.ok(buttons.every((b) => b.disabled), "one click only");
  chat.post({ type: "queuedState", id: "q1", state: "withdrawn" });
  assert.equal(bubbles().length, 1);
  chat.post({ type: "event", event: { type: "user_interjection", message: { content: "second" }, queued_id: "q2" } });
  assert.equal(bubbles()[0].querySelector("queued-actions"), null);
});
