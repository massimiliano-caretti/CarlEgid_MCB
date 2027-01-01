"use strict";

// I12: "@agent:name" in the chat input of VS Code. It is completed like @file (suggestions from the engine's
// /api/agents), never resolved into a context block: the token stays in the message and the engine gives the
// message to that custom agent (engine/agents/custom/library.py mention_name).

const test = require("node:test");
const assert = require("node:assert/strict");
const M = require("../lib/mentions");

test("@agent: is a mention kind with an argument, completed and inserted like @file", () => {
  assert.deepEqual(M.kindSuggestions("ag").map((k) => k.kind), ["agent"]);
  const found = M.mentionAt("@agent:rev", 10);
  assert.equal(found.kind, "agent");
  assert.equal(found.query, "rev");
  assert.equal(M.formatMention("agent", "reviewer"), "@agent:reviewer");
});

test("@agent:name is never resolved into a context block", () => {
  assert.deepEqual(M.parseMentions("@agent:reviewer check this @problems"), [{ kind: "problems", value: "" }]);
});

test("the extension suggests the engine's agents and keeps working with an older engine", async () => {
  const Module = require("module");
  const original = Module._load;
  Module._load = function load(request, ...rest) {
    if (request === "vscode") return { window: {}, workspace: {}, commands: {} };
    return original.call(this, request, ...rest);
  };
  try {
    const { MentionResolver } = require("../src/mentions");
    const asked = [];
    const app = {
      conversationId: "c1",
      client: { request: async (path) => { asked.push(path); return { agents: [
        { name: "reviewer", description: "finds bugs" }, { name: "writer", label: "Writer" }] }; } },
      workspaceFolder: () => null,
    };
    const items = await new MentionResolver(app).suggest("agent", "rev");
    assert.deepEqual(asked, ["/api/agents?conversation_id=c1"]);
    assert.deepEqual(items, [{ label: "reviewer", detail: "finds bugs", insert: "@agent:reviewer" }]);
    const old = { ...app, client: { request: async () => { throw new Error("404"); } } };
    assert.deepEqual(await new MentionResolver(old).suggest("agent", ""), []);
  } finally {
    Module._load = original;
  }
});

test("the domain agents the engine lists follow the custom agents; a custom agent with the same name wins", async () => {
  const Module = require("module");
  const original = Module._load;
  Module._load = function load(request, ...rest) {
    if (request === "vscode") return { window: {}, workspace: {}, commands: {} };
    return original.call(this, request, ...rest);
  };
  try {
    const { MentionResolver } = require("../src/mentions");
    const app = {
      conversationId: null,
      t: (text) => (text === "Domain agent" ? "Agente di dominio" : text),
      client: { request: async () => ({
        agents: [{ name: "physics", description: "my own physics" }],
        domain_agents: [{ name: "physics", label: "Physics", description: "physics expert" },
          { name: "astronomy", label: "Astronomy", description: "astronomical geography" }] }) },
      workspaceFolder: () => null,
    };
    const items = await new MentionResolver(app).suggest("agent", "");
    assert.deepEqual(items, [
      { label: "physics", detail: "my own physics", insert: "@agent:physics" },
      { label: "astronomy", detail: "Agente di dominio · Astronomy: astronomical geography", insert: "@agent:astronomy" },
    ]);
    assert.deepEqual((await new MentionResolver(app).suggest("agent", "astro")).map((i) => i.label), ["astronomy"]);
  } finally {
    Module._load = original;
  }
});
