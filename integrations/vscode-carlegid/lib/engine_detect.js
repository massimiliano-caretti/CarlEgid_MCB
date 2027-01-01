/**
 * Where the engine and the interface answer (carlegid.engineUrl / carlegid.interfaceUrl "auto", the default).
 *
 * The engine on this computer serves HTTPS when CarlEgid is open to the home network (server.https, the usual case)
 * and HTTP otherwise: "auto" tries https://127.0.0.1:8780 then http://127.0.0.1:8780 (GET /api/health) and keeps
 * the first that answers until a request fails to reach it or the setting changes. An address set by hand always
 * wins. The interface follows the engine's scheme on its own port (8781).
 *
 * Pure module: fetch is injected (tested with `node --test`).
 */

"use strict";

// The ports of the engine that installed this extension (engine/integrations/vscode_extension.py writes
// lib/engine_ports.json into the package): another engine may answer on the default ports of this computer
function packagedPorts() {
  try { return require("./engine_ports.json"); } catch (_) { return {}; }
}
const PACKAGED = packagedPorts();
const ENGINE_PORT = Number(PACKAGED.engine) || 8780;
const INTERFACE_PORT = Number(PACKAGED.interface) || 8781;
const PROBE_MS = 2500;

function candidates(port = ENGINE_PORT) {
  return [`https://127.0.0.1:${port}`, `http://127.0.0.1:${port}`];
}

function explicit(value) {
  const text = String(value || "").trim();
  return text && text.toLowerCase() !== "auto" ? text.replace(/\/+$/, "") : "";
}

class EngineLocator {
  /**
   * @param {{ fetchImpl: Function, engineSetting: () => string, interfaceSetting: () => string, probeMs?: number }} o
   */
  constructor({ fetchImpl, engineSetting, interfaceSetting, probeMs = PROBE_MS }) {
    this.fetchImpl = fetchImpl;
    this.engineSetting = engineSetting;
    this.interfaceSetting = interfaceSetting;
    this.probeMs = probeMs;
    this.found = null;                 // the base detected ("auto"); null = not yet / to detect again
    this.pending = null;
  }

  /** The engine's base now: the setting, the detected one, or the first candidate before any detection. */
  engineBase() {
    return explicit(this.engineSetting()) || this.found || candidates()[0];
  }

  interfaceBase() {
    const set = explicit(this.interfaceSetting());
    if (set) return set;
    const scheme = this.engineBase().split(":")[0] === "http" ? "http" : "https";
    return `${scheme}://127.0.0.1:${INTERFACE_PORT}`;
  }

  forget() {
    this.found = null;
  }

  /** Detects the engine (once; concurrent callers share it). Resolves to its base, or the setting's. */
  detect() {
    if (explicit(this.engineSetting())) return Promise.resolve(this.engineBase());
    if (this.found) return Promise.resolve(this.found);
    if (!this.pending) {
      this.pending = (async () => {
        for (const base of candidates()) {
          try {
            const response = await this.fetchImpl(`${base}/api/health`, { signal: AbortSignal.timeout(this.probeMs) });
            if (response.ok) {
              this.found = base;
              return base;
            }
          } catch (_) { /* not this one */ }
        }
        return candidates()[0];
      })().finally(() => { this.pending = null; });
    }
    return this.pending;
  }
}

module.exports = { EngineLocator, candidates, explicit, ENGINE_PORT, INTERFACE_PORT };
