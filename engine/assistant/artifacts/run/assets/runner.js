/*
 * CarlEgid's code runner page (docs/ARTIFACTS.md §7 "Run"), framed by the interface in an opaque sandbox.
 *
 * Address: /a/_run/runner.html#n=<nonce>&p=<the interface's origin>. Messages, both ways {carlegidRun: 1, nonce, type}:
 *   from the interface   run {language: "python" | "javascript", code, seconds, memoryMb} · stop
 *                        a CodiCEBook's browser kernel: warm {seconds, memoryMb} (Python loaded, nothing run) ·
 *                        cell {code, name, seconds, memoryMb} (one cell, the variables kept between cells)
 *   to the interface     ready {python} · status {text} · stdout / stderr {text} · image {png: base64} ·
 *                        result {text} · done {ms} · error {text} · limit {what: "time" | "memory", ms, kept} ·
 *                        stopped · missing {fetch}; for a cell also display {data, metadata, result} ·
 *                        clear {wait} · pyerror {ename, evalue, traceback, missing, magic} · cut {chars} (the
 *                        text after the first MB of a cell is not sent; said once)
 * One run at a time, in a Web Worker made from a blob (so it inherits this page's policy: connections to the Pyodide
 * folder only); the worker is ended at Stop, at the time limit and when the worker breaks. The worker is kept between
 * the runs of the same language (Python stays loaded); its messages are checked and capped before they go on.
 * A cell over its time limit that Python stopped itself keeps the worker (kept: true, the variables stay); the memory
 * limit, Stop and the hard stop end it.
 */
(function () {
  "use strict";
  var params = new URLSearchParams(String(location.hash || "").slice(1));
  var nonce = params.get("n") || "";
  var target = params.get("p") || "";
  var root = document.documentElement;
  var origin = new URL(location.href).origin;
  var pyodideAt = origin + (root.getAttribute("data-pyodide") || "/a/_pyodide/");
  var hasPython = root.getAttribute("data-ready") === "1";
  var imports = {};
  try { imports = JSON.parse(root.getAttribute("data-imports") || "{}") || {}; } catch (_) { imports = {}; }
  var MAX_TEXT = 1024 * 1024, MAX_IMAGES = 24, MAX_IMAGE = 8 * 1024 * 1024, GRACE_MS = 1500;
  var MAX_DISPLAYS = 64, MAX_DISPLAY = 8 * 1024 * 1024, MAX_META = 4096;
  var TYPES = { status: 1, stdout: 1, stderr: 1, image: 1, result: 1, done: 1, error: 1, limit: 1, display: 1, clear: 1, pyerror: 1 };
  var MIME = /^[a-z]+\/[A-Za-z0-9.+-]{1,100}$/, MODULE = /^[A-Za-z_][A-Za-z0-9_]{0,99}$/;
  var worker = null, language = "", timer = 0, started = 0, textSent = 0, images = 0, displays = 0, running = false;
  var celled = false;

  function tell(message) {
    if (!target || !/^https?:\/\//.test(target)) return;
    message.carlegidRun = 1;
    message.nonce = nonce;
    parent.postMessage(message, target);
  }

  function end() {
    if (worker) worker.terminate();
    worker = null;
    language = "";
    clearTimeout(timer);
    running = false;
  }

  function finish() {
    clearTimeout(timer);
    running = false;
  }

  /** A cell's MIME bundle, checked: known-shaped types, strings (JSON for application/json), capped. */
  function bundle(data) {
    var found = data && typeof data.data === "object" && data.data ? data.data : null;
    if (!found || displays >= MAX_DISPLAYS) return null;
    var kept = {}, size = 0, count = 0;
    Object.keys(found).forEach(function (mime) {
      var value = found[mime];
      if (count >= 16 || !MIME.test(mime)) return;
      if (typeof value !== "string") { if (mime !== "application/json") return; value = JSON.parse(JSON.stringify(value)); }
      size += typeof value === "string" ? value.length : JSON.stringify(value).length;
      kept[mime] = value;
      count += 1;
    });
    if (!count || size > MAX_DISPLAY) return null;
    var meta = data.metadata && typeof data.metadata === "object" ? data.metadata : {};
    if (JSON.stringify(meta).length > MAX_META) meta = {};
    displays += 1;
    return { type: "display", data: kept, metadata: meta, result: !!data.result };
  }

  function pyerror(data) {
    var trace = Array.isArray(data.traceback) ? data.traceback.slice(0, 200).map(function (line) { return String(line).slice(0, 2000); }) : [];
    var missing = typeof data.missing === "string" && MODULE.test(data.missing) ? data.missing : "";
    return { type: "pyerror", ename: String(data.ename || "Error").slice(0, 200), evalue: String(data.evalue || "").slice(0, 4000),
             traceback: trace, missing: missing, magic: Math.max(0, Math.floor(Number(data.magic) || 0)) };
  }

  function relay(event) {
    var data = event.data;
    if (!data || typeof data !== "object" || !TYPES[data.type] || !running) return;
    var type = data.type;
    if (type === "display") { var shown = bundle(data); if (shown) tell(shown); return; }
    if (type === "clear") { tell({ type: "clear", wait: !!data.wait }); return; }
    if (type === "pyerror") { tell(pyerror(data)); return; }
    if (type === "image") {
      var png = typeof data.png === "string" ? data.png : "";
      if (images >= MAX_IMAGES || png.length > MAX_IMAGE || !/^[A-Za-z0-9+/=]+$/.test(png)) return;
      images += 1;
      tell({ type: "image", png: png });
      return;
    }
    if (type === "limit") {
      var what = data.what === "memory" ? "memory" : "time";
      var kept = celled && what === "time";           // Python stopped the cell itself: the namespace is intact
      if (kept) finish(); else end();
      tell({ type: "limit", what: what, ms: Date.now() - started, kept: kept });
      return;
    }
    var text = String(data.text == null ? "" : data.text);
    if (type === "stdout" || type === "stderr" || type === "result") {
      if (textSent >= MAX_TEXT) return;
      text = text.slice(0, MAX_TEXT - textSent);
      textSent += text.length;
      if (celled && textSent >= MAX_TEXT) { tell({ type: type, text: text }); tell({ type: "cut", chars: MAX_TEXT }); return; }
    } else text = text.slice(0, 4000);
    if (type === "done" || type === "error") finish();
    tell(type === "done" ? { type: "done", ms: Date.now() - started } : { type: type, text: text });
  }

  function makeWorker(config) {
    config.runner = origin + "/a/_run/";
    config.imports = imports;
    var source = "self.CARLEGID_RUN=" + JSON.stringify(config) + ";importScripts(" +
      JSON.stringify(origin + "/a/_run/worker.js") + ");";
    var url = URL.createObjectURL(new Blob([source], { type: "text/javascript" }));
    var made = new Worker(url);
    made.onmessage = relay;
    made.onerror = function (event) {
      event.preventDefault();
      var wasRunning = running;
      end();
      if (wasRunning) tell({ type: "error", text: String(event.message || "The runner stopped (out of memory?)") });
    };
    return made;
  }

  function run(data) {
    celled = data.type === "cell" || data.type === "warm";
    var wanted = celled || data.language === "python" ? "python" : "javascript";
    if (wanted === "python" && !hasPython) {
      tell({ type: "missing", fetch: root.getAttribute("data-fetch") || "" });
      return;
    }
    if (running) end();
    var seconds = Math.max(1, Math.min(600, Number(data.seconds) || 60));
    var memory = Math.max(64, Math.min(4000, Number(data.memoryMb) || 1024));
    if (!worker || language !== wanted) {
      end();
      try {
        worker = makeWorker({ pyodide: pyodideAt, memoryBytes: memory * 1024 * 1024 });
      } catch (error) {
        tell({ type: "error", text: "The browser refused the runner: " + String(error && error.message || error) });
        return;
      }
      language = wanted;
    }
    running = true;
    started = Date.now();
    textSent = 0;
    images = 0;
    displays = 0;
    // the worker stops a long Python run itself a little before (KeyboardInterrupt); this is the hard stop
    timer = setTimeout(function () {
      if (!running) return;
      end();
      tell({ type: "limit", what: "time", ms: Date.now() - started, kept: false });
    }, seconds * 1000 + GRACE_MS);
    if (celled) worker.postMessage({ type: data.type, code: String(data.code || ""), name: String(data.name || "cell").slice(0, 40), seconds: seconds });
    else worker.postMessage({ type: "run", language: wanted, code: String(data.code || ""), seconds: seconds });
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== parent || !data || data.carlegidRun !== 1 || data.nonce !== nonce) return;
    if (data.type === "run" || data.type === "cell" || data.type === "warm") run(data);
    else if (data.type === "stop") {
      var was = running;
      end();
      if (was) tell({ type: "stopped" });
    }
  });
  tell({ type: "ready", python: hasPython });
})();
