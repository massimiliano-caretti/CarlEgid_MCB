// @ts-check
/**
 * "Run" inside a code AppliCE's own page (carlegid.run, engine/assistant/artifacts/runtime/bridge.py; the page's
 * kinds/assets/code_run.js): the snippet's Python (the local Pyodide) or JavaScript runs in THIS browser, on the Run
 * panel's own runner (engine/assistant/artifacts/run/assets: runner.html in an opaque sandbox, its Web Worker with
 * connections to the Pyodide folder only, so pyfetch and micropip reach nothing), framed here beside the page, never
 * on the machine. Any viewer of a code AppliCE may run it, and only right after a click in the page.
 *
 *   runCall(bridge, info, method, params)
 *     run.state    {on, python, seconds, memory_mb}: interface.artifact_run and whether the local Pyodide is there
 *     run.start    {language: python | javascript, code, run}: refused unless the AppliCE is a code one, Run is on,
 *                  the browser says a person just clicked (its user activation, which a click in the page gives this
 *                  window too) and, for Python, the local Pyodide is there; a run still going is replaced.
 *                  -> {run}. Its output goes to the page as bridge.command("run", {payload: {run, type, ...}}):
 *                  status, stdout, stderr, result, image {png}, done {ms}, error, stopped, missing, limit {what,
 *                  seconds, mb}; each message of the runner checked (type, text cut at MAX_TEXT, PNG as base64)
 *     run.stop     the worker ended at once (the frame goes too when the runner does not answer)
 * Limits: interface.artifact_run_seconds / _memory_mb (the runner stops the run; a backstop here removes the frame a
 * few seconds later). The runner goes with the page (the bridge's nonce changes or its frame goes).
 * A test gives bridge.browserRunner (a stand-in runner) and bridge.userActivated().
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { frameRunner } from "./artifact_browser_kernel.js";

const LANGUAGES = ["python", "javascript"];
const MAX_CODE = 1000000;
const MAX_TEXT = 1024 * 1024;
const BACKSTOP_MS = 5000;
const STOP_WAIT_MS = 1000;
const WATCH_MS = 2000;
const ENDS = new Set(["done", "error", "stopped", "missing", "limit"]);
const TEXTS = new Set(["status", "stdout", "stderr", "result", "error"]);
/** @type {WeakMap<object, PageRun>} */
const runs = new WeakMap();

const text = (/** @type {any} */ value) => (value === undefined || value === null ? "" : String(value));
/** A timeout that never keeps node (the interface's tests) alive by itself. */
const later = (/** @type {() => void} */ fn, /** @type {number} */ ms) => { const h = setTimeout(fn, ms); /** @type {any} */ (h)?.unref?.(); return h; };

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/** Run's switch and limits from the runtime config ({on, seconds, memory_mb, python}), as artifact_run.js reads them. */
function settings() {
  const found = appState.get("config")?.artifact_run;
  return { on: found?.on !== false, seconds: Number(found?.seconds) || 60, memoryMb: Number(found?.memory_mb) || 1024,
    python: found ? found.python !== false : true };
}

/** A person's click reached this window just now (a click in the page's frame activates its ancestors too). @param {any} bridge */
function activated(bridge) {
  if (typeof bridge.userActivated === "function") return !!bridge.userActivated();
  const activation = /** @type {any} */ (globalThis.navigator)?.userActivation;
  return !!(activation && activation.isActive);
}

class PageRun {
  /** @param {any} bridge */
  constructor(bridge) {
    this.bridge = bridge;
    this.pageNonce = bridge.nonce;
    /** @type {any} */
    this.runner = null;
    this.run = "";
    this.sent = 0;
    /** @type {any} */
    this.backstop = 0;
    /** @type {any} */
    this.watch = setInterval(() => {                     // the page went: its runner goes too
      if (this.bridge.nonce !== this.pageNonce || this.bridge.frame?.isConnected === false) this.end();
    }, WATCH_MS);
    this.watch?.unref?.();
  }

  /** @param {object} payload */
  send(payload) { this.bridge.command("run", { payload: { ...payload, run: this.run } }); }

  /** One message of the runner, checked, on to the page. @param {any} data */
  receive(data) {
    if (!this.run || !data || typeof data.type !== "string") return;
    const type = data.type;
    const limits = settings();
    if (TEXTS.has(type)) {
      const room = Math.max(0, MAX_TEXT - this.sent);
      const said = text(data.text).slice(0, type === "status" ? 40 : type === "error" ? 4000 : room);
      if (type !== "status" && type !== "error") this.sent += said.length;
      if (said || type === "error") this.send({ type, text: said });
    } else if (type === "image") {
      if (typeof data.png === "string" && /^[A-Za-z0-9+/=]+$/.test(data.png)) this.send({ type, png: data.png });
    } else if (type === "done") {
      this.send({ type, ms: Math.max(0, Number(data.ms) || 0) });
    } else if (type === "limit") {
      this.send({ type, what: data.what === "memory" ? "memory" : "time", seconds: limits.seconds, mb: limits.memoryMb });
    } else if (type === "stopped" || type === "missing") {
      this.send({ type });
    } else return;
    if (ENDS.has(type)) this.finish();
  }

  finish() {
    clearTimeout(this.backstop);
    this.run = "";
  }

  /** @param {string} language @param {string} code @param {string} id */
  async start(language, code, id) {
    if (this.run) this.finish();                      // the runner ends a run still going by itself (runner.js run())
    const limits = settings();
    if (!this.runner) {
      const runner = (this.bridge.browserRunner || frameRunner)(this.bridge);
      try {
        await runner.start((/** @type {any} */ data) => this.receive(data));
      } catch (_) {
        runner.destroy();
        throw refusal(504, t("The runner did not start"));
      }
      this.runner = runner;
    }
    this.run = id;
    this.sent = 0;
    this.backstop = later(() => {
      if (!this.run) return;
      this.send({ type: "limit", what: "time", seconds: limits.seconds, mb: limits.memoryMb });
      this.finish();
      this.drop();
    }, limits.seconds * 1000 + BACKSTOP_MS);
    this.runner.post({ type: "run", language, code, seconds: limits.seconds, memoryMb: limits.memoryMb });
    return { run: id };
  }

  stop() {
    if (!this.run || !this.runner) return { stopped: false };
    const id = this.run;
    this.runner.post({ type: "stop" });
    later(() => {                                        // the runner did not answer: the frame goes
      if (this.run !== id) return;
      this.send({ type: "stopped" });
      this.finish();
      this.drop();
    }, STOP_WAIT_MS);
    return { stopped: true };
  }

  drop() { this.runner?.destroy(); this.runner = null; }

  end() {
    clearInterval(this.watch);
    this.finish();
    this.drop();
    if (runs.get(this.bridge) === this) runs.delete(this.bridge);
  }
}

/**
 * One call of the page's carlegid.run.
 * @param {any} bridge the ArtifactBridge @param {any} info its RuntimeInfo @param {string} method @param {Record<string, any>} params
 */
export async function runCall(bridge, info, method, params) {
  if (text(info?.kind) !== "code") throw refusal(403, t("Only a code AppliCE runs its snippet in the page"));
  const limits = settings();
  let current = runs.get(bridge);
  if (current && current.pageNonce !== bridge.nonce) { current.end(); current = undefined; }      // an earlier page's
  switch (method) {
    case "run.state":
      return { on: limits.on, python: limits.on && limits.python, seconds: limits.seconds, memory_mb: limits.memoryMb };
    case "run.stop":
      return current ? current.stop() : { stopped: false };
    case "run.start": {
      if (!limits.on) throw refusal(403, t("Run is turned off on this CarlEgid"));
      const language = text(params.language);
      if (!LANGUAGES.includes(language)) throw refusal(400, t("Only Python and JavaScript run in the page"));
      if (!activated(bridge)) throw refusal(403, t("Run starts only from a click in the page"));
      if (language === "python" && !limits.python) throw refusal(409, t("Python is not installed here yet"));
      const id = text(params.run).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || `r${Date.now().toString(36)}`;
      if (!current) { current = new PageRun(bridge); runs.set(bridge, current); }
      return current.start(language, text(params.code).slice(0, MAX_CODE), id);
    }
    default: throw refusal(400, t("Unknown call"));
  }
}
