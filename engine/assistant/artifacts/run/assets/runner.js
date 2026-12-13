/*
 * CarlEgid's code runner page (docs/ARTIFACTS.md §7 "Run"), framed by the interface in an opaque sandbox.
 *
 * Address: /a/_run/runner.html#n=<nonce>&p=<the interface's origin>. Messages, both ways {carlegidRun: 1, nonce, type}:
 *   from the interface   run {language: "python" | "javascript", code, seconds, memoryMb} · stop
 *   to the interface     ready {python} · status {text} · stdout / stderr {text} · image {png: base64} ·
 *                        result {text} · done {ms} · error {text} · limit {what: "time" | "memory", ms} ·
 *                        stopped · missing {fetch}
 * One run at a time, in a Web Worker made from a blob (so it inherits this page's policy: connections to the Pyodide
 * folder only); the worker is ended at Stop, at the time limit and when the worker breaks. The worker is kept between
 * the runs of the same language (Python stays loaded); its messages are checked and capped before they go on.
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
  var MAX_TEXT = 1024 * 1024, MAX_IMAGES = 24, MAX_IMAGE = 8 * 1024 * 1024, GRACE_MS = 1500;
  var TYPES = { status: 1, stdout: 1, stderr: 1, image: 1, result: 1, done: 1, error: 1, limit: 1 };
  var worker = null, language = "", timer = 0, started = 0, textSent = 0, images = 0, running = false;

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

  function relay(event) {
    var data = event.data;
    if (!data || typeof data !== "object" || !TYPES[data.type] || !running) return;
    var type = data.type;
    if (type === "image") {
      var png = typeof data.png === "string" ? data.png : "";
      if (images >= MAX_IMAGES || png.length > MAX_IMAGE || !/^[A-Za-z0-9+/=]+$/.test(png)) return;
      images += 1;
      tell({ type: "image", png: png });
      return;
    }
    if (type === "limit") {
      var what = data.what === "memory" ? "memory" : "time";
      end();
      tell({ type: "limit", what: what, ms: Date.now() - started });
      return;
    }
    var text = String(data.text == null ? "" : data.text);
    if (type === "stdout" || type === "stderr" || type === "result") {
      if (textSent >= MAX_TEXT) return;
      text = text.slice(0, MAX_TEXT - textSent);
      textSent += text.length;
    } else text = text.slice(0, 4000);
    if (type === "done" || type === "error") finish();
    tell(type === "done" ? { type: "done", ms: Date.now() - started } : { type: type, text: text });
  }

  function makeWorker(config) {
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
    var wanted = data.language === "python" ? "python" : "javascript";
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
    // the worker stops a long Python run itself a little before (KeyboardInterrupt); this is the hard stop
    timer = setTimeout(function () {
      if (!running) return;
      end();
      tell({ type: "limit", what: "time", ms: Date.now() - started });
    }, seconds * 1000 + GRACE_MS);
    worker.postMessage({ type: "run", language: wanted, code: String(data.code || ""), seconds: seconds });
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== parent || !data || data.carlegidRun !== 1 || data.nonce !== nonce) return;
    if (data.type === "run") run(data);
    else if (data.type === "stop") {
      var was = running;
      end();
      if (was) tell({ type: "stopped" });
    }
  });
  tell({ type: "ready", python: hasPython });
})();
