"use strict";

// The chat panel forwards the engine's version to its webview whenever the extension learns it (src/chat_forward.js)
const test = require("node:test");
const assert = require("node:assert");
const { forwarded } = require("../src/chat_forward");

test("the version known after the panel opened reaches the webview", () => {
  const handlers = {};
  const app = { on: (name, handler) => { handlers[name] = handler; return { dispose() {} }; } };
  const posted = [];
  assert.strictEqual(forwarded(app, (message) => posted.push(message)).length, 3);
  handlers.version({ version: "G:001.0054" });
  handlers.version({});
  handlers.user({ text: "ciao" });
  assert.deepStrictEqual(posted, [{ type: "version", version: "G:001.0054" }, { type: "version", version: "" },
    { type: "user", text: "ciao" }]);
});
