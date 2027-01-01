/**
 * Server-Sent Events (text/event-stream) parser shared by the JavaScript clients: the web interface
 * (api/engine_client.js), the VS Code extension (lib/sse.js) and the browser extension (common.js).
 *
 *   new SseStream()        feed(text) -> the complete blocks found (possibly none); finish() -> the last block
 *                          when the stream ended without its blank line. Network chunks can cut an event anywhere:
 *                          what is left waits for the next feed(). CRLF and CR line ends are accepted (a proxy may
 *                          rewrite them); a CR at the very end of a chunk may be half of a CRLF and waits too.
 *   parseBlock(block)      {data, event, id} of one block: the "data:" lines joined with "\n" (null when there is
 *                          none), the last "event:" and "id:" values ("" when absent). Comment lines (": ...") are
 *                          skipped; one space after the colon is dropped, as the format says.
 *   readStream(body, onMessage)  reads a fetch() body (ReadableStream of bytes) and calls onMessage({data, event,
 *                          id}) for every block that has data, awaiting the promise an async handler returns
 *                          (a plain handler runs at once): a slow handler slows the reading down, never
 *                          reorders events. When a handler throws, the stream is cancelled (the connection is
 *                          closed) and the error is passed on.
 *
 * Pure module (no DOM, no VS Code). The file is a UMD script: an ES module import (web interface) or a <script>
 * (browser extension panel) sets globalThis.CarlEgidSse; node's require() also returns it. The copies
 * (interface/js/utils/sse_stream.js, the canonical one, integrations/vscode-carlegid/lib/sse_stream.js and
 * integrations/browser-carlegid/sse_stream.js) must stay byte-identical: a test checks it.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidSse = api;      // also under node: an ES module importing this file sees it as CommonJS
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  class SseStream {
    constructor() {
      this.buffer = "";
    }

    /** Adds a chunk of text; returns the complete blocks (their lines joined with "\n"). */
    feed(text) {
      this.buffer += String(text || "");
      const pendingCr = this.buffer.endsWith("\r");
      this.buffer = (pendingCr ? this.buffer.slice(0, -1) : this.buffer).replace(/\r\n?/g, "\n");
      const blocks = [];
      let separator;
      while ((separator = this.buffer.indexOf("\n\n")) !== -1) {
        blocks.push(this.buffer.slice(0, separator));
        this.buffer = this.buffer.slice(separator + 2);
      }
      if (pendingCr) this.buffer += "\r";
      return blocks;
    }

    /** End of the stream: a block not followed by the blank line still counts. */
    finish() {
      const rest = this.buffer.replace(/\r\n?/g, "\n");
      this.buffer = "";
      return rest.trim() ? [rest] : [];
    }
  }

  function parseBlock(block) {
    const data = [];
    let event = "";
    let id = "";
    for (const line of String(block).split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "data") data.push(value);
      else if (field === "event") event = value;
      else if (field === "id") id = value;
    }
    return { data: data.length ? data.join("\n") : null, event, id };
  }

  async function readStream(body, onMessage) {
    const stream = new SseStream();
    const decoder = new TextDecoder();
    const reader = body.getReader();
    const deliver = async (blocks) => {
      for (const block of blocks) {
        const message = parseBlock(block);
        if (message.data === null) continue;
        const pending = onMessage(message);
        if (pending && typeof pending.then === "function") await pending;     // a plain handler runs without a pause
      }
    };
    let finished = false;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        await deliver(stream.feed(decoder.decode(value, { stream: true })));
      }
      finished = true;
    } finally {
      if (!finished) await Promise.resolve(reader.cancel()).catch(() => {});
    }
    await deliver(stream.feed(decoder.decode()));      // a partial character left at the end
    await deliver(stream.finish());
  }

  return { SseStream, parseBlock, readStream };
}));
