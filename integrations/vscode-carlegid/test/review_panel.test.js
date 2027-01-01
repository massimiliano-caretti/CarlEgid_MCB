"use strict";

/** Review panel commands: the request (branch / PR / security), the ranked findings and "Apply the fix". */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const FINDING = { severity: "high", message: "division by zero", file: "/work/project/calc.py", line: 3,
  reviewers: ["correctness"], verification: "confirmed", fix_prompt: "Fix this problem: division by zero" };
const RESULT = {
  ran: true, model: "coder:30b", seconds: 4, summary: "", error: "",
  target: { kind: "working_tree", label: "uncommitted changes", on_disk: true },
  findings: [FINDING], dismissed: [],
  diagnostics: [{ file: "/work/project/calc.py", line: 3, message: "division by zero", severity: "high", source: "CarlEgid review" }],
};

function fakeApp({ features = ["review_diff", "review_panel"], reply = RESULT } = {}) {
  const requests = [];
  return {
    requests,
    t: (text, params) => text.replace(/\{(\w+)\}/g, (_, key) => String(params ? params[key] : "")),
    workspaceFolder: () => "/work/project",
    conversationId: "chat-1",
    client: {
      has: async (feature) => features.includes(feature),
      request: async (path, options) => { requests.push({ path, options }); return reply; },
    },
  };
}

function load(vscode, { input = "", pick = (items) => items[0], choice = (_m, apply) => apply } = {}) {
  vscode.ProgressLocation = { Notification: 15 };
  vscode.window.withProgress = (_options, task) => task();
  vscode.window.showInputBox = async () => input;
  vscode.window.showQuickPick = async (items) => pick(items);
  vscode.window.showInformationMessage = async (...args) => choice(...args);
  return withFakeVscode(vscode, () => require("../src/review_panel"));
}

test("a branch name or a PR number becomes the target", () => {
  const { vscode } = createFakeVscode();
  const { targetFor } = load(vscode);
  assert.deepEqual(targetFor("feature/login"), { target: "branch", ref: "feature/login" });
  assert.deepEqual(targetFor("#12"), { target: "pr", ref: "12" });
  assert.deepEqual(targetFor("!7"), { target: "pr", ref: "7" });
});

test("security review: the request, the problems and the fix sent to the chat", async () => {
  const { vscode } = createFakeVscode();
  const { securityReview } = load(vscode);
  const app = fakeApp();
  const shown = [];
  const sent = [];
  await securityReview(app, { show: (rows) => shown.push(rows) }, async (text) => sent.push(text));
  assert.deepEqual(app.requests[0].options.body,
    { conversation_id: "chat-1", path: "/work/project", target: "working_tree", reviewers: ["security"] });
  assert.equal(shown[0][0].line, 3);
  assert.deepEqual(sent, [FINDING.fix_prompt]);
});

test("a branch not checked out: no problems, no fix sent", async () => {
  const { vscode } = createFakeVscode();
  const reply = { ...RESULT, target: { kind: "branch", label: "branch x against main", on_disk: false },
    findings: [{ ...FINDING, fix_prompt: "" }], diagnostics: [] };
  const { reviewBranch } = load(vscode, { input: "x" });
  const app = fakeApp({ reply });
  const shown = [];
  const sent = [];
  await reviewBranch(app, { show: (rows) => shown.push(rows) }, async (text) => sent.push(text));
  assert.deepEqual(app.requests[0].options.body, { conversation_id: "chat-1", path: "/work/project", target: "branch", ref: "x" });
  assert.equal(shown.length, 0);
  assert.equal(sent.length, 0);
});

test("an engine without the panel: a warning, no request", async () => {
  const { vscode, messages } = createFakeVscode();
  vscode.ProgressLocation = { Notification: 15 };
  const { securityReview } = withFakeVscode(vscode, () => require("../src/review_panel"));
  const app = fakeApp({ features: ["review_diff"] });
  assert.equal(await securityReview(app, { show: () => {} }, async () => {}), null);
  assert.equal(app.requests.length, 0);
  assert.equal(messages.filter(([kind]) => kind === "warning").length, 1);
});
