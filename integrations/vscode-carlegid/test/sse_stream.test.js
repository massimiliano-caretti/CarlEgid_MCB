"use strict";

// The shared Server-Sent Events parser (lib/sse_stream.js, the same file as the web interface's and the browser
// extension's sse_stream.js).

const test = require("node:test");
const assert = require("node:assert/strict");
const { SseStream, parseBlock, readStream } = require("../lib/sse_stream");

function body(parts) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const part of parts) controller.enqueue(typeof part === "string" ? encoder.encode(part) : part);
      controller.close();
    },
  });
}

test("blocks cut anywhere, with LF, CRLF and CR line ends, come out whole", () => {
  for (const end of ["\n", "\r\n", "\r"]) {
    const text = `data: a${end}${end}: keep-alive${end}${end}event: x${end}data: b${end}data: c${end}${end}data: d`;
    for (let size = 1; size <= text.length; size += 1) {
      const stream = new SseStream();
      const blocks = [];
      for (let i = 0; i < text.length; i += size) blocks.push(...stream.feed(text.slice(i, i + size)));
      blocks.push(...stream.finish());
      assert.deepEqual(blocks.map(parseBlock).map((m) => m.data), ["a", null, "b\nc", "d"], `${JSON.stringify(end)} ${size}`);
    }
  }
});

test("parseBlock: fields, one optional space, comments, a bare field name", () => {
  assert.deepEqual(parseBlock("id: 7\nevent: done\ndata:{\"a\":1}\ndata:  two\n: comment"),
    { data: '{"a":1}\n two', event: "done", id: "7" });
  assert.deepEqual(parseBlock(": only a comment"), { data: null, event: "", id: "" });
  assert.deepEqual(parseBlock("data"), { data: "", event: "", id: "" });
});

test("finish: nothing left, or the last block without its blank line", () => {
  const stream = new SseStream();
  assert.deepEqual(stream.feed("data: x\r"), []);
  assert.deepEqual(stream.finish(), ["data: x\n"]);
  assert.deepEqual(stream.finish(), []);
});

test("readStream: split characters, async handlers awaited in order, plain handlers called at once", async () => {
  const euro = new TextEncoder().encode("data: €\n\n");
  const seen = [];
  await readStream(body([euro.slice(0, 7), euro.slice(7), "data: 2\n\ndata: 3"]), async (message) => {
    await new Promise((resolve) => setTimeout(resolve, 2));
    seen.push(message.data);
  });
  assert.deepEqual(seen, ["€", "2", "3"]);
  const plain = [];
  await readStream(body(["data: a\n\ndata: b\n\n"]), (message) => { plain.push(message.data); });
  assert.deepEqual(plain, ["a", "b"]);
});

test("readStream: a handler that throws cancels the stream and passes the error on", async () => {
  let cancelled = false;
  const stream = new ReadableStream({
    pull(controller) { controller.enqueue(new TextEncoder().encode("data: x\n\n")); },
    cancel() { cancelled = true; },
  });
  await assert.rejects(readStream(stream, () => { throw new Error("boom"); }), /boom/);
  assert.ok(cancelled);
});
