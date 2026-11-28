/**
 * What the owner says in CarlEgid's companion window, sent here as a message of the workspace's CarlEgid chat (the
 * owner, 2026-11-21: talking to CarlEgid from his window, the answer read aloud there). The engine hands each spoken
 * request to the editor that listened last (GET /api/companion-feed/asks, engine/integrations/companion_asks.py): this
 * VS Code window listens from the moment its face opened the companion until no companion window has been open for
 * IDLE_MS (the stream says how many are open), then nothing runs.
 *
 *   new CompanionAsks(app, onAsk)   start() (again: nothing new), stop(); onAsk(text) sends it as a message
 */

"use strict";

const { readEventStream } = require("../lib/sse");

const IDLE_MS = 60000;               // no window open this long: the editor stops listening
const RETRY_MS = [1000, 2000, 5000, 10000];

class CompanionAsks {
  constructor(app, onAsk, { idleMs = IDLE_MS, retryMs = RETRY_MS } = {}) {
    Object.assign(this, { app, onAsk, idleMs, retryMs });
    this.controller = null;
    this.running = false;
  }

  start() {
    this.lastWindow = Date.now();                  // opened just now: it counts as open while it starts
    if (this.running) return;
    this.running = true;
    this.loop();
  }

  stop() {
    this.running = false;
    if (this.controller) this.controller.abort();
    this.controller = null;
  }

  async loop() {
    let failures = 0;
    while (this.running) {
      this.controller = new AbortController();
      try {
        const response = await this.app.client.raw("/api/companion-feed/asks", { signal: this.controller.signal });
        failures = 0;
        await readEventStream(response.body, (event) => this.onEvent(event));
      } catch (error) {
        if (!this.running || (error && error.name === "AbortError")) break;
        if (error && (error.status === 403 || error.status === 404)) break;      // not the owner, an older engine
        failures += 1;
      }
      if (!this.running) break;
      const wait = this.retryMs[Math.min(failures, this.retryMs.length - 1)];
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
    this.running = false;
  }

  onEvent(event) {
    if (!event || typeof event !== "object") return;
    if (typeof event.ask === "string" && event.ask.trim()) {
      this.lastWindow = Date.now();
      Promise.resolve(this.onAsk(event.ask.trim())).catch((error) => console.error("CarlEgid: spoken request not sent", error));
    } else if (typeof event.windows === "number") {
      if (event.windows > 0) this.lastWindow = Date.now();
      else if (Date.now() - this.lastWindow > this.idleMs) this.stop();
    }
  }
}

module.exports = { CompanionAsks, IDLE_MS };
