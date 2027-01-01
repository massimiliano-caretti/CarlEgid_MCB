"use strict";

/**
 * When the chat of the workspace changes while a view is still loading the previous one, the late answer for the
 * previous chat must not overwrite what the new chat shows (panel history and title, review, plan, problems, tests).
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

/** A stub app whose engine answers are released by the test, per path. */
function stubApp() {
  const pending = new Map();
  const emitted = [];
  const app = {
    conversationId: "A",
    t: (text, params) => (params ? text.replace(/\{(\w+)\}/g, (_, k) => String(params[k])) : text),
    context: fakeContext(),
    attachments: [],
    busy: false,
    on: () => ({ dispose() {} }),
    emit: (name, payload) => emitted.push([name, payload]),
    options: () => ({ planMode: false }),
    setOptions: async (o) => o,
    setConversation: async () => {},
    workspaceFolder: () => "",
    conversation(id) { return this.client.request(`/api/conversations/${id}`); },   // src/app.js
    client: {
      has: async () => true,
      request: (path) => {
        if (!pending.has(path)) pending.set(path, deferred());
        return pending.get(path).promise;
      },
    },
  };
  const answer = (path, value) => {
    if (!pending.has(path)) pending.set(path, deferred());
    pending.get(path).resolve(value);
  };
  return { app, answer, emitted };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

async function race(load, pathOf, valueOf, app, answer) {
  const first = load();                       // chat A
  app.conversationId = "B";
  const second = load();                      // chat B
  answer(pathOf("B"), valueOf("B"));
  await second;
  answer(pathOf("A"), valueOf("A"));          // the late answer for the previous chat
  await first;
  await tick();
}

test("chat panel: a late history of the previous chat is not drawn", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const { app, answer } = stubApp();
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await race(() => panel.loadHistory(), (id) => `/api/conversations/${id}`,
      (id) => ({ id, title: `chat ${id}`, messages: [{ id: `m${id}`, role: "user", content: id }] }), app, answer);
    const histories = posted.filter((m) => m.type === "history");
    assert.equal(histories[histories.length - 1].conversationId, "B", JSON.stringify(histories));
    assert.ok(!histories.some((m) => m.conversationId === "A"));
  });
});

test("chat panel: a late title of the previous chat is not shown", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const { app, answer } = stubApp();
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await race(() => panel.refreshTitle(), (id) => `/api/conversations/${id}`, (id) => ({ id, title: `chat ${id}` }), app, answer);
    assert.deepEqual(posted.filter((m) => m.type === "title").map((m) => m.title), ["chat B"]);
  });
});

test("review, plan, problems and tests keep the data of the current chat", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ReviewController } = require("../src/review");
    const { PlanView } = require("../src/plan_view");
    const { ProblemsController } = require("../src/problems");
    const { TestingController } = require("../src/testing");

    let s = stubApp();
    const review = new ReviewController(s.app, { setPendingHunks() {} });
    await race(() => review.refresh(), (id) => `/api/editor/changes/${id}`, (id) => ({ files: [], pending: id === "A" ? 5 : 0 }), s.app, s.answer);
    assert.equal(review.pending, 0);

    s = stubApp();
    const plan = new PlanView(s.app);
    await race(() => plan.refresh(), (id) => `/api/conversations/${id}`,
      (id) => ({ messages: [{ attachments: [{ kind: "plan", id: `plan-${id}`, text: id }] }] }), s.app, s.answer);
    assert.deepEqual(plan.history.map((card) => card.id), ["plan-B"]);

    s = stubApp();
    const problems = new ProblemsController(s.app);
    const shown = [];
    problems.show = (rows) => shown.push(rows);
    await race(() => problems.refresh(), (id) => `/api/editor/diagnostics/${id}`,
      (id) => ({ diagnostics: [{ file: `/${id}.py`, line: 1, message: id }] }), s.app, s.answer);
    assert.deepEqual(shown.map((rows) => rows[0].message), ["B"]);

    s = stubApp();
    const testing = new TestingController(s.app, () => {});
    await race(() => testing.refresh(), (id) => `/api/editor/evidence/${id}`, (id) => ({ chat: id, tests: [] }), s.app, s.answer);
    assert.equal(testing.evidence.chat, "B");
  });
});
