"use strict";

// PC-8.13: the delivery state and the project view in VS Code (lib/delivery_view.js, src/project_view.js, the Run
// page's "Run the checks again"): the same lines as the web and the terminal, values escaped, nothing applied,
// re-checked or undone without a modal answer, a part of the patch applied only as unverified.

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");
const { deliveryHtml, projectHtml } = require("../lib/delivery_view");
const { deliveryLines } = require("../lib/delivery_lines");

const STALE = { kind: "project", id: "p1", state: "stale", why: "files changed <after>", changed: ["a.py"],
  rerun: ["combined change (pytest -q)"], partial: { hunks: 1, of: 2 }, undo: { checkpoint: 9 },
  recheck: { kind: "project_checks", id: "p1" } };

test("deliveryHtml: the shared lines, escaped; a turn with a recorded environment offers Run the checks again", () => {
  const html = deliveryHtml(STALE);
  const escaped = (text) => text.replace(/</g, "&lt;").replace(/>/g, "&gt;");
  for (const line of deliveryLines(STALE)) assert.ok(html.includes(escaped(line.text)));
  assert.ok(html.includes("<code>combined change (pytest -q)</code>") && !html.includes("<after>"));
  assert.ok(!html.includes('data-action="recheck"'), "a project re-checks from its own view");
  const turn = deliveryHtml({ kind: "turn", state: "current", recheck: { kind: "environment", id: "env-1" } });
  assert.match(turn, /data-action="recheck" data-record="env-1"/);
  assert.equal(deliveryHtml(null), "");
});

test("projectHtml: outcome, base, checks, delivery, files with one box per hunk and the actions", () => {
  const view = { title: "Fix <it>", status: "done", folder: "/w", base: "commit 1a2b",
    outcome: { level: "plausible_fix", label: "Plausible fix", why: "3 passed" },
    integration: { status: "ready", checks: { state: "verified" } }, delivery: { ...STALE, state: "current" } };
  const files = [{ path: "a.py", status: "modified", hunks: [{ id: "h1", removed: ["x\n"], added: ["y\n"] }] }];
  const html = projectHtml(view, files);
  assert.ok(html.includes("Fix &lt;it&gt;") && html.includes("Plausible fix: 3 passed"));
  assert.ok(html.includes("Base: commit 1a2b"));
  assert.ok(html.includes("Verified: the project&#39;s tests pass on exactly this combination"));
  assert.match(html, /data-path="a.py" data-hunk="h1"/);
  assert.ok(html.includes("-x\n+y"));
  for (const action of ["apply", "apply-hunks", "recheck", "open-file", "open-diff", "board", "refresh"]) {
    assert.match(html, new RegExp(`data-action="${action}"`));
  }
  assert.ok(!html.includes('data-action="undo"'));
  const applied = projectHtml({ ...view, integration: { status: "applied", checkpoint: 9 } }, []);
  assert.match(applied, /data-action="undo"/);
  assert.ok(!applied.includes('data-action="apply"'));
});

function harness(answer) {
  const fake = createFakeVscode();
  const asked = [];
  fake.vscode.window.showWarningMessage = (...args) => { asked.push(args); return Promise.resolve(answer(args)); };
  return { fake, asked };
}

test("project view: apply-hunks asks first and sends a part as unverified; undo after the answer", async () => {
  const { fake, asked } = harness((args) => args[2]);
  await withFakeVscode(fake.vscode, async () => {
    const { handleProjectMessage } = require("../src/project_view");
    const posts = [];
    const app = { t: (text, params) => text.replace(/\{(\w+)\}/g, (m, k) => (params && k in params ? params[k] : m)),
      client: { request: async (path, options) => { posts.push([path, options.body]);
        return path.endsWith("/undo") ? { restored: ["a.py"] } : { written: ["a.py"] }; } } };
    const state = { id: "p1", view: { folder: "/w", integration: { status: "ready", checks: { state: "verified" } } },
      patch: { files: [{ path: "a.py", hunks: [{ id: "h1" }, { id: "h2" }] }] } };
    const hunks = { "a.py": ["h1"] };
    assert.equal(await handleProjectMessage(app, state, { type: "apply-hunks", hunks, chosen: 1, total: 2 }), "apply");
    assert.deepEqual(posts.at(-1), ["/api/projects/agents/p1/apply", { confirm: true, unverified: true, hunks }]);
    assert.match(asked.at(-1)[0], /^The checks ran on the whole patch/);
    assert.equal(await handleProjectMessage(app, state, { type: "apply", chosen: 2, total: 2 }), "apply");
    assert.deepEqual(posts.at(-1), ["/api/projects/agents/p1/apply", { confirm: true, unverified: false }]);
    assert.equal(await handleProjectMessage(app, state, { type: "apply-hunks", hunks: {}, chosen: 0, total: 2 }), "");
    state.view.integration = { status: "applied", checkpoint: 9, written: ["a.py"] };
    assert.equal(await handleProjectMessage(app, state, { type: "undo" }), "undo");
    assert.deepEqual(posts.at(-1), ["/api/projects/agents/p1/undo", { confirm: true }]);
    assert.equal(await handleProjectMessage(app, state, { type: "recheck" }), "recheck");
    assert.equal(posts.at(-1)[0], "/api/projects/agents/p1/checks");
  });
});

test("project view and Run page: no modal answer, nothing posted", async () => {
  const { fake } = harness(() => undefined);
  await withFakeVscode(fake.vscode, async () => {
    const { handleProjectMessage } = require("../src/project_view");
    const { recheckEnvironment } = require("../src/run_page");
    const posts = [];
    const app = { t: (text) => text, context: fakeContext(),
      client: { request: async (path) => { posts.push(path); return {}; } } };
    const state = { id: "p1", view: { integration: { status: "applied", checkpoint: 3 } }, patch: { files: [] } };
    assert.equal(await handleProjectMessage(app, state, { type: "undo" }), "");
    assert.equal(await recheckEnvironment(app, "c1", "env-1"), null);
    assert.deepEqual(posts, []);
  });
});
