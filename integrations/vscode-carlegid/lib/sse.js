/**
 * Server-Sent Events of the answers of the engine (engine/core/stream_events.py) as JSON events.
 *
 * The parsing is lib/sse_stream.js (the same file as the web interface's utils/sse_stream.js): chunks cut anywhere,
 * "\r\n" and "\r" line ends, comment lines (": keep-alive"), several "data:" lines in one event (joined with "\n").
 * Here every event becomes an object: the "event:" field is kept as `_event`, and a data payload that is not a JSON
 * object becomes {type: "raw", text}.
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const Sse = require("./sse_stream.js");

class SseParser {
  constructor() {
    this.stream = new Sse.SseStream();
  }

  /** Adds a chunk of text; returns the complete events found (possibly none). */
  feed(text) {
    return this.stream.feed(text).map(parseBlock).filter(Boolean);
  }

  /** End of the stream: an event not followed by the blank line is still delivered. */
  flush() {
    return this.stream.finish().map(parseBlock).filter(Boolean);
  }
}

function toEvent(message) {
  const text = message.data;
  let event;
  try {
    event = JSON.parse(text);
  } catch (_) {
    event = { type: "raw", text };
  }
  if (event === null || typeof event !== "object" || Array.isArray(event)) event = { type: "raw", text };
  if (message.event) event._event = message.event;
  return event;
}

/** The event of one block, or null when the block has no data (a comment, an id only...). */
function parseBlock(block) {
  const message = Sse.parseBlock(block);
  return message.data === null ? null : toEvent(message);
}

/**
 * Reads a fetch() Response body and calls onEvent for every event (awaiting it: a slow handler slows the reading
 * down, never reorders events). Resolves when the stream ends. When a handler throws, the stream is cancelled (the
 * connection is closed, not left open until the engine ends the turn) and the error is passed on.
 */
async function readEventStream(body, onEvent) {
  await Sse.readStream(body, (message) => onEvent(toEvent(message)));
}

module.exports = { SseParser, parseBlock, readEventStream };
