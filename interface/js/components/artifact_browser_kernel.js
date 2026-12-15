/**
 * A CodiCEBook's browser kernel (carlegid.kernel.browser, engine/assistant/artifacts/runtime/browser_kernel.py): the
 * notebook's Python cells run in THIS browser, on the Run panel's own runner (engine/assistant/artifacts/run/assets:
 * runner.html in an opaque sandbox on the artifacts origin, its Pyodide worker, cell.js for one cell). Nothing runs on
 * the machine, so nothing asks the owner's permission, and any viewer may run it: still never by itself, only the
 * page's Run (the viewer's click) calls exec.
 *
 *   browserCall(bridge, info, {op, ...})   op: open {language} (the engine's kernel.state says whether the browser
 *            kernel is on, the notebook's Run cells switch on and the local Pyodide there; then the runner frame and Python loaded: "warm") · exec
 *            {cell_id, code} (queued; one cell at a time on ONE warm worker, so the variables stay) · interrupt (Stop:
 *            the worker cannot be interrupted from outside, so the kernel ENDS and its variables are lost, said so) ·
 *            close (Shut down)
 *   endBrowserKernel(bridge, reason)   the page's kernel ended (the notebook's switch turned off)
 *   frameRunner(bridge)      the runner frame (a test gives bridge.browserRunner instead): start(onMessage) ->
 *                            {python}, post(message), destroy()
 *
 * The events go to the page exactly as the machine kernel's (bridge.command("kernel", {payload})), each with backend
 * "browser": queued, busy, stream (batched), output (display_data / execute_result with their MIME bundles, error),
 * clear, done {status, count, seconds, limited}, closed {reason, session}. A module the local copy does not hold is
 * named "not available in the browser kernel"; an IPython magic is named; a cell over its time limit keeps the
 * variables. The OWNER's finished runs are recorded by the engine (POST .../kernel/browser-run, backend "browser").
 * The kernel ends with the page (the bridge's nonce changes or its frame goes) and the runner frame with it.
 */

import { t } from "../i18n/index.js";

const READY_MS = 15000;
const WATCH_MS = 2000;
const FLUSH_MS = 40;
const MAX_RECORD_CHARS = 16 * 1024 * 1024;           // outputs larger than this are recorded without their hashes
/** @type {WeakMap<object, BrowserKernel>} */
const kernels = new WeakMap();

const text = (/** @type {any} */ value) => (value === undefined || value === null ? "" : String(value));
/** A timeout that never keeps node (the interface's tests) alive by itself. */
const later = (/** @type {() => void} */ fn, /** @type {number} */ ms) => { const h = setTimeout(fn, ms); /** @type {any} */ (h)?.unref?.(); return h; };

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/** The page's own hash of a cell's code (applice_kit.js CarlEgidKit.hash: FNV-1a over UTF-16 units, base 36). @param {string} code */
export function codeHash(code) {
  let h = 2166136261;
  for (let i = 0; i < code.length; i++) { h ^= code.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
  return h.toString(36);
}

const token = () => (globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`).replace(/[^A-Za-z0-9]/g, "").slice(0, 24);

/** The runner page in a hidden, opaque frame beside the notebook's own (it goes with the viewer). @param {any} bridge */
export function frameRunner(bridge) {
  /** @type {HTMLIFrameElement|null} */
  let frame = null;
  let handler = (/** @type {any} */ _data) => {};
  const nonce = token();
  const listen = (/** @type {MessageEvent} */ event) => {
    const data = event.data;
    if (!frame || event.source !== frame.contentWindow || !data || data.carlegidRun !== 1 || data.nonce !== nonce) return;
    handler(data);
  };
  return {
    /** @param {(data: any) => void} onMessage */
    async start(onMessage) {
      const { artifactAddress } = await import("./artifacts_api.js");
      return new Promise((resolve, reject) => {
        const timer = later(() => reject(refusal(504, t("The browser kernel did not start"))), READY_MS);
        handler = (data) => {
          if (data.type !== "ready") { onMessage(data); return; }
          clearTimeout(timer);
          resolve({ python: !!data.python });
        };
        window.addEventListener("message", listen);
        frame = document.createElement("iframe");
        frame.setAttribute("sandbox", "allow-scripts");           // opaque: nothing of the interface, nor any artifact
        frame.setAttribute("referrerpolicy", "no-referrer");
        frame.setAttribute("aria-hidden", "true");
        frame.setAttribute("tabindex", "-1");
        frame.title = t("Code runner");
        frame.hidden = true;
        frame.className = "artifact-browser-kernel";
        frame.src = `${artifactAddress(bridge.client, "/a/_run/runner.html")}#n=${nonce}&p=${encodeURIComponent(location.origin)}`;
        (bridge.frame?.parentNode || document.body).appendChild(frame);
      });
    },
    /** @param {object} message */
    post(message) { frame?.contentWindow?.postMessage({ ...message, carlegidRun: 1, nonce }, "*"); },   // origin "null"
    destroy() { window.removeEventListener("message", listen); frame?.remove(); frame = null; },
  };
}

class BrowserKernel {
  /** @param {any} bridge @param {any} info @param {any} state the engine's state.browser */
  constructor(bridge, info, state) {
    this.bridge = bridge;
    this.info = info;
    this.state = state;
    this.session = `b${token()}`;
    this.pageNonce = bridge.nonce;
    this.alive = false;
    this.ended = false;
    /** @type {any[]} */
    this.queue = [];
    /** @type {any} */
    this.current = null;
    this.count = 0;
    /** @type {any} */
    this.runner = null;
    /** @type {{resolve: (value?: any) => void, reject: (error: Error) => void}|null} */
    this.warming = null;
    /** @type {{name: string, text: string}|null} */
    this.pending = null;
    /** @type {any} */
    this.flushTimer = 0;
    /** @type {any} */
    this.watch = 0;
  }

  describe() {
    return { key: "", session: this.session, alive: this.alive, busy: !!this.current || this.queue.length > 0, closed: "",
             where: "browser", name: "pyodide", implementation: "Pyodide", implementation_version: text(this.state.pyodide),
             ipykernel: "", language: "python", language_version: text(this.state.python), network: "off", isolated: true,
             sandbox: "browser", memory_limit_mb: Number(this.state.memory_mb) || 0, cell_limit_s: Number(this.state.seconds) || 0,
             seq: 0, running: this.current ? this.current.id : "", queued: this.queue.map((run) => run.id) };
  }

  /** @param {object} payload */
  send(payload) { this.bridge.command("kernel", { payload: { ...payload, backend: "browser" } }); }

  limits() { return { seconds: Number(this.state.seconds) || 60, memoryMb: Number(this.state.memory_mb) || 1024 }; }

  async start() {
    this.runner = (this.bridge.browserRunner || frameRunner)(this.bridge);
    const ready = await this.runner.start((/** @type {any} */ data) => this.receive(data));
    if (!ready.python) { this.end(""); throw refusal(409, text(this.state.reason) || t("Python is not installed here yet")); }
    await new Promise((resolve, reject) => {
      this.warming = { resolve, reject };
      this.runner.post({ type: "warm", ...this.limits() });
    }).catch((error) => { this.end(""); throw error; });
    this.alive = true;
    this.watch = setInterval(() => {                           // the page went: its kernel goes too, silently
      if (this.bridge.nonce !== this.pageNonce || this.bridge.frame?.isConnected === false) this.end("", false);
    }, WATCH_MS);
    this.watch?.unref?.();
  }

  /** @param {string} cell @param {string} code */
  exec(cell, code) {
    if (!this.alive) throw refusal(409, t("The kernel is not running: run the cell again to start it"));
    const run = { id: `r${token()}`, cell, code, hash: codeHash(code), outputs: [], clearNext: false, error: "",
                  started: 0, count: null, limited: false };
    this.queue.push(run);
    this.send({ kind: "queued", run: run.id, cell, code_hash: run.hash });
    later(() => this.pump(), 0);
    return { run: run.id, cell, code_hash: run.hash, session: this.session };
  }

  pump() {
    if (!this.alive || this.current || !this.queue.length) return;
    const run = this.current = this.queue.shift();
    this.count += 1;
    run.count = this.count;
    run.started = Date.now();
    this.send({ kind: "busy", run: run.id, cell: run.cell });
    this.runner.post({ type: "cell", code: run.code, name: `In[${run.count}]`, ...this.limits() });
  }

  /** @param {any} run @param {any} output */
  keep(run, output) {
    if (run.clearNext) { run.outputs = []; run.clearNext = false; }
    const last = run.outputs[run.outputs.length - 1];
    if (output.output_type === "stream" && last && last.output_type === "stream" && last.name === output.name) last.text += output.text;
    else run.outputs.push(output);
  }

  flush() {
    clearTimeout(this.flushTimer);
    this.flushTimer = 0;
    const pending = this.pending, run = this.current;
    this.pending = null;
    if (!pending || !run) return;
    this.keep(run, { output_type: "stream", name: pending.name, text: pending.text });
    this.send({ kind: "stream", run: run.id, cell: run.cell, name: pending.name, text: pending.text });
  }

  /** @param {string} name @param {string} value */
  stream(name, value) {
    if (this.pending && this.pending.name !== name) this.flush();
    this.pending = this.pending || { name, text: "" };
    this.pending.text += value;
    if (!this.flushTimer) this.flushTimer = later(() => this.flush(), FLUSH_MS);
  }

  /** @param {any} output */
  output(output) {
    const run = this.current;
    this.flush();
    if (!run) return;
    this.keep(run, output);
    if (output.output_type === "error") run.error = text(output.ename) || "Error";
    this.send({ kind: "output", run: run.id, cell: run.cell, output });
  }

  /** The runner's messages (runner.js has checked and capped them). @param {any} data */
  receive(data) {
    if (this.warming) {
      const warming = this.warming;
      if (data.type === "done") { this.warming = null; warming.resolve(); }
      else if (data.type === "error" || data.type === "limit" || data.type === "missing") {
        this.warming = null;
        warming.reject(refusal(500, data.type === "error" ? text(data.text) : t("The browser kernel did not start")));
      }
      return;
    }
    const run = this.current;
    if (!run) return;
    switch (data.type) {
      case "stdout": case "stderr": this.stream(data.type, text(data.text)); break;
      case "cut": this.stream("stderr", `\n${t("… output cut here: over 1 MB of text")}\n`); break;
      case "display": this.output(data.result
        ? { output_type: "execute_result", data: data.data, metadata: data.metadata || {}, execution_count: run.count }
        : { output_type: "display_data", data: data.data, metadata: data.metadata || {} }); break;
      case "clear":
        this.flush();
        if (data.wait) run.clearNext = true; else run.outputs = [];
        this.send({ kind: "clear", run: run.id, cell: run.cell, wait: !!data.wait });
        break;
      case "pyerror": this.output(this.failure(data)); break;
      case "error": this.output({ output_type: "error", ename: "Error", evalue: text(data.text), traceback: [text(data.text)] }); this.done(run); break;
      case "done": this.done(run); break;
      case "limit": this.limited(run, data); break;
      default: break;
    }
  }

  /** A Python error as Jupyter's; a missing module and a magic named in words. @param {any} data */
  failure(data) {
    const trace = Array.isArray(data.traceback) ? data.traceback.map(text) : [];
    if (data.magic) {
      return { output_type: "error", ename: "NotImplementedError", traceback: [text(data.evalue)],
               evalue: t("Line {n}: IPython magics and shell commands (% and !) do not run in the browser kernel", { n: data.magic }) };
    }
    if (data.missing) {                                  // said in the cell's own last line, then what there is
      const packages = Object.keys(this.state.packages || {}).join(", "), ename = text(data.ename) || "ModuleNotFoundError";
      const evalue = t("No module named '{name}': not available in the browser kernel", { name: data.missing });
      const kept = trace.length && trace[trace.length - 1].startsWith(ename) ? trace.slice(0, -1) : trace;
      return { output_type: "error", ename, evalue, traceback: kept.concat([`${ename}: ${evalue}`,
        t("The browser kernel has only the packages of the local Pyodide copy: {packages}. Nothing is downloaded.", { packages })]) };
    }
    return { output_type: "error", ename: text(data.ename), evalue: text(data.evalue), traceback: trace };
  }

  /** A cell over its time (kept: Python stopped it, the variables stay) or its memory (the worker ended). @param {any} run @param {any} data */
  limited(run, data) {
    const seconds = this.limits().seconds, memory = data.what === "memory";
    if (data.kept) {
      run.limited = true;
      this.output({ output_type: "error", ename: "KeyboardInterrupt", traceback: [],
                    evalue: t("Stopped: over the time limit ({seconds} s); the variables are kept", { seconds }) });
      this.done(run);
      return;
    }
    const reason = memory ? t("The browser kernel was ended: over {mb} MB of memory; its variables are lost", { mb: this.limits().memoryMb })
      : t("The browser kernel was ended: over the time limit; its variables are lost");
    run.limited = !memory;                                    // the page says "Stopped by the time limit" for these
    this.output({ output_type: "error", ename: memory ? "MemoryError" : "KeyboardInterrupt", evalue: reason, traceback: [] });
    this.done(run, memory ? "dead" : "interrupted");
    this.end(reason);
  }

  /** @param {any} run @param {string} [recorded] the record's status when it is not the run's own */
  done(run, recorded = "") {
    if (this.current !== run) return;
    this.flush();
    const seconds = Math.round((Date.now() - run.started) / 10) / 100;
    const status = run.error ? "error" : "ok";
    this.send({ kind: "done", run: run.id, cell: run.cell, status, count: run.count, seconds, total: 0, limited: run.limited });
    this.record(run, recorded || (run.limited ? "interrupted" : status), seconds);
    this.current = null;
    later(() => this.pump(), 0);
  }

  /** The owner's run, recorded by the engine (backend "browser"); never awaited, never in the way. @param {any} run @param {string} status @param {number} seconds */
  record(run, status, seconds) {
    if (!this.state.records || !this.info?.viewer?.is_owner) return;
    const outputs = JSON.stringify(run.outputs).length > MAX_RECORD_CHARS ? null : run.outputs;
    const body = { run: run.id, session: this.session, cell: run.cell, code: run.code, status, seconds, count: run.count,
                   error: run.error, limited: run.limited, outputs };
    const call = this.bridge.call(`/api/artifacts/${encodeURIComponent(this.bridge.artifactId)}/runtime/kernel/browser-run`, { method: "POST", body });
    Promise.resolve(call).catch(() => null);
  }

  /** The kernel ends: the worker and its frame go, a running cell is recorded as stopped. @param {string} reason @param {boolean} [tell] */
  end(reason, tell = true) {
    if (this.ended) return;
    this.ended = true;
    this.alive = false;
    clearInterval(this.watch);
    this.flush();
    const run = this.current;
    if (run && run.started) this.record(run, "dead", Math.round((Date.now() - run.started) / 10) / 100);
    this.current = null;
    this.queue = [];
    if (this.warming) { this.warming.reject(refusal(409, reason || t("The browser kernel did not start"))); this.warming = null; }
    this.runner?.destroy();
    if (kernels.get(this.bridge) === this) kernels.delete(this.bridge);
    if (tell) this.send({ kind: "closed", reason, session: this.session });
  }
}

/**
 * This page's browser kernel ended now (its notebook's Run cells switch turned off): the worker and its frame go.
 * @param {any} bridge @param {string} reason @returns {boolean} one was running
 */
export function endBrowserKernel(bridge, reason) {
  const kernel = kernels.get(bridge);
  if (kernel) kernel.end(reason);
  return !!kernel;
}

/**
 * One call of the page's carlegid.kernel.browser.
 * @param {any} bridge the ArtifactBridge @param {any} info its RuntimeInfo @param {Record<string, any>} params
 */
export async function browserCall(bridge, info, params) {
  let kernel = kernels.get(bridge);
  if (kernel && kernel.pageNonce !== bridge.nonce) { kernel.end("", false); kernel = undefined; }    // an earlier page's
  switch (text(params.op)) {
    case "open": {
      if (kernel && kernel.alive) return kernel.describe();
      if ((text(params.language) || "python") !== "python") throw refusal(403, t("Only Python cells run in the browser"));
      const state = await bridge.call(`/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime/kernel`);
      const browser = (state && state.browser) || {};
      if (!browser.on) throw refusal(403, text(browser.reason) || t("Running CodiCEBook cells in the browser is off on this CarlEgid (Settings: interface.notebook_browser_kernel)"));
      if (!state.switch || !state.switch.on) throw refusal(403, t("Running cells is switched off for this CodiCEBook: its owner turns it on with the Run cells switch in its header"));
      if (!browser.ready) throw refusal(409, text(browser.reason));
      kernel = new BrowserKernel(bridge, info, browser);
      kernels.set(bridge, kernel);
      try { await kernel.start(); } catch (error) { kernel.end("", false); throw error; }
      return kernel.describe();
    }
    case "exec":
      if (!kernel) throw refusal(409, t("The kernel is not running: run the cell again to start it"));
      return kernel.exec(text(params.cell_id).slice(0, 80), text(params.code).slice(0, 1000000));
    case "interrupt":
      if (!kernel) return { alive: false, where: "browser" };
      if (kernel.current || kernel.queue.length) kernel.end(t("Stopped: the browser kernel was ended, its variables are lost"));
      return kernel.describe();
    case "close":
      if (kernel) kernel.end("");
      return { closed: !!kernel };
    default: throw refusal(400, t("Unknown call"));
  }
}
