"use strict";

/** "Review my diff": the request to the engine, the findings as problems, the messages when it cannot run. */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const RESULT = {
  ran: true, model: "coder:30b", seconds: 2.5, summary: "one bug", error: "",
  findings: [{ severity: "high", message: "division by zero", file: "/work/project/calc.py", line: 3 }],
  diagnostics: [{ file: "/work/project/calc.py", line: 3, message: "division by zero", severity: "high", source: "CarlEgid review" }],
};

function fakeApp({ folder = "/work/project", features = ["review_diff"], reply = RESULT } = {}) {
  const requests = [];
  return {
    requests,
    t: (text, params) => text.replace(/\{(\w+)\}/g, (_, key) => String(params ? params[key] : "")),
    workspaceFolder: () => folder,
    conversationId: "chat-1",
    client: {
      has: async (feature) => features.includes(feature),
      request: async (path, options) => { requests.push({ path, options }); return reply; },
    },
  };
}

function load(vscode) {
  vscode.ProgressLocation = { Notification: 15 };
  vscode.window.withProgress = (_options, task) => task();
  return withFakeVscode(vscode, () => require("../src/review_diff"));
}

test("the workspace is sent to the engine and the findings become problems", async () => {
  const { vscode, messages } = createFakeVscode();
  const { reviewDiff } = load(vscode);
  const app = fakeApp();
  const shown = [];
  const result = await reviewDiff(app, { show: (rows) => shown.push(rows) });
  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].path, "/api/editor/review-diff");
  assert.deepEqual(app.requests[0].options.body, { conversation_id: "chat-1", path: "/work/project" });
  assert.equal(shown.length, 1);
  assert.equal(shown[0][0].file, "/work/project/calc.py");
  assert.equal(result.findings.length, 1);
  assert.ok(messages.some(([kind, text]) => kind === "info" && text.includes("1 things")));
});

test("nothing to review: the engine's summary is shown and no problem is set", async () => {
  const { vscode, messages } = createFakeVscode();
  const { reviewDiff } = load(vscode);
  const app = fakeApp({ reply: { ran: false, findings: [], diagnostics: [], summary: "No uncommitted changes to review" } });
  const shown = [];
  await reviewDiff(app, { show: (rows) => shown.push(rows) });
  assert.equal(shown.length, 0);
  assert.ok(messages.some(([kind, text]) => kind === "info" && text.includes("No uncommitted")));
});

test("no folder or an engine without the feature: a warning, no request", async () => {
  const { vscode, messages } = createFakeVscode();
  const { reviewDiff } = load(vscode);
  const noFolder = fakeApp({ folder: "" });
  assert.equal(await reviewDiff(noFolder, { show: () => {} }), null);
  const oldEngine = fakeApp({ features: [] });
  assert.equal(await reviewDiff(oldEngine, { show: () => {} }), null);
  assert.equal(noFolder.requests.length + oldEngine.requests.length, 0);
  assert.equal(messages.filter(([kind]) => kind === "warning").length, 2);
});
