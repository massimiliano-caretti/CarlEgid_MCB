"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { EngineClient } = require("../lib/engine_client");

function response(status, body, { stream = false } = {}) {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300, status, statusText: `HTTP ${status}`,
    json: async () => JSON.parse(text), text: async () => text,
    body: stream ? new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(text)); c.close(); } }) : null,
  };
}

test("only the configured engine address is called", async () => {
  const calls = [];
  const client = new EngineClient({ baseUrl: () => "http://127.0.0.1:9999/", fetchImpl: async (url, options) => {
    calls.push([url, options.method]);
    return response(200, { api: 2, features: ["changes"] });
  } });
  assert.deepEqual(await client.capabilities(), { api: 2, features: ["changes"] });
  await client.capabilities();
  assert.equal(calls.length, 1, "capabilities are cached");
  assert.deepEqual(calls[0], ["http://127.0.0.1:9999/api/editor/capabilities", "GET"]);
  assert.equal(await client.has("changes"), true);
  assert.equal(await client.has("evidence"), false);
});

test("older engines (404) have no editor features; errors carry the engine detail", async () => {
  const client = new EngineClient({ baseUrl: () => "http://e", fetchImpl: async (url) => (url.endsWith("/capabilities")
    ? response(404, { detail: "Not Found" }) : response(409, { detail: "Wait for CarlEgid to finish answering" })) });
  assert.deepEqual(await client.capabilities(), { api: 1, features: [] });
  await assert.rejects(client.request("/api/x", { method: "POST", body: {} }),
    (error) => error.status === 409 && error.message === "Wait for CarlEgid to finish answering");
});

test("engine down: a clear error and capabilities asked again later", async () => {
  let up = false;
  const client = new EngineClient({ baseUrl: () => "http://e", fetchImpl: async () => {
    if (!up) throw new TypeError("fetch failed");
    return response(200, { api: 2, features: [] });
  } });
  await assert.rejects(client.capabilities(), /not reachable/);
  up = true;
  assert.equal((await client.capabilities()).api, 2);
});

test("streamChat posts the body and delivers the events", async () => {
  let sent = null;
  const client = new EngineClient({ baseUrl: () => "http://e", fetchImpl: async (url, options) => {
    sent = [url, JSON.parse(options.body)];
    return response(200, 'data: {"type":"token","text":"hi"}\n\ndata: {"type":"done"}\n\n', { stream: true });
  } });
  const events = [];
  await client.streamChat({ message: "x" }, (event) => events.push(event.type));
  assert.deepEqual(sent, ["http://e/api/chat", { message: "x" }]);
  assert.deepEqual(events, ["token", "done"]);
});
