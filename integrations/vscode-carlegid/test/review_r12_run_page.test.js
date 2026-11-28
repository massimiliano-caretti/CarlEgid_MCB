"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

test("Run page: an engine answering with no runs at all says there is no turn (no TypeError)", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { openRunPage } = require("../src/run_page");
    const app = { conversationId: "c1", t: (text) => text, context: fakeContext(), client: { request: async () => null } };
    await openRunPage(app);
    assert.deepEqual(fake.messages, [["info", "No turn to show yet."]]);
  });
});

/** A fake webview panel: keeps the page HTML and the message handler of the extension. */
function fakePanel(fake) {
  const panel = { html: "", handler: null };
  fake.vscode.window.createWebviewPanel = () => ({
    webview: {
      cspSource: "vscode-resource:",
      asWebviewUri: (uri) => uri,
      set html(value) { panel.html = value; },
      onDidReceiveMessage: (handler) => { panel.handler = handler; },
    },
  });
  fake.vscode.Uri = { joinPath: (...parts) => parts.map(String).join("/") };
  return panel;
}

test("Run page: the delivery and verification card buttons reach the extension (open diff, review, undo, file)", async () => {
  const fake = createFakeVscode();
  const panel = fakePanel(fake);
  await withFakeVscode(fake.vscode, async () => {
    const { openRunPage, PAGE_SCRIPT } = require("../src/run_page");
    const view = {
      run: { request: "fix it", status: "done" }, summary: {}, timeline: [],
      report: { files: [{ path: "/w/a.py", added: 1, removed: 0 }], tests: { status: "passed" }, undo: { checkpoint: 7 } },
      cards: [{ kind: "verification", status: "issues", findings: [{ file: "a.py", line: 3, message: "unused" }] }],
    };
    const app = {
      conversationId: "c1", t: (text) => text, context: fakeContext(),
      client: { request: async (url) => (url.endsWith("/run/r1") ? view : [{ id: "r1" }]) },
    };
    const calls = [];
    const hooks = {
      openDiff: (...args) => calls.push(["openDiff", ...args]),
      openReview: () => calls.push(["openReview"]),
      undoTurn: (...args) => calls.push(["undoTurn", ...args]),
      openFile: (...args) => calls.push(["openFile", ...args]),
    };
    await openRunPage(app, hooks);
    for (const action of ["open-diff", "open-review", "undo-turn", "open-file"]) {
      assert.match(panel.html, new RegExp(`data-action="${action}"`));
    }
    assert.ok(panel.html.includes(PAGE_SCRIPT));

    // The page script turns a click on any [data-action] element into a message with its data attributes
    const posted = [];
    let onClick = null;
    const body = { addEventListener: (kind, listener) => { if (kind === "click") onClick = listener; } };
    new Function("acquireVsCodeApi", "document", PAGE_SCRIPT)(() => ({ postMessage: (m) => posted.push(m) }), { body });
    const element = { dataset: { action: "undo-turn", checkpoint: "7" } };
    onClick({ target: { closest: () => element }, preventDefault() {} });
    onClick({ target: { closest: () => null }, preventDefault() {} });
    assert.deepEqual(posted, [{ action: "undo-turn", checkpoint: "7", type: "undo-turn" }]);

    await panel.handler(posted[0]);
    await panel.handler({ type: "open-diff", path: "/w/a.py" });
    await panel.handler({ type: "open-review" });
    await panel.handler({ type: "open-file", path: "a.py", line: "3" });
    await panel.handler({ type: "undo-turn", checkpoint: "not a number" });       // ignored
    await panel.handler({ type: "open-diff" });                                    // no path: ignored
    assert.deepEqual(calls, [["undoTurn", 7], ["openDiff", "/w/a.py"], ["openReview"], ["openFile", "a.py", 3]]);
  });
});

test("Run page: a run answered with no body (204) still opens the page", async () => {
  const fake = createFakeVscode();
  const panel = fakePanel(fake);
  await withFakeVscode(fake.vscode, async () => {
    const { openRunPage } = require("../src/run_page");
    const app = { conversationId: "c1", t: (text) => text, context: fakeContext(),
      client: { request: async (url) => (url.includes("/run/") ? null : [{ id: "r1" }]) } };
    await openRunPage(app);
    assert.match(panel.html, /class="run-page"/);
    assert.deepEqual(fake.messages, []);
  });
});
