"use strict";

/**
 * Several chat panels in one window (owner, 2026-11-06): each separate session follows its own chat and turn, the
 * workspace's chat stays the first panel's, and the engine connection is shared.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

test("a separate session has its own chat, events and turn; the workspace's chat is untouched", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    let created = 0;
    app.client.fetchImpl = async (url, options = {}) => {
      const { pathname } = new URL(url);
      const reply = pathname === "/api/conversations" && options.method === "POST" ? { id: `chat${++created}` } : {};
      const text = JSON.stringify(reply);
      return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    };
    await app.setConversation("main");
    const other = app.separateSession();
    assert.equal(other.conversationId, null);
    assert.equal(other.client, app.client);                       // one connection, one account
    const seen = [];
    other.on("conversation", (data) => seen.push(data.id));
    const mainSeen = [];
    app.on("conversation", (data) => mainSeen.push(data.id));
    assert.equal(await other.ensureConversation(), "chat1");
    assert.equal(other.conversationId, "chat1");
    assert.equal(app.conversationId, "main");                     // the workspace's chat did not move
    assert.equal(context.workspaceState.get("carlegid.conversationId"), "main");
    assert.deepEqual(seen, ["chat1"]);
    assert.deepEqual(mainSeen, []);                               // events stay in their own panel
    other.turn = { promise: Promise.resolve() };
    assert.equal(other.busy, true);
    assert.equal(app.busy, false);
    other.handleEvent({ type: "conversation", conversation: { id: "chat9" } });
    assert.equal(other.conversationId, "chat9");
    assert.equal(app.conversationId, "main");
    const third = app.separateSession();
    assert.equal(third.conversationId, null);                     // every panel starts from a new chat
  });
});
