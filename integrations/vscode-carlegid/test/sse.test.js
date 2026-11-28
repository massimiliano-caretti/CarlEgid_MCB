"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { SseParser, readEventStream } = require("../lib/sse");

test("events cut anywhere by the network are reassembled in order", () => {
  const stream = 'data: {"type":"token","text":"Hel"}\n\ndata: {"type":"token","text":"lo ✻"}\n\n: keep-alive\n\ndata: {"type":"done"}\n\n';
  for (let size = 1; size <= stream.length; size += 1) {
    const parser = new SseParser();
    const events = [];
    for (let i = 0; i < stream.length; i += size) events.push(...parser.feed(stream.slice(i, i + size)));
    events.push(...parser.flush());
    assert.deepEqual(events.map((e) => e.type), ["token", "token", "done"], `chunk size ${size}`);
    assert.equal(events.map((e) => e.text || "").join(""), "Hello ✻");
  }
});

test("CRLF, multi-line data, event names and non-JSON payloads", () => {
  const parser = new SseParser();
  const events = parser.feed('event: x\r\ndata: {"type":\r\ndata: "status"}\r\n\r\ndata: not json\n\ndata: [1,2]\n\n');
  assert.equal(events[0].type, "status");
  assert.equal(events[0]._event, "x");
  assert.deepEqual(events[1], { type: "raw", text: "not json" });
  assert.equal(events[2].type, "raw");
});

test("an event without the final blank line is delivered by flush", () => {
  const parser = new SseParser();
  assert.deepEqual(parser.feed('data: {"type":"done"}'), []);
  assert.deepEqual(parser.flush(), [{ type: "done" }]);
  assert.deepEqual(parser.flush(), []);
});

test("readEventStream reads a fetch body and awaits the handler", async () => {
  const encoder = new TextEncoder();
  const parts = ['data: {"type":"tok', 'en","text":"a"}\n\ndata: {"type":"done"}', "\n\n"];
  const body = new ReadableStream({
    start(controller) {
      for (const part of parts) controller.enqueue(encoder.encode(part));
      controller.close();
    },
  });
  const seen = [];
  await readEventStream(body, async (event) => {
    await new Promise((resolve) => setTimeout(resolve, 2));
    seen.push(event.type);
  });
  assert.deepEqual(seen, ["token", "done"]);
});
