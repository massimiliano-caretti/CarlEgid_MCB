"use strict";

// PC-2.4, the first token in the editor: a panel that opens asks the engine to pre-warm the next turn's model (the
// engine decides: residency.prewarm_on_open, off by default), and the webview draws the first words of an answer
// at once instead of a frame later, without losing the last words of a text block a tool row closes.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");

const { prewarm } = require("../src/prewarm");

const ROOT = path.join(__dirname, "..");

function appWith(model, conversationId = "c1", fail = false) {
  const requests = [];
  return {
    requests,
    conversationId,
    options: () => ({ model }),
    client: {
      request: async (url, init) => {
        requests.push([url, init]);
        if (fail) throw new Error("ECONNREFUSED");
        return { state: "loading", model, reason: "" };
      },
    },
  };
}

test("an engine that does not offer the pre-warm is not asked", async () => {
  const app = appWith("qwen3.5:9b");
  assert.equal(await prewarm(app, ["context"]), null);
  assert.equal(await prewarm(app, undefined), null);
  assert.equal(app.requests.length, 0);
});

test("the panel's model and chat go to the engine; auto lets the engine choose", async () => {
  const chosen = appWith("qwen3.5:9b");
  assert.equal((await prewarm(chosen, ["prewarm"])).state, "loading");
  assert.deepEqual(chosen.requests, [["/api/editor/prewarm",
    { method: "POST", body: { conversation_id: "c1", model: "qwen3.5:9b" } }]]);
  const auto = appWith("auto", null);
  await prewarm(auto, ["prewarm"]);
  assert.deepEqual(auto.requests[0][1].body, { conversation_id: null, model: null });
});

test("an engine down or failing is ignored: the turn loads its model as before", async () => {
  assert.equal(await prewarm(appWith("qwen3.5:9b", "c1", true), ["prewarm"]), null);
});

test("the panel asks it when it starts, without waiting for the answer", () => {
  const source = fs.readFileSync(path.join(ROOT, "src", "chat_panel.js"), "utf8");
  assert.match(source, /\n {4}prewarm\(this\.app, features\);/);
});

test("the webview: first words at once, a closing text block drawn before the tool row", () => {
  const source = fs.readFileSync(path.join(ROOT, "media", "chat_turns.js"), "utf8");
  assert.match(source, /return opening \? drawAnswer\(\) : scheduleAnswer\(\);/);
  const steps = fs.readFileSync(path.join(ROOT, "media", "chat_steps.js"), "utf8");      // the tool rows
  const tool = steps.slice(steps.indexOf("function toolRow("), steps.indexOf("function toolRow(") + 200);
  const flush = tool.indexOf("flushAnswer();");
  assert.ok(flush >= 0 && flush < tool.indexOf("current.answer = null"));
});
