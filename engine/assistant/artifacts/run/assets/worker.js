/*
 * CarlEgid's code runner worker (docs/ARTIFACTS.md §7 "Run"): made by runner.js from a blob, so the runner page's
 * policy applies (no connection but the Pyodide folder). self.CARLEGID_RUN = {pyodide: the folder's address,
 * memoryBytes}. In: {type: "run", language, code, seconds}. Out: status / stdout / stderr / image / result / done /
 * error / limit (runner.js checks and caps them).
 *
 * Python: the local Pyodide, loaded once per worker; the packages the code imports come from the same folder
 * (pyodide-lock.json), each run in a fresh namespace; matplotlib draws with Agg and every figure (plt.show() or left
 * open at the end) goes out as a PNG. Pyodide reads an "interrupt buffer" while Python runs: ours answers SIGINT
 * (KeyboardInterrupt) once the run is over its time or its WebAssembly memory over memoryBytes, so a long or greedy
 * run ends with a clear message; runner.js still ends the whole worker a moment later if the code ignores it.
 * JavaScript: evaluated in this worker (no DOM), console.* captured, a top-level await allowed, the last value shown.
 * A CodiCEBook's browser kernel: {type: "warm"} loads Python only; {type: "cell", code, name, seconds} runs one cell
 * through cell.js (loaded from config.runner at the first cell), in ONE namespace kept for the worker's life, under the
 * same time and memory monitor; a cell stopped by its time limit keeps the variables (Python's KeyboardInterrupt).
 */
(function () {
  "use strict";
  var config = self.CARLEGID_RUN || {};
  var post = function (message) { self.postMessage(message); };
  var pyodide = null, startedAt = 0, deadline = 0, reason = "", running = false;
  var HELPER = [
    "import base64 as _b64, io as _io, os as _os, sys as _sys",
    "_os.environ['MPLBACKEND'] = 'agg'",
    "def carlegid_figures():",
    "    if 'matplotlib.pyplot' not in _sys.modules:",
    "        return []",
    "    plt = _sys.modules['matplotlib.pyplot']",
    "    out = []",
    "    for number in plt.get_fignums():",
    "        buffer = _io.BytesIO()",
    "        plt.figure(number).savefig(buffer, format='png', dpi=110, bbox_inches='tight')",
    "        out.append(_b64.b64encode(buffer.getvalue()).decode('ascii'))",
    "    plt.close('all')",
    "    return out",
    "def carlegid_patch_show(emit):",
    "    import matplotlib",
    "    matplotlib.use('agg')",
    "    import matplotlib.pyplot as plt",
    "    def show(*args, **kwargs):",
    "        for png in carlegid_figures():",
    "            emit(png)",
    "    plt.show = show",
  ].join("\n");
  var helper = null, cells = null;

  // Pyodide's interrupt buffer, read very often while Python runs (about 200 000 times a second): one read in 64 looks
  // at the clock and the memory; SIGINT is answered once, then again only every RETRIP_MS (Python's own handling of
  // the KeyboardInterrupt must not be interrupted in its turn; code that swallows it meets runner.js's hard stop)
  var RETRIP_MS = 1000, reads = 0, trippedAt = 0;
  var monitor = {};
  Object.defineProperty(monitor, "0", {
    get: function () {
      if (!running || (++reads & 63)) return 0;
      var now = Date.now();
      if (trippedAt && now - trippedAt < RETRIP_MS) return 0;
      var heap = pyodide && pyodide._module && pyodide._module.HEAP8 ? pyodide._module.HEAP8.length : 0;
      if (config.memoryBytes && heap > config.memoryBytes) reason = reason || "memory";
      else if (deadline && now > deadline) reason = reason || "time";
      else return 0;
      trippedAt = now;
      return 2;
    },
    set: function () { /* Pyodide clears it after each read */ },
  });

  async function loadPython() {
    if (pyodide) return pyodide;
    post({ type: "status", text: "loading" });
    importScripts(config.pyodide + "pyodide.js");
    pyodide = await self.loadPyodide({
      indexURL: config.pyodide,
      stdout: function (line) { post({ type: "stdout", text: line + "\n" }); },
      stderr: function (line) { post({ type: "stderr", text: line + "\n" }); },
    });
    pyodide.setInterruptBuffer(monitor);
    helper = pyodide.globals.get("dict")();
    pyodide.runPython(HELPER, { globals: helper });
    return pyodide;
  }

  function emitFigures() {
    var found = helper.get("carlegid_figures")();
    try { found.toJs().forEach(function (png) { post({ type: "image", png: String(png) }); }); }
    finally { found.destroy(); }
  }

  async function python(code) {
    var py = await loadPython();
    post({ type: "status", text: "packages" });
    await py.loadPackagesFromImports(code, {
      messageCallback: function () {}, errorCallback: function (text) { post({ type: "stderr", text: text + "\n" }); },
    });
    if (/\bmatplotlib\b/.test(code)) {
      helper.get("carlegid_patch_show")(function (png) { post({ type: "image", png: String(png) }); });
    }
    post({ type: "status", text: "running" });
    var namespace = py.globals.get("dict")();
    namespace.set("__name__", "__main__");
    var value;
    try {
      running = true;
      value = await py.runPythonAsync(code, { globals: namespace, filename: "snippet.py" });
    } finally {
      running = false;
      namespace.destroy();
    }
    if (value !== undefined && value !== null) {
      var shown = value;
      if (typeof value === "object" && typeof value.toString === "function") {
        shown = py.globals.get("repr")(value);
        if (value.destroy) value.destroy();
      }
      post({ type: "result", text: String(shown) });
    }
    emitFigures();
  }

  function show(value) {
    if (typeof value === "string") return value;
    if (value instanceof Error) return value.stack || String(value);
    try {
      var seen = [];
      var text = JSON.stringify(value, function (key, item) {
        if (typeof item === "bigint") return item.toString() + "n";
        if (typeof item === "function") return "[Function " + (item.name || "anonymous") + "]";
        if (item && typeof item === "object") {
          if (seen.indexOf(item) >= 0) return "[Circular]";
          seen.push(item);
        }
        return item;
      }, 2);
      return text === undefined ? String(value) : text;
    } catch (_) { return String(value); }
  }

  function captureConsole() {
    var out = function (type) {
      return function () { post({ type: type, text: Array.prototype.map.call(arguments, show).join(" ") + "\n" }); };
    };
    ["log", "info", "debug", "trace"].forEach(function (name) { self.console[name] = out("stdout"); });
    ["warn", "error"].forEach(function (name) { self.console[name] = out("stderr"); });
    self.console.table = function (rows) { post({ type: "stdout", text: show(rows) + "\n" }); };
    self.console.dir = self.console.log;
  }

  async function javascript(code) {
    captureConsole();
    post({ type: "status", text: "running" });
    var value;
    try {
      value = (0, eval)(code);
    } catch (error) {
      if (!(error instanceof SyntaxError) || !/await/.test(String(error.message) + code)) throw error;
      var Async = Object.getPrototypeOf(async function () {}).constructor;
      value = await new Async(code)();
    }
    if (value && typeof value.then === "function") value = await value;
    if (value !== undefined) post({ type: "result", text: show(value) });
  }

  /** A Python traceback without Pyodide's own frames: from the first frame of the snippet on. */
  function cleanTraceback(text) {
    var lines = String(text).split("\n");
    var first = lines.findIndex(function (line) { return line.indexOf('File "snippet.py"') >= 0; });
    return first > 0 ? ["Traceback (most recent call last):"].concat(lines.slice(first)).join("\n") : String(text);
  }

  // asyncio fails the run with our KeyboardInterrupt AND raises it again out of the event loop (Task.__step re-raises
  // KeyboardInterrupt): the run's own failure already says which limit stopped it, so that copy is not an uncaught
  // error of the runner page (live 2026-12-13: a traceback in the console at every time limit)
  function ours(text) { return Boolean(trippedAt) && /KeyboardInterrupt/.test(String(text || "")); }
  self.addEventListener("error", function (event) { if (ours(event.message)) event.preventDefault(); });
  self.addEventListener("unhandledrejection", function (event) {
    var why = event.reason;
    if (ours(why && (why.message || why))) event.preventDefault();
  });

  function cellMode() {
    if (!cells) {
      importScripts(config.runner + "cell.js");
      cells = self.CarlEgidCell({ post: post, imports: config.imports || {}, limited: function () { return reason; },
                                  running: function (on) { running = on; } });
    }
    return cells;
  }

  async function step(data) {
    if (data.type === "warm") await loadPython();
    else if (data.type === "cell") await cellMode().run(await loadPython(), String(data.code || ""), String(data.name || "cell"));
    else if (data.language === "python") await python(String(data.code || ""));
    else await javascript(String(data.code || ""));
  }

  self.onmessage = async function (event) {
    var data = event.data || {};
    if (data.type !== "run" && data.type !== "cell" && data.type !== "warm") return;
    reason = "";
    trippedAt = 0;
    startedAt = Date.now();
    deadline = startedAt + Math.max(1, Number(data.seconds) || 60) * 1000;
    try {
      await step(data);
      if (reason) { post({ type: "limit", what: reason }); return; }      // a cell catches its KeyboardInterrupt
      post({ type: "done" });
    } catch (error) {
      if (reason) { post({ type: "limit", what: reason }); return; }
      var text = String(error && (error.message || error.stack) || error);
      post({ type: "error", text: data.language === "python" || data.type !== "run" ? cleanTraceback(text) : text });
    }
  };
})();
