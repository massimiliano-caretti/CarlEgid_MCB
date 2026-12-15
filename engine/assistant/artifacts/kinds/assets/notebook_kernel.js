// The notebook kind (CodiCEBook), running its cells on this machine: the OWNER's controls, the kernel's state in the
// header, the outputs streamed into the cells as the kernel produces them, the execution counts and outputs written
// back into notebook.ipynb. The marks that say which results no longer follow from the code (reactive awareness,
// never reactive execution) come from the run records' dependency graph: notebook_provenance.js fills each code
// cell's .nb-dep line drawn here. Everything goes through carlegid.kernel (runtime/bridge.py), checked again by the
// engine (runtime/kernel.py): the switch, the owner, the notebook's own "Run cells" switch.
//
// The "Run cells" switch (notebook_switch.js draws it; runtime/kernel_switch.py keeps it, off by default): off, the Run
// buttons and keys are disabled with a hint pointing at it, and nothing is loaded: no kernel, no browser worker, no
// widget comms; switched off while a kernel runs, it is shut down and the page says the variables are lost (switched()).
// NOTHING runs on open, ever: a cell runs only from a click or a key of the owner (runCell). Opening the page asks
// only kernel.state; a kernel still alive from an earlier visit is followed (its runs come back as a resync) and what
// it finished meanwhile is written into the cells, never run again.
// A viewer who is not the owner gets no control at all: the page shows the engine's reason and stays as phase 1.
// The kernel's completion is offered to the cell editor (nb.complete) only while the kernel runs and is idle; what the
// owner opened to the notebook (network, a folder read-only) is notebook_access.js, told by the "kernel" event.
// A Julia or R notebook (interface.notebook_julia_r) runs the same way: the header names its language and kernel
// package; with that switch off, or its kernel missing, the engine's reason is shown and no control is drawn. Julia
// stops a cell only where it allocates or waits: a Stop that does not end it says so and points to Restart.
// Two kernels, one in force (`where`), always named in the header: "machine" (the engine's, above) or "browser" (any
// viewer's own browser on Pyodide, interface.notebook_browser_kernel: notebook_browser.js, CodiCEBookBrowser, the same
// calls and events with backend "browser"); switched only while none runs (use()).
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb) return;                              // the exported page, or no bridge: it runs nothing
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender, model = nb.model;
  var page = document.querySelector(".nb"), pill = document.querySelector(".nb-kernel");
  var nameNode = pill && pill.querySelector(".nb-kernel-name"), stateNode = pill && pill.querySelector(".nb-state");
  var sub = document.querySelector(".nb-sub");
  var OFF_HINT = "Turn on Run cells in the header first";
  var OFF_SAY = "Run cells is off: nothing runs and nothing is loaded (no Python, Julia or R, no browser kernel) until you turn it on in the header.";
  var SHUT = "Running cells was switched off: the kernel was shut down and its variables are lost";
  var DISCLAIMER = "Runs on this machine only when you click Run: a sandbox with no network and no secrets, its own folder only. A computed value is not a measurement.";
  var IN_BROWSER = "Runs in this browser only when you click Run: Python compiled to WebAssembly, no network, nothing runs on this computer, only the packages of CarlEgid's local copy. A computed value is not a measurement.";
  var STATE_POLL_MS = 15000, ARMED_MS = 3000, COMPLETE_MS = 3500, STOP_CHECK_MS = 3000;
  var NAMES = { python: "Python", julia: "Julia", r: "R" };     // proper names, never translated
  var JULIA_STOP = "Julia did not stop yet: it stops a cell only where the code allocates or waits, and a tight loop inside a function never does. Restart ends it (the variables are lost).";
  var state = null, kernel = null, phase = "off", reason = "", control = false;
  var runs = {}, latest = {}, pendingKey = {}, dirty = {}, frame = 0, ticker = 0, opening = null, chain = Promise.resolve();
  var requests = 0, cancelled = 0, unacked = [], poller = 0, bar = null, tools = null;
  var armed = false, why = "";                         // the notebook's Run cells switch; why it cannot be on
  var where = "machine", machineOk = false, browserOk = false, shownName = nameNode ? nameNode.textContent : "";
  function K() { return where === "browser" ? root.CodiCEBookBrowser : g.kernel; }       // the kernel in force

  function hashOf(text) { return kit.hash(text); }
  function indexOfKey(key) {
    for (var i = 0; i < model.cells.length; i++) if (model.cells[i].key === key) return i;
    return -1;
  }
  function viewOfKey(key) { return document.querySelector('.nb-cell[data-key="' + key + '"]'); }
  function seconds(value) { var s = Number(value) || 0; return s < 10 ? s.toFixed(1) : String(Math.round(s)); }
  function report(error) {
    var text = error && error.message ? error.message : String(error || "");
    if (text) nb.toast(text);
  }
  function button(cls, label, text, act) {
    var node = R.el("button", cls, text || null);
    node.type = "button";
    node.setAttribute("aria-label", label);
    node.title = label;
    if (act) node.setAttribute("data-kernel", act);
    return node;
  }

  // ----- the header: the kernel, where it runs, its state; never a tooltip ------------------------------------
  function header() {
    if (!pill) return;
    pill.setAttribute("data-state", phase);
    var named = kernel && kernel.language_version ? engineName(kernel) : shownName;   // Python 3.x; Julia, R with their package
    if (nameNode && named) nameNode.textContent = named;
    var said = { off: t("Not running"), starting: t("Starting…"), idle: t("Idle"), busy: t("Running"),
                 closed: reason || t("Not running") }[phase];
    pill.setAttribute("data-where", where);
    if (stateNode) stateNode.textContent = "· " + (where === "browser" ? t("In the browser (Pyodide)") : t("This computer")) + " · " + said;
    if (tools) {
      var alive = phase === "idle" || phase === "busy";
      tools.querySelector('[data-kernel="stop"]').disabled = phase !== "busy";
      tools.querySelector('[data-kernel="restart"]').disabled = !alive;
      tools.querySelector('[data-kernel="shutdown"]').disabled = !alive;
      var all = tools.querySelector('[data-kernel="all"]');
      all.disabled = !armed || phase === "starting";
      all.title = armed ? t("Run all") : t(OFF_HINT);
    }
    if (bar && where === "browser") {
      var inside = state.browser || {};
      bar.querySelector(".nb-run-say").textContent = t(IN_BROWSER);
      bar.querySelector(".nb-run-limits").textContent = t("A cell stops after {seconds} s · memory {memory} MB · Stop ends the browser kernel: its variables are lost",
        { seconds: inside.seconds || "?", memory: inside.memory_mb || "?" });
      bar.querySelector(".nb-run-folder").hidden = true;
    } else if (bar) {
      var limits = state.limits || {};
      bar.querySelector(".nb-run-say").textContent = t(DISCLAIMER);
      bar.querySelector(".nb-run-folder").hidden = false;
      var memory = kernel && typeof kernel.memory_mb === "number" ? kernel.memory_mb + " / " : "";
      bar.querySelector(".nb-run-limits").textContent = t("Memory {memory} MB · a cell stops after {minutes} min · closes after {idle} min idle",
        { memory: memory + (limits.memory_mb || "?"), minutes: Math.round((limits.cell_s || 0) / 60), idle: Math.round((limits.idle_s || 0) / 60) });
      bar.querySelector(".nb-run-folder").textContent = t("Folder") + ": " + (state.folder || "");
    }
    if (bar) {                                   // switched off: what that means, no limits of a kernel that cannot start
      bar.classList.toggle("is-off", !armed);
      bar.querySelector(".nb-run-limits").hidden = !armed;
      if (!armed) { bar.querySelector(".nb-run-say").textContent = t(OFF_SAY); bar.querySelector(".nb-run-folder").hidden = true; }
    }
    nb.emit("kernel", { state: state, kernel: kernel, phase: phase, control: control, armed: armed, where: where, machine: machineOk, browser: browserOk });
  }

  // the language and its version; for Julia and R the kernel package too (Python's header stays "Python 3.x")
  function engineName(found) {
    var language = String(found.language || "python").toLowerCase();
    var text = (NAMES[language] || found.language) + " " + found.language_version;
    return language !== "python" && found.kernel_package ? text + " · " + found.kernel_package : text;
  }

  function arm(node, act) {           // a click that loses the variables asks for a second click
    if (node.classList.contains("is-armed")) { node.classList.remove("is-armed"); node.textContent = node.getAttribute("data-label"); act(); return; }
    node.setAttribute("data-label", node.textContent);
    node.classList.add("is-armed");
    node.textContent = t("Click again: the variables are lost");
    setTimeout(function () { if (node.classList.contains("is-armed")) { node.classList.remove("is-armed"); node.textContent = node.getAttribute("data-label"); } }, ARMED_MS);
  }

  function drawControls() {
    var row = pill.parentNode;
    tools = R.el("div", "nb-run");
    tools.setAttribute("role", "toolbar");
    tools.setAttribute("aria-label", t("This machine"));
    tools.appendChild(button("nb-run-all", t("Run all"), t("Run all"), "all"));
    tools.appendChild(button("", t("Stop"), t("Stop"), "stop"));
    tools.appendChild(button("", t("Restart"), t("Restart"), "restart"));
    tools.appendChild(button("", t("Shut down"), t("Shut down"), "shutdown"));
    row.insertBefore(tools, pill.nextSibling);
    tools.addEventListener("click", function (event) {
      var node = event.target.closest("[data-kernel]");
      if (!node || node.disabled) return;
      var act = node.getAttribute("data-kernel");
      if (act === "all") runRange(0, model.cells.length - 1);
      else if (act === "stop") interrupt();
      else if (act === "restart") arm(node, restart);
      else if (act === "shutdown") arm(node, shutdown);
    });
    bar = R.el("p", "nb-run-bar");
    bar.appendChild(R.el("span", "nb-run-say", t(DISCLAIMER)));
    bar.appendChild(R.el("span", "nb-run-limits"));
    bar.appendChild(R.el("span", "nb-run-folder"));
    var top = document.querySelector(".nb-top");              // under the sticky header, not in it: the header stays short
    if (sub) sub.hidden = true;
    if (top) top.parentNode.insertBefore(bar, top.nextSibling);
    var keys = document.querySelector(".nb-keys");
    if (keys) keys.appendChild(R.el("span", "nb-run-keys", " · " + t("Shift+Enter runs a cell and goes on, Ctrl+Enter runs it, Ctrl+Shift+Enter runs every cell down to it, I I stops, 0 0 restarts")));
  }

  // ----- each code cell: its run button, its dependency mark (filled by notebook_provenance.js) ------------------
  function decorate(section, index) {
    if (model.type(index) !== "code" || section.querySelector(".nb-play")) return;
    var play = button("nb-play", t("Run this cell"), null, "run");
    play.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path class="i-run" d="M8 5.5v13l10.5-6.5z"/><rect class="i-stop" x="7" y="7" width="10" height="10" rx="1.5"/></svg>';
    section.appendChild(play);
    var above = button("nb-edit-only nb-above", t("Run all above"), null, "above");
    above.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>';
    var toolbar = section.querySelector(".nb-tools");
    if (toolbar) toolbar.insertBefore(above, toolbar.firstChild);
    var body = section.querySelector(".nb-body"), dep = R.el("p", "nb-dep");
    dep.hidden = true;
    body.insertBefore(dep, section.querySelector(".nb-outputs"));
    paint(model.cells[index].key);
  }

  document.addEventListener("click", function (event) {
    var node = event.target.closest && event.target.closest(".nb-cell [data-kernel]");
    if (!node || !control) return;
    event.stopPropagation();
    var index = nb.indexOf(node);
    if (index < 0) return;
    var run = runs[latest[model.cells[index].key]];
    if (node.getAttribute("data-kernel") === "above") runRange(0, index);
    else if (run && (run.status === "running" || run.status === "queued")) interrupt();
    else runCell(index);
  }, true);

  // the label over a cell's outputs (notebook.js drawOutputs), and what follows them
  function headOf(index) {
    var cell = model.cells[index], run = cell ? runs[latest[cell.key]] : null, data = model.cell(index);
    if (!run) {
      var mark = data.metadata && data.metadata.codicebook;
      if (mark && mark.kernel === "machine" && mark.written_by === "engine" && (data.outputs || []).length) {
        return { text: t("Ran on this machine [{n}] at {time}, written in by CarlEgid while no page was open",
                         { n: data.execution_count === null ? " " : data.execution_count, time: when(mark.finished_at) }),
                 cls: "is-earlier", after: cutNote(mark.cut, index) };
      }
      if (mark && mark.kernel === "browser" && (!kernel || mark.session !== kernel.session) && (data.outputs || []).length) {
        return { text: t("Ran in the browser (Pyodide) [{n}], in an earlier session", { n: data.execution_count === null ? " " : data.execution_count }),
                 cls: "is-earlier", after: null };
      }
      if (mark && mark.kernel === "machine" && (!kernel || mark.session !== kernel.session) && (data.outputs || []).length) {
        return { text: t("Ran on the owner's machine [{n}], in an earlier kernel session", { n: data.execution_count === null ? " " : data.execution_count }),
                 cls: "is-earlier", after: cutNote(mark.cut, index) };
      }
      return null;
    }
    var n = typeof run.count === "number" ? run.count : " ", took = seconds(run.seconds), browsed = run.where === "browser";
    var told = run.status === "queued" ? { text: t("Queued"), cls: "is-queued" }
      : run.status === "running" ? { text: t("Running · {seconds} s", { seconds: seconds((Date.now() - run.started) / 1000) }), cls: "is-running" }
      : run.limited ? { text: t("Stopped by the time limit"), cls: "is-error" }
      : run.status === "ok" ? { text: browsed ? t("Ran [{n}] · {seconds} s · in the browser", { n: n, seconds: took })
        : t("Ran [{n}] · {seconds} s · this machine", { n: n, seconds: took }), cls: "is-ran" }
      : run.status === "error" ? { text: browsed ? t("Error [{n}] · {seconds} s · in the browser", { n: n, seconds: took })
        : t("Error [{n}] · {seconds} s · this machine", { n: n, seconds: took }), cls: "is-error" }
      : run.status === "aborted" ? { text: t("Not run: an earlier cell failed or was stopped"), cls: "is-error" }
      : { text: t("Not finished: the kernel stopped"), cls: "is-error" };
    told.after = cutNote(run.cut && { shown: run.cut.shown, total: run.total, file: run.cut.file }, index);
    return told;
  }
  function when(iso) {
    var date = new Date(String(iso || ""));
    return isNaN(date.getTime()) ? String(iso || "?") : date.toLocaleString();
  }
  function cutNote(cut, index) {
    if (!cut || !cut.file) return null;
    var note = R.el("p", "nb-cut");
    note.appendChild(R.el("span", "", t("Output cut at {shown} of {total} characters: the whole text is in the notebook's folder",
      { shown: cut.shown, total: cut.total || "…" })));
    if (control) {
      var save = button("nb-more", t("Save the whole output"), t("Save the whole output"));
      save.addEventListener("click", function () {
        g.kernel.save(cut.file, "cell-" + (index + 1) + "-output.txt").catch(report);
      });
      note.appendChild(save);
    }
    return note;
  }

  // ----- live outputs: a frame redraws only the cells that changed ---------------------------------------------
  function touch(key) {
    dirty[key] = true;
    if (!frame) frame = root.requestAnimationFrame(flush);
  }
  function flush() {
    frame = 0;
    var keys = Object.keys(dirty);
    dirty = {};
    keys.forEach(paint);
  }
  function paint(key) {
    var section = viewOfKey(key), run = runs[latest[key]];
    if (!section) return;
    var live = run && (run.status === "running" || run.status === "queued");
    section.classList.toggle("is-running", !!run && run.status === "running");
    section.classList.toggle("is-queued", !!run && run.status === "queued");
    var play = section.querySelector(".nb-play");
    if (play) {
      play.hidden = !control;
      play.disabled = !armed && !live;
      play.classList.toggle("is-live", !!live);
      var label = live ? t("Stop") : armed ? t("Run this cell") : t(OFF_HINT);
      play.setAttribute("aria-label", label);
      play.title = label;
    }
    var gutter = section.querySelector(".nb-gutter");
    if (gutter && run && run.status !== "aborted") gutter.textContent = live ? "[*]" : "[" + (typeof run.count === "number" ? run.count : " ") + "]";
    if (!live) return;
    var box = section.querySelector(".nb-outputs"), told = headOf(indexOfKey(key));
    box.textContent = "";
    box.appendChild(R.el("p", "nb-out-head " + told.cls, told.text));
    R.outputs({ outputs: run.outputs }).forEach(function (node) { box.appendChild(node); });
    if (told.after) box.appendChild(told.after);
  }
  function tickRunning() {
    var any = false;
    Object.keys(runs).forEach(function (id) {
      var run = runs[id];
      if (run.status !== "running") return;
      any = true;
      var head = viewOfKey(run.key) && viewOfKey(run.key).querySelector(".nb-out-head");
      if (head) head.textContent = t("Running · {seconds} s", { seconds: seconds((Date.now() - run.started) / 1000) });
    });
    if (!any) { clearInterval(ticker); ticker = 0; }
  }

  // ----- the kernel's events (artifact_kernel_bridge.js follows them while the page is open) ----------------------
  function track(id, anchor, hash) {
    if (runs[id]) return runs[id];
    var key = pendingKey[anchor + "|" + hash];
    if (!key) {                       // a run from an earlier visit: the cell by its anchor and code, else by its code
      for (var i = 0; i < model.cells.length && !key; i++) if (nb.anchorOf(i) === anchor && hashOf(model.source(i)) === hash) key = model.cells[i].key;
      for (var k = 0; k < model.cells.length && !key; k++) if (model.type(k) === "code" && hashOf(model.source(k)) === hash) key = model.cells[k].key;
    }
    if (!key) return null;
    var run = { id: id, key: key, hash: hash, status: "queued", outputs: [], displays: {}, clearNext: false, count: null,
                seconds: 0, total: 0, cut: null, limited: false, started: Date.now(), where: where };
    runs[id] = run;
    latest[key] = id;
    return run;
  }
  function clearIfWaiting(run) { if (run.clearNext) { run.outputs = []; run.displays = {}; run.clearNext = false; } }

  function apply(event) {
    var kind = event.kind;
    if ((event.backend || "machine") !== where) return;           // the other kernel's (not in force here)
    if (kind === "resync") { resync(event); return; }
    if (kind === "closed" || kind === "lost") {
      if (kind === "closed" && event.session && kernel && kernel.session && event.session !== kernel.session) return;   // the kernel before a restart
      closed(event.reason || "", kind === "lost");
      return;
    }
    var run = kind === "queued" ? track(event.run, event.cell, event.code_hash) : runs[event.run];
    if (!run) return;
    if (kind === "busy") { run.status = "running"; run.started = Date.now(); run.outputs = []; run.displays = {}; if (!ticker) ticker = setInterval(tickRunning, 1000); }
    else if (kind === "stream") {
      clearIfWaiting(run);
      var last = run.outputs[run.outputs.length - 1];
      if (last && last.output_type === "stream" && last.name === event.name) last.text += event.text;
      else run.outputs.push({ output_type: "stream", name: event.name, text: event.text });
    } else if (kind === "output" || kind === "update") {
      if (kind === "update") (run.displays[event.display_id] || []).forEach(function (at) { run.outputs[at] = event.output; });
      else {
        clearIfWaiting(run);
        if (event.display_id) (run.displays[event.display_id] = run.displays[event.display_id] || []).push(run.outputs.length);
        run.outputs.push(event.output);
      }
    } else if (kind === "clear") {
      if (event.wait) run.clearNext = true; else { run.outputs = []; run.displays = {}; }
    } else if (kind === "cut") run.cut = { shown: event.shown, file: event.file };
    else if (kind === "done") {
      run.status = event.status; run.count = event.count; run.seconds = event.seconds; run.total = event.total; run.limited = !!event.limited;
      finish(run);
    }
    setPhase();
    touch(run.key);
  }

  function resync(event) {
    if (event.kernel) kernel = event.kernel;
    (event.runs || []).forEach(function (kept) {
      var run = track(kept.run, kept.cell, kept.code_hash);
      if (!run || run.finished) return;
      run.status = kept.status === "dead" ? "dead" : kept.status;
      run.outputs = kept.outputs || []; run.count = kept.count; run.seconds = kept.seconds; run.total = kept.total;
      run.cut = kept.cut; run.limited = !!kept.limited;
      if (run.status === "running" && !ticker) ticker = setInterval(tickRunning, 1000);
      if (run.status !== "queued" && run.status !== "running") finish(run); else touch(run.key);
    });
    setPhase();
  }

  function closed(why, lost) {
    Object.keys(runs).forEach(function (id) {
      var run = runs[id];
      if (run.status === "queued" || run.status === "running") { run.status = "dead"; finish(run); touch(run.key); }
    });
    if (!lost && !why && phase === "off") { header(); return; }     // shut down here: "Not running", nothing to explain
    phase = "closed";
    reason = lost ? t("Lost touch with the kernel: {reason}", { reason: why }) : why || reason;
    if (!lost) kernel = null;
    header();
  }

  function setPhase() {
    if (phase === "closed" || phase === "off" || phase === "starting") { if (!kernel) return; }
    var busy = Object.keys(runs).some(function (id) { return runs[id].status === "running" || runs[id].status === "queued"; });
    phase = busy ? "busy" : "idle";
    header();
  }

  // a finished run written into the notebook: its outputs, its count, the kernel that produced them
  function finish(run) {
    var index = indexOfKey(run.key), section = viewOfKey(run.key);
    run.finished = true;
    if (index < 0) return;
    var held = (model.cell(index).metadata || {}).codicebook;
    if (held && held.run === run.id) { K().ack([run.id]).catch(function () { return null; }); return; }  // written in already
    if (run.status !== "aborted") {
      var mark = { kernel: run.where, session: kernel ? kernel.session : "", run: run.id };
      if (run.cut) mark.cut = { shown: run.cut.shown, total: run.total, file: run.cut.file };
      model.setOutputs(index, run.outputs, run.status === "dead" ? null : run.count, mark);
      if (kernel) {
        var used = { where: run.where, name: kernel.name || "python3",
          implementation: kernel.implementation || "", language_version: kernel.language_version || "",
          ipykernel: kernel.ipykernel || "", session: kernel.session || "" };
        if (String(kernel.language || "python").toLowerCase() !== "python") {     // Julia, R: which kernel package
          used.language = kernel.language;
          used.kernel_package = kernel.kernel_package || "";
        }
        if (run.where === "browser") used.pyodide = kernel.implementation_version || "";
        model.setNotebookMeta("codicebook", { kernel: used });
      }
      if (run.where === "machine") unacked.push(run.id);       // the browser kernel keeps nothing to acknowledge
    } else K().ack([run.id]).catch(function () { return null; });
    nb.refresh(index);
    if (section) section.classList.toggle("is-stale", run.status !== "aborted" && run.hash !== hashOf(model.source(index)));
    if (run.status !== "aborted") nb.emit("changed", { index: index, ran: true, run: run.id });
  }

  // ----- running ---------------------------------------------------------------------------------------------
  function ensure() {
    if (phase === "idle" || phase === "busy") return Promise.resolve(kernel);
    if (opening) return opening;
    phase = "starting";
    reason = "";
    header();
    var code = [];
    for (var i = 0; i < model.cells.length; i++) if (model.type(i) === "code") code.push(model.source(i));
    opening = K().open({ code: code.join("\n\n").slice(0, 1000000), language: model.language }).then(function (found) {
      opening = null;
      var refused = document.querySelector(".nb-holder");
      if (refused) refused.remove();
      kernel = found;
      setPhase();
      relabel();
      return found;
    }, function (error) {
      opening = null;
      phase = kernel ? "idle" : "off";
      header();
      if (error && error.status === 409 && where === "machine") holderBar(error.message);
      throw error;
    });
    return opening;
  }

  // one cell queued after the ones before it; a refusal (not allowed, not confirmed, the budget) drops the cells
  // queued with it, so "Run all" asks once and never runs past a "no"
  function runCell(index) {
    if (!control || index < 0 || model.type(index) !== "code") return chain;
    if (!armed) { nb.toast(t(OFF_HINT)); return chain; }           // switched off: nothing is even started
    var key = model.cells[index].key, code = model.source(index), anchor = nb.anchorOf(index), mine = ++requests;
    if (!code.trim()) return chain;
    chain = chain.then(function () {
      if (mine <= cancelled) return null;
      return ensure().then(function () {
        pendingKey[anchor + "|" + hashOf(code)] = key;
        return K().run(anchor, code);
      }).then(function (answer) {
        if (answer && answer.run) touch((track(answer.run, anchor, answer.code_hash) || {}).key || key);
      }, function (error) { cancelled = requests; report(error); });
    });
    return chain;
  }
  function runRange(from, to) {
    for (var i = from; i <= to; i++) if (model.type(i) === "code") runCell(i);
  }
  function interrupt() {
    var running = Object.keys(runs).filter(function (id) { return runs[id].status === "running"; });
    K().interrupt().then(function () {
      if (!kernel || String(kernel.language || "").toLowerCase() !== "julia" || !running.length) return;
      setTimeout(function () {                      // still the same cell running: Julia's Stop did not reach it
        if (running.some(function (id) { return runs[id] && runs[id].status === "running"; })) nb.toast(t(JULIA_STOP));
      }, STOP_CHECK_MS);
    }, report);
  }
  function shutdown() {
    return K().close("").then(function () { kernel = null; phase = "off"; reason = ""; header(); relabel(); }, report);
  }
  function restart() { return shutdown().then(function () { return ensure(); }).then(header, report); }

  function holderBar(message) {
    var old = document.querySelector(".nb-holder");
    if (old) old.remove();
    g.kernel.state().then(function (now) {
      var holder = now && now.holder;
      var note = R.el("div", "nb-bar nb-holder");
      note.setAttribute("role", "alert");
      note.appendChild(R.el("span", "", message));
      if (holder) {
        var close = note.appendChild(button("", t("Close that kernel"), t("Close that kernel")));
        close.addEventListener("click", function () {
          g.kernel.close(holder.key).then(function () { note.remove(); return ensure(); }).then(header, report);
        });
      }
      page.insertBefore(note, page.querySelector(".nb-layout"));
    }).catch(function () { return null; });
  }

  // cells whose label depends on the kernel's session, drawn again (after a start, a restart, a shut down)
  function relabel() {
    for (var i = 0; i < model.cells.length; i++) {
      var data = model.cell(i);
      if (data.cell_type === "code" && data.metadata && data.metadata.codicebook && !latest[model.cells[i].key]) nb.refresh(i);
    }
  }

  // ----- the keys: Shift / Ctrl+Enter come through notebook.js (runKey); the rest here ------------------------
  var lastKey = "", lastAt = 0;
  document.addEventListener("keydown", function (event) {
    if (!control || nb.editing() >= 0 || event.defaultPrevented) return;
    var target = event.target;
    if (target && target.closest && target.closest("textarea, input, select, [contenteditable='true']")) return;
    var index = nb.selected();
    if (event.key === "Enter" && event.shiftKey && (event.ctrlKey || event.metaKey)) { event.preventDefault(); if (index >= 0) runRange(0, index); return; }
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); if (index >= 0) runCell(index); return; }
    if (event.ctrlKey || event.metaKey || event.altKey || (event.key !== "i" && event.key !== "0")) { lastKey = ""; return; }
    var twice = lastKey === event.key && Date.now() - lastAt < 600;
    lastKey = twice ? "" : event.key;
    lastAt = Date.now();
    if (!twice) return;
    event.preventDefault();
    if (event.key === "i") interrupt(); else if (phase === "idle" || phase === "busy") restart();
  });

  // ----- start: what this viewer may do (the engine says), and nothing run -----------------------------------
  function start(found) {
    state = found || {};
    var language = (state.languages || {})[model.language];   // Julia, R: their switch off or their kernel missing
    armed = !!(state.switch && state.switch.on);
    machineOk = !!(state.is_owner && state.enabled && !state.reason && !language);
    browserOk = !!(state.browser && state.browser.on && state.browser.ready && root.CodiCEBookBrowser
                   && String(model.language || "python").toLowerCase() === "python"    // Python only in the browser
                   && (state.is_owner || armed));             // a viewer: only while the owner's switch is on
    control = machineOk || browserOk;                 // the browser kernel needs no dialog: nothing runs here
    where = machineOk ? "machine" : "browser";
    why = control ? "" : state.reason || language || (state.browser && state.browser.reason) || "";
    if (!control) {                               // not the owner, the switch off, another kind: phase 1 as it was
      if (why && state.is_owner && sub) sub.appendChild(R.el("span", "nb-run-why", " " + why));
      nb.emit("state", state);                    // notebook_assist.js: the assistant does not need the kernel
      return;
    }
    page.classList.add("can-run");
    kernel = machineOk && state.kernel && state.kernel.alive ? state.kernel : null;
    phase = kernel ? (kernel.busy ? "busy" : "idle") : "off";
    drawControls();
    nb.decorate = decorate;
    nb.headOf = headOf;
    nb.runKey = function (index) { runCell(index); };
    nb.complete = function (code, pos) {             // the kernel's names, only while it runs and waits
      if (phase !== "idle" || where !== "machine") return null;
      var late = new Promise(function (resolve) { setTimeout(function () { resolve(null); }, COMPLETE_MS); });
      return Promise.race([g.kernel.complete(code, pos), late]).catch(function () { return null; });
    };
    for (var i = 0; i < model.cells.length; i++) { var section = viewOfKey(model.cells[i].key); if (section) decorate(section, i); }
    relabel();
    header();
    poller = setInterval(function () {
      if (document.hidden || where !== "machine" || !(phase === "idle" || phase === "busy")) return;
      g.kernel.state().then(function (now) { if (now && now.kernel && now.kernel.alive) { kernel = now.kernel; header(); } }).catch(function () { return null; });
    }, STATE_POLL_MS);
    nb.emit("state", state);
  }

  g.kernel.on(apply);
  nb.headOf = headOf;                             // an earlier session's results are said even before the state comes
  nb.on("saved", function () {
    if (!unacked.length) return;
    var done = unacked.splice(0);
    g.kernel.ack(done).catch(function () { unacked = done.concat(unacked); });
  });
  nb.on("built", function () {
    relabel();
    g.kernel.state().then(start, function () { start(null); });
  });
  function reload() {                              // the state again (after the owner changed the network or folder)
    return g.kernel.state().then(function (now) {
      if (!now) return;
      state = now;
      if (where === "machine" && now.kernel && now.kernel.alive) kernel = now.kernel;
      header();
    });
  }
  function use(next) {                             // the kernel in force, switched only while none runs
    if (next === where || !(next === "machine" ? machineOk : browserOk)) return false;
    if (phase === "idle" || phase === "busy" || phase === "starting") { nb.toast(t("Shut down the kernel first")); return false; }
    where = next; kernel = null; phase = "off"; reason = "";
    relabel();
    header();
    return true;
  }
  // the Run cells switch moved (notebook_switch.js, after the engine kept it): off ends the kernel in force now
  function switched(on) {
    armed = !!on;
    if (state) { state.switch = { on: armed }; state.can_run = armed && machineOk; }
    var live = phase === "idle" || phase === "busy" || phase === "starting";
    if (!armed && live) {
      if (where === "browser") K().close("").catch(function () { return null; });   // the interface ends it too
      cancelled = requests;                       // nothing still queued here is sent
      closed(t(SHUT), false);
      kernel = null;
      nb.toast(t(SHUT));
    }
    if (armed && phase === "closed") { phase = "off"; reason = ""; }     // on again: "Not running" until the first Run
    for (var i = 0; i < model.cells.length; i++) paint(model.cells[i].key);
    header();
    if (armed) reload().catch(function () { return null; });           // the limits, which an off state leaves out
  }
  root.CodiCEBookKernel = { runs: runs, reload: reload, use: use, switched: switched,
                            state: function () { return { phase: phase, kernel: kernel, control: control, armed: armed, why: why, state: state, where: where }; } };
})(window);
