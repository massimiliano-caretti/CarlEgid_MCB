"use strict";

/**
 * A chat kept from before (or created with no folder open) has no code folder: the engine would write in its private
 * workspace (data/workspace/<id>) and not in the project open in VS Code. Before a turn the extension gives it the
 * workspace's folder; a folder the chat already has (chosen elsewhere) is kept.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const FOLDER = "/home/user/PROJECTS/GARDEN_APP";

async function run(conversation, check) {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  fake.vscode.workspace.workspaceFolders = [{ uri: { fsPath: FOLDER } }];
  fake.vscode.workspace.getWorkspaceFolder = () => undefined;
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    const asked = [];
    app.client.fetchImpl = async (url, options = {}) => {
      const { pathname } = new URL(url);
      asked.push({ line: `${options.method || "GET"} ${pathname}`, body: options.body ? JSON.parse(options.body) : null });
      const reply = pathname === "/api/conversations" ? { id: "new1" } : conversation;
      const text = JSON.stringify(reply);
      return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    };
    await check(app, context, asked);
  });
}

test("a kept chat without a code folder gets the workspace's folder, once", async () => {
  await run({ id: "old1", code_folder: null }, async (app, context, asked) => {
    await context.workspaceState.update("carlegid.conversationId", "old1");
    assert.equal(await app.ensureConversation(), "old1");
    assert.equal(await app.ensureConversation(), "old1");
    const patches = asked.filter((a) => a.line === "PATCH /api/conversations/old1");
    assert.equal(patches.length, 1);
    assert.deepEqual(patches[0].body, { code_folder: FOLDER });
    assert.equal(asked.filter((a) => a.line === "GET /api/conversations/old1").length, 1);   // checked once per folder
  });
});

test("a kept chat with its own code folder keeps it", async () => {
  await run({ id: "old2", code_folder: "/elsewhere/PROJECT" }, async (app, context, asked) => {
    await context.workspaceState.update("carlegid.conversationId", "old2");
    assert.equal(await app.ensureConversation(), "old2");
    assert.ok(!asked.some((a) => a.line.startsWith("PATCH")));
  });
});

test("a new chat is created with the workspace's folder", async () => {
  await run({}, async (app, context, asked) => {
    assert.equal(await app.ensureConversation(), "new1");
    const patch = asked.find((a) => a.line === "PATCH /api/conversations/new1");
    assert.equal(patch.body.code_folder, FOLDER);
    await app.ensureConversation();
    assert.ok(!asked.some((a) => a.line === "GET /api/conversations/new1"));    // already bound at creation
  });
});
