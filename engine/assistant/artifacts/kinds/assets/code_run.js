// The code kind's Run and Preview (kinds/code.py), loaded at the first press from _build/code-run.<sha>.js
// (edit_kit.on_demand, its labels in window.CarlEgidDemandTexts; the html export carries it inline). Nothing here
// runs on page load, and nothing ever runs on the computer that serves the page.
//
//   CarlEgidCodeRun.press(tool, main, source)    a reader's Run / Preview button: opens (or closes) its panel
//   CarlEgidCodeRun.preview(host, mdSrc) -> {show(previewer, code), destroy()}
//        a srcdoc iframe with sandbox="allow-scripts" for HTML and SVG and sandbox="" (no script at all) for Markdown
//        and CSS, never allow-same-origin: an opaque origin that reaches nothing of this page. Its own CSP
//        (default-src 'none' plus inline script / style, pictures from data: / blob:) comes on top of the page's,
//        which it inherits (connect-src 'none', frame-src 'none': no request, no navigation away). show() again
//        draws the new code (the editor calls it as you type, debounced: SHOW_MS)
//   CarlEgidCodeRun.output(host) -> {run(runner, code), stop(), destroy()}
//        Python (the local Pyodide) and JavaScript through the runtime bridge (carlegid.run): the interface runs them
//        in the Run panel's opaque worker (connections to the Pyodide folder only, so pyfetch and micropip reach
//        nothing; a time and a memory limit; Stop ends the worker) and sends the output back: stdout, stderr, the
//        last value and figures, written here as text and pictures, never as markup. Without the bridge (an export,
//        the page opened alone) or without the local Pyodide it says so and runs nothing.
//   CarlEgidCodeRun.runner(ext), .previewer(ext)   what a file extension gets ("" for nothing)
(function (root) {
  "use strict";
  var Kit = root.CarlEgidKit;
  var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
  var own = (root.CarlEgidDemandTexts || {})[lang] || {};
  var RUNNERS = { py: "python", js: "javascript", mjs: "javascript", cjs: "javascript" };
  var PREVIEWS = { html: "html", htm: "html", svg: "svg", md: "markdown", markdown: "markdown", css: "css" };
  var POLICY = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; " +
    "media-src data: blob:; font-src data:; form-action 'none'; base-uri 'none'";
  var SHOW_MS = 300, MAX_SHOWN = 1024 * 1024;
  var SAMPLE = "<h1>Heading</h1><h2>A smaller heading</h2><p>A paragraph with <a href=\"#\">a link</a>, <strong>bold</strong> " +
    "and <em>italic</em> words, and <code>code</code>.</p><ul><li>One</li><li>Two</li></ul>" +
    "<p><button type=\"button\">Button</button> <input placeholder=\"Input\"></p>" +
    "<table><tr><th>Name</th><th>Value</th></tr><tr><td>A</td><td>1</td></tr></table>" +
    "<blockquote>A quotation.</blockquote>";
  var READING = "<style>body{font:16px/1.6 system-ui,sans-serif;color:#1a1a1a;background:#fff;margin:0;padding:16px 20px;" +
    "max-width:46rem}pre,code{font-family:ui-monospace,Menlo,Consolas,monospace;background:#f2f1ee}pre{padding:10px;" +
    "overflow:auto}img{max-width:100%}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px}</style>";

  function t(text, params) {
    var out = own[text] || (Kit ? Kit.t(text) : text);
    return out.replace(/\{(\w+)\}/g, function (whole, name) {
      return params && Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole;
    });
  }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function button(label, onclick, cls) {
    var node = el("button", cls || "", label);
    node.type = "button";
    node.addEventListener("click", onclick);
    return node;
  }
  function extension(path) { var at = String(path || "").lastIndexOf("."); return at < 0 ? "" : path.slice(at + 1).toLowerCase(); }

  var styled = false;
  function style() {
    if (styled) return;
    styled = true;
    var css = document.createElement("style");
    css.textContent = [
      "main.code.cr-split .code-body{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start}",
      "@media (max-width:900px){main.code.cr-split .code-body{grid-template-columns:minmax(0,1fr)}}",
      ".cr-panel{border:1px solid var(--border);border-radius:10px;background:var(--surface);overflow:hidden;margin-top:12px}",
      "main.code.cr-split .cr-preview{margin-top:0;position:sticky;top:12px}",
      ".cr-bar{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:6px 10px;border-bottom:1px solid var(--border)}",
      ".cr-bar strong{font-size:.9em}.cr-grow{flex:1}.cr-bar button{padding:.2em .7em;font-size:.85em}",
      ".cr-note,.cr-status{font-size:.82em;color:var(--muted)}",
      ".cr-status[data-tone=error],.cr-out .cr-stderr{color:color-mix(in srgb,var(--s8) 70%,var(--ink))}",
      ".cr-status[data-tone=ok]{color:color-mix(in srgb,var(--s6) 70%,var(--ink))}",
      ".cr-frame{display:block;width:100%;height:min(70vh,560px);border:0;background:#fff}",
      ".cr-panel.cr-running .cr-bar{background:linear-gradient(90deg,color-mix(in srgb,var(--accent) 14%,transparent),transparent);" +
        "background-size:200% 100%;animation:cr-busy 1.2s linear infinite}",
      "@keyframes cr-busy{from{background-position:100% 0}to{background-position:-100% 0}}",
      "@media (prefers-reduced-motion:reduce){.cr-panel.cr-running .cr-bar{animation:none}}",
      ".cr-out{max-height:50vh;overflow:auto;padding:8px 12px;font:13px/1.5 ui-monospace,Menlo,Consolas,monospace}",
      ".cr-out pre{margin:0;padding:0;background:none;white-space:pre-wrap;word-break:break-word}",
      ".cr-out .cr-result{color:var(--ink-2)}.cr-out .cr-empty{color:var(--muted);font-style:italic}",
      ".cr-out figure{margin:8px 0}.cr-out img{max-width:100%;background:#fff;border-radius:6px}",
      ".cr-out code{user-select:all}"
    ].join("\n");
    document.head.appendChild(css);
  }

  function panel(cls, title, note, closeLabel, onClose) {
    style();
    var box = el("section", "cr-panel " + cls);
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", title);
    var bar = el("div", "cr-bar");
    bar.appendChild(el("strong", "", title));
    if (note) bar.appendChild(el("span", "cr-note", note));
    var status = el("span", "cr-status");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    bar.appendChild(status);
    bar.appendChild(el("span", "cr-grow"));
    var close = button("✕", onClose, "cr-close");
    close.title = closeLabel;
    close.setAttribute("aria-label", closeLabel);
    bar.appendChild(close);
    box.appendChild(bar);
    return { box: box, bar: bar, status: status, close: close };
  }

  // ----- Preview --------------------------------------------------------------------------------------------------
  function documentOf(previewer, code, marked) {
    var meta = '<meta http-equiv="Content-Security-Policy" content="' + POLICY + '">';
    code = String(code || "").slice(0, MAX_SHOWN);
    if (previewer === "html") {
      var doctype = /^\s*<!doctype[^>]*>/i.exec(code);    // the policy right after it, so the page keeps its mode
      return doctype ? doctype[0] + meta + code.slice(doctype[0].length) : meta + code;
    }
    if (previewer === "svg") {
      return "<!doctype html>" + meta + "<style>html,body{margin:0;height:100%;background:#fff}body{display:grid;" +
        "place-items:center}svg{max-width:100%;max-height:100vh}</style>" + code;
    }
    if (previewer === "css") {
      return "<!doctype html>" + meta + "<style>body{background:#fff;color:#1a1a1a;margin:16px;font-family:system-ui,sans-serif}</style>" +
        "<style>" + code.replace(/<\//g, "<\\/") + "</style>" + SAMPLE;
    }
    if (previewer === "markdown") {
      var html = marked ? marked.parse(code)
        : "<p>" + t("The Markdown preview is not available in this copy").replace(/&/g, "&amp;").replace(/</g, "&lt;") + "</p>";
      return "<!doctype html>" + meta + READING + html;      // no script runs here: sandbox=""
    }
    return "<!doctype html>" + meta;
  }

  function loadMarked(src) {
    if (root.marked) return Promise.resolve(root.marked);
    if (!src) return Promise.resolve(null);
    return new Promise(function (resolve) {
      var script = document.createElement("script");
      script.src = src;
      script.onload = function () { resolve(root.marked || null); };
      script.onerror = function () { resolve(null); };
      document.head.appendChild(script);
    });
  }

  function preview(host, mdSrc, onClose) {
    var parts = panel("cr-preview", t("Preview"), t("In a sandbox, without network"), t("Hide the preview"), function () { onClose(); });
    var frame = null, timer = 0, wanted = null, sandbox = null;
    host.appendChild(parts.box);
    function draw() {
      timer = 0;
      var now = wanted;
      var scripts = now.previewer === "html" || now.previewer === "svg" ? "allow-scripts" : "";
      (now.previewer === "markdown" ? loadMarked(mdSrc) : Promise.resolve(null)).then(function (marked) {
        if (now !== wanted) return;                            // newer code came meanwhile
        if (!frame || sandbox !== scripts) {                  // a sandbox is read when the frame loads: a new frame
          if (frame) frame.remove();
          frame = document.createElement("iframe");
          frame.className = "cr-frame";
          frame.setAttribute("sandbox", scripts);
          frame.setAttribute("referrerpolicy", "no-referrer");
          frame.setAttribute("title", t("Page preview"));
          sandbox = scripts;
          parts.box.appendChild(frame);
        }
        frame.srcdoc = documentOf(now.previewer, now.code, marked);
      });
    }
    return {
      box: parts.box,
      show: function (previewer, code, now) {
        wanted = { previewer: previewer, code: code };
        clearTimeout(timer);
        if (now || !frame) draw(); else timer = setTimeout(draw, SHOW_MS);
      },
      destroy: function () { clearTimeout(timer); parts.box.remove(); }
    };
  }

  // ----- Run ------------------------------------------------------------------------------------------------------
  var listening = false, current = null;
  function bridge() { var g = root.carlegid; return g && g.run && typeof g.run.start === "function" ? g : null; }
  function token() { return "r" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10); }

  function output(host, onClose) {
    var parts = panel("cr-run", t("Output"), "", t("Close the output"), function () { onClose(); });
    var stop = button("■ " + t("Stop"), function () { var g = bridge(); if (g && run.id) g.run.stop().then(null, function () {}); });
    stop.hidden = true;
    parts.bar.insertBefore(stop, parts.close);
    var out = el("div", "cr-out");
    out.setAttribute("role", "log");
    out.setAttribute("aria-label", t("Output"));
    out.tabIndex = 0;
    parts.box.appendChild(out);
    host.appendChild(parts.box);
    var run = { id: "", started: 0, figures: 0, wrote: false };

    function say(text, tone) { parts.status.textContent = text; parts.status.setAttribute("data-tone", tone || ""); }
    function busy(on) { stop.hidden = !on; parts.box.classList.toggle("cr-running", on); }
    function write(kind, text) {
      var last = out.lastElementChild;
      run.wrote = true;
      if (last && last.getAttribute("data-kind") === kind && kind !== "result") last.textContent += text;
      else { var block = el("pre", "cr-" + kind, text); block.setAttribute("data-kind", kind); out.appendChild(block); }
      out.scrollTop = out.scrollHeight;
    }
    function figure(png) {
      run.figures += 1;
      run.wrote = true;
      var box = el("figure"), img = el("img");
      img.src = "data:image/png;base64," + png;
      img.alt = t("Figure {number}", { number: run.figures });
      box.appendChild(img);
      out.appendChild(box);
    }
    function missing() {
      var note = el("div", "cr-missing");
      note.appendChild(el("p", "", t("Python runs offline from a local copy of Pyodide, which is not on this computer yet.")));
      out.appendChild(note);
    }
    function seconds(ms) { return (Math.max(0, Number(ms) || 0) / 1000).toFixed(1); }
    function finish(text, tone) {
      busy(false);
      run.id = "";
      if (!run.wrote) out.appendChild(el("p", "cr-empty", t("No output")));
      say(text, tone);
    }
    function receive(event) {
      if (!event || event.run !== run.id || !run.id) return;
      var text = typeof event.text === "string" ? event.text : "";
      switch (event.type) {
        case "status": say(text === "loading" ? t("Loading Python…") : text === "packages" ? t("Loading packages…") : t("Running…")); break;
        case "stdout": case "stderr": case "result": write(event.type, text); break;
        case "image": if (typeof event.png === "string" && /^[A-Za-z0-9+/=]+$/.test(event.png)) figure(event.png); break;
        case "error": write("stderr", text + "\n"); finish(t("Error after {seconds} s", { seconds: seconds(Date.now() - run.started) }), "error"); break;
        case "done": finish(t("Finished in {seconds} s", { seconds: seconds(event.ms) }), "ok"); break;
        case "stopped": finish(t("Stopped"), "warn"); break;
        case "missing": run.wrote = true; missing(); finish(t("Python is not installed here yet"), "warn"); break;
        case "limit":
          finish(event.what === "memory" ? t("Stopped: over {mb} MB of memory", { mb: Number(event.mb) || 0 })
            : t("Stopped: over the time limit ({seconds} s)", { seconds: Number(event.seconds) || 0 }), "error");
          break;
        default: break;
      }
    }
    var api = {
      box: parts.box,
      run: function (runner, code) {
        var g = bridge();
        out.textContent = "";
        run = { id: "", started: Date.now(), figures: 0, wrote: false };
        if (!g) { say(t("Run works when this AppliCE is opened in CarlEgid"), "warn"); return; }
        if (!listening) { listening = true; g.run.on(function (event) { if (current) current.receive(event); }); }
        current = { receive: receive };
        run.id = token();
        busy(true);
        say(runner === "python" ? t("Loading Python…") : t("Starting…"));
        out.focus({ preventScroll: true });
        var id = run.id;
        g.run.start(runner, code, id).then(null, function (error) {
          if (run.id !== id) return;
          if (error && error.status === 409) { run.wrote = true; missing(); }
          finish(String((error && error.message) || error), "error");
        });
      },
      stop: function () { stop.click(); },
      destroy: function () { if (run.id) stop.click(); if (current && current.receive === receive) current = null; parts.box.remove(); }
    };
    return api;
  }

  // ----- the reader's buttons -------------------------------------------------------------------------------------
  var opened = {};
  function press(tool, main, source) {
    var action = tool.getAttribute("data-action"), body = main.querySelector(".code-body") || main;
    if (action === "preview") {
      if (opened.preview) { opened.preview.destroy(); opened.preview = null; main.classList.remove("cr-split"); tool.setAttribute("aria-pressed", "false"); return; }
      opened.preview = preview(body, main.getAttribute("data-md"), function () { press(tool, main, source); tool.focus(); });
      main.classList.add("cr-split");
      tool.setAttribute("aria-pressed", "true");
      opened.preview.show(PREVIEWS[extension(source.path)] || "html", source.code || "", true);
      return;
    }
    if (!opened.output) opened.output = output(main, function () { opened.output.destroy(); opened.output = null; tool.focus(); });
    if (tool.getAttribute("aria-disabled") === "true") {         // the local Pyodide is not there: said, nothing run
      opened.output.box.querySelector(".cr-out").textContent = "";
      opened.output.box.querySelector(".cr-status").textContent = t("Python is not installed here yet");
      opened.output.box.querySelector(".cr-status").setAttribute("data-tone", "warn");
      var note = el("p", "", t("Python runs offline from a local copy of Pyodide, which is not on this computer yet."));
      opened.output.box.querySelector(".cr-out").appendChild(note);
      return;
    }
    opened.output.run(RUNNERS[extension(source.path)] || "javascript", source.code || "");
  }

  root.CarlEgidCodeRun = {
    press: press, preview: preview, output: output,
    runner: function (ext) { return RUNNERS[String(ext || "").toLowerCase()] || ""; },
    previewer: function (ext) { return PREVIEWS[String(ext || "").toLowerCase()] || ""; }
  };
})(window);
