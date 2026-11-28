/**
 * The companion window's ear on VS Code (the owner, 2026-11-21): GET /api/companion-feed/stream (owner only,
 * engine/api/routes/devices/companion_feed.py) brings the text of CarlEgid's answers in the editor, relayed by the
 * extension, as batches of {kind, text?} events: start, text, withdraw, flush, end.
 *
 *   new CompanionFeed(client, onEvent, { onState })   start() opens the stream and keeps it open (again after a drop,
 *                                                     waiting longer each time, at most RETRY_MAX_MS); stop() closes it
 *   onState("listening" | "waiting" | "refused")      refused: not the owner (403), never asked again
 *
 * Only while the window is open: the stream is the engine's sign that someone listens (the extension relays nothing
 * otherwise), so closing the page ends it.
 */

import "../utils/sse_stream.js";

const Sse = globalThis.CarlEgidSse;
const RETRY_MIN_MS = 1000;
const RETRY_MAX_MS = 30000;

export class CompanionFeed {
  constructor(client, onEvent, { onState = () => {}, fetchImpl = (...args) => fetch(...args) } = {}) {
    Object.assign(this, { client, onEvent, onState, fetchImpl });
    this.controller = null;
    this.retry = RETRY_MIN_MS;
    this.stopped = true;
    this.timer = null;
  }

  start() {
    if (!this.stopped) return;
    this.stopped = false;
    this.connect();
  }

  stop() {
    this.stopped = true;
    clearTimeout(this.timer);
    this.controller?.abort();
    this.controller = null;
  }

  async connect() {
    if (this.stopped) return;
    const controller = new AbortController();
    this.controller = controller;
    try {
      const response = await this.fetchImpl(this.client.url("/api/companion-feed/stream"),
        { headers: this.client.authHeaders(), signal: controller.signal, cache: "no-store" });
      if (response.status === 401 || response.status === 403) {        // not the owner: never asked again
        this.stopped = true;
        this.onState("refused");
        return;
      }
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);
      this.retry = RETRY_MIN_MS;
      this.onState("listening");
      await Sse.readStream(response.body, (message) => this.dispatch(message));
    } catch (_) { /* dropped (engine restarted, network): tried again below */ }
    if (this.stopped || controller.signal.aborted) return;
    this.onState("waiting");
    this.timer = setTimeout(() => this.connect(), this.retry);
    this.retry = Math.min(RETRY_MAX_MS, this.retry * 2);
  }

  dispatch(message) {
    if (message.data === null) return;
    let batch = null;
    try { batch = JSON.parse(message.data); } catch (_) { return; }
    for (const event of Array.isArray(batch?.events) ? batch.events : []) {
      try { this.onEvent(event); } catch (error) { console.error("Companion feed event not handled", error); }
    }
  }
}
