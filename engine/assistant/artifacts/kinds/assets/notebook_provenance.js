// The notebook kind (CodiCEBook), provenance: what ran, where, with which versions. The engine records every run of
// the machine kernel (runtime/provenance.py) and reads the records back (runtime/provenance_view.py: carlegid.kernel
// .runs / .redo). The OWNER's, with the kernel switch on (or the browser kernel's: its runs are recorded too, marked
// "in the browser", compared with the browser's own environment), told by notebook_kernel.js's "state" event.
//
//   stale marks        "Depends on cell N, which changed after this ran" / "... ran again after this ran": from the
//                      graph the engine recorded at each run (the run that last defined each name the cell read, in
//                      the order the kernel ran them, not the cells' order) against the code as it is now in the page
//                      "Read the file ..., which changed after this ran": the engine compares the files the newest run
//                      read with the ones there now, at each reading of the records
//   where this came from   a cell's panel: when, how long, the kernel, the sandbox, the environment, the files it read
//                      and wrote with their hashes, the cells it depended on, whether the saved outputs still hash as
//                      the run produced them. Outputs no run recorded say "stored in the file", never "checked"
//   run what depends on this   this cell and the cells that read what it defines (the engine's reading of the code
//                      now, and the records): the bar says which and about how long FIRST; only the owner's click runs
//                      them, each through notebook_kernel.js's own run, every rule of the kernel unchanged
//   redo this          the known subgraph of a recorded run: the environment then and now (what differs, named), the
//                      input files hashed again, the cells whose code changed since; said first, run on a click
// Nothing here runs by itself, ever (reactive awareness, not reactive execution).
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel && root.carlegid.kernel.runs ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb) return;                                // the exported page, or no bridge: no records
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender, model = nb.model;
  var RELOAD_MS = 900, RETRIES = 4, SHOWN = 8;
  var NAMES = { python: "Python", julia: "Julia", r: "R" };     // proper names, never translated
  var on = false, records = [], latest = {}, byRun = {}, cellsSaved = {}, environments = {}, now = "", nowBrowser = "";
  var reloadTimer = 0, waiting = {}, plan = null;
  var ICON_SOURCE = '<path d="M12 8v4l2.5 1.5"/><path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3 4v4h4"/>';
  var ICON_DOWN = '<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="12" r="2.2"/><circle cx="6" cy="18" r="2.2"/><path d="M8 7l8 4M8 17l8-4"/>';

  function hashOf(text) { return kit.hash(text); }
  function indexOfAnchor(anchor) {
    for (var i = 0; i < model.cells.length; i++) if (nb.anchorOf(i) === anchor) return i;
    return -1;
  }
  function sectionOf(index) { return document.querySelector('.nb-cell[data-key="' + model.cells[index].key + '"]'); }
  function when(stamp) { var date = new Date(Number(stamp) * 1000); return isNaN(date.getTime()) ? "?" : date.toLocaleString(); }
  function seconds(value) { var s = Number(value) || 0; return s < 10 ? s.toFixed(1) : String(Math.round(s)); }
  function short(hash) { return hash ? String(hash).slice(0, 12) : ""; }
  function size(bytes) {
    var n = Number(bytes) || 0;
    return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
  }
  function status(value) {
    return { ok: t("completed"), error: t("error"), interrupted: t("interrupted: Stop or the time limit"),
             dead: t("the kernel stopped") }[value] || String(value || "");
  }
  function button(cls, text, act) {
    var node = R.el("button", cls, text);
    node.type = "button";
    if (act) node.setAttribute("data-prov", act);
    return node;
  }
  function icon(path, label, act) {
    var node = R.el("button", "nb-prov-tool");
    node.type = "button";
    node.setAttribute("data-act", act);
    node.setAttribute("aria-label", label);
    node.title = label;
    node.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + path + "</svg>";
    return node;
  }
  function control() { var k = root.CodiCEBookKernel; return !!(k && k.state().control && k.state().armed); }

  // ----- the records ---------------------------------------------------------------------------------------------
  function take(answer) {
    records = (answer && answer.records) || [];
    environments = (answer && answer.environments) || {};
    cellsSaved = (answer && answer.cells) || {};
    now = (answer && answer.environment_now) || "";
    nowBrowser = (answer && answer.environment_browser) || "";
    latest = {}; byRun = {};
    records.forEach(function (record, at) { record.at = at; byRun[record.run] = record; latest[record.cell] = record; });
  }
  function load() {
    return g.kernel.runs().then(function (answer) {
      take(answer);
      marks();
      envNote();
      Object.keys(waiting).forEach(function (run) { if (byRun[run]) delete waiting[run]; });
      var left = Object.keys(waiting).filter(function (run) { return waiting[run] < RETRIES; });
      if (left.length) { left.forEach(function (run) { waiting[run] += 1; }); schedule(RELOAD_MS * 2); }
    }).catch(function () { return null; });
  }
  function schedule(delay) { clearTimeout(reloadTimer); reloadTimer = setTimeout(load, delay || RELOAD_MS); }

  // ----- true stale marks: the recorded graph against the code now ---------------------------------------------
  function markOf(index) {
    var record = latest[nb.anchorOf(index)];
    if (!record || record.code_hash !== hashOf(model.source(index))) return null;    // the cell's own change: notebook.js says it
    var ran = null, gone = false;
    for (var i = 0; i < (record.depends || []).length; i++) {
      var edge = record.depends[i], at = indexOfAnchor(edge.cell);
      if (at < 0) { gone = true; continue; }
      if (model.type(at) !== "code" || hashOf(model.source(at)) !== edge.code_hash) {
        return { text: t("Depends on cell {n}, which changed after this ran", { n: at + 1 }), changed: true };
      }
      var again = latest[edge.cell];
      if (!ran && again && again.run !== edge.run && again.at > record.at) {
        ran = { text: t("Depends on cell {n}, which ran again after this ran", { n: at + 1 }), changed: false };
      }
    }
    if (gone) return ran || { text: t("Depends on a cell no longer in this notebook"), changed: true };
    var file = record.input_changed;
    if (file) {
      return { text: file.state === "missing" ? t("Read the file {file}, which is no longer there", { file: file.path })
        : t("Read the file {file}, which changed after this ran", { file: file.path }), changed: true };
    }
    return ran;
  }
  function marks() {
    for (var i = 0; i < model.cells.length; i++) {
      var section = sectionOf(i), dep = section && section.querySelector(".nb-dep");
      if (!dep) continue;
      var found = model.type(i) === "code" ? markOf(i) : null;
      dep.textContent = found ? found.text : "";
      dep.hidden = !found;
      section.classList.toggle("is-dep-stale", !!(found && found.changed));    // outputs fade; "ran again": said only
    }
  }
  function envNote() {
    var bar = document.querySelector(".nb-run-bar"), note = bar && bar.querySelector(".nb-prov-env");
    var lastRun = records.length ? records[records.length - 1] : null, last = lastRun ? lastRun.environment : "";
    var present = lastRun && lastRun.where === "browser" ? nowBrowser : now;
    if (!bar) return;
    if (!note) { note = R.el("span", "nb-prov-env"); bar.appendChild(note); }
    var differs = !!(last && present && last !== present);
    note.textContent = differs ? t("The environment installed now differs from the one of the last recorded run") : "";
    note.hidden = !differs;
  }

  // ----- where this came from ------------------------------------------------------------------------------------
  function line(parent, cls, text) { var node = R.el("p", cls, text); parent.appendChild(node); return node; }
  function files(parent, title, list, known, python) {
    var box = R.el("div", "nb-prov-files");
    box.appendChild(R.el("h4", "", title));
    if (!known) {
      box.appendChild(R.el("p", "nb-prov-muted", python ? t("Not known: the cell failed before its files were noted")
        : t("Not noted: CarlEgid notes the files a cell opens in Python cells only")));
      parent.appendChild(box);
      return;
    }
    if (!list.length) box.appendChild(R.el("p", "nb-prov-muted", t("None seen (files opened by compiled code are not seen)")));
    var ul = R.el("ul", "");
    list.forEach(function (entry) {
      var li = R.el("li", "");
      li.appendChild(R.el("code", "nb-prov-path", (entry.root === "read-only folder" ? "⟂ " : "") + entry.path));
      li.appendChild(R.el("span", "nb-prov-hash", entry.sha256 ? short(entry.sha256) + " · " + size(entry.bytes)
        : (entry.note || "") + (entry.bytes ? " · " + size(entry.bytes) : "")));
      ul.appendChild(li);
    });
    if (list.length) box.appendChild(ul);
    parent.appendChild(box);
  }
  function panelOf(index) {
    var section = sectionOf(index), body = section && section.querySelector(".nb-body");
    var old = body && body.querySelector(".nb-prov");
    if (old) { old.remove(); return null; }
    var panel = R.el("div", "nb-prov");
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-label", t("Where this came from"));
    body.appendChild(panel);
    return panel;
  }
  function source(index) {
    var panel = panelOf(index);
    if (!panel) return;
    var anchor = nb.anchorOf(index), record = latest[anchor], saved = cellsSaved[anchor];
    var head = R.el("div", "nb-prov-head");
    head.appendChild(R.el("h3", "", t("Where this came from")));
    var close = head.appendChild(button("nb-prov-x", t("Close"), "close"));
    close.addEventListener("click", function () { panel.remove(); });
    panel.appendChild(head);
    if (saved && !saved.recorded) line(panel, "nb-prov-stored", t("Stored in the file: no run on this machine recorded these outputs. CarlEgid has not run or checked them."));
    if (!record) {
      if (!saved || saved.recorded) line(panel, "nb-prov-muted", t("No run of this cell is recorded on this machine yet"));
      line(panel, "nb-prov-say", t("A record says what ran and with what. A computed value is not a measurement."));
      return;
    }
    var browsed = record.where === "browser", present = browsed ? nowBrowser : now;
    var ran = { time: when(record.finished), seconds: seconds(record.seconds), status: status(record.status) + (record.error ? " (" + record.error + ")" : "") };
    line(panel, "nb-prov-ran is-" + record.status, browsed ? t("Ran in the browser (Pyodide) {time} · {seconds} s · {status}", ran)
      : t("Ran on this machine {time} · {seconds} s · {status}", ran));
    if (saved && saved.recorded && saved.run === record.run) {
      line(panel, saved.matches ? "nb-prov-ok" : "nb-prov-warn", saved.matches ? t("The outputs in the file match this run")
        : t("The outputs in the file differ from what this run produced"));
    }
    if (record.code_hash !== hashOf(model.source(index))) line(panel, "nb-prov-warn", t("The code changed after this run"));
    if (record.same_as_before !== null && record.same_as_before !== undefined) {
      line(panel, record.same_as_before ? "nb-prov-ok" : "nb-prov-warn", record.same_as_before
        ? t("Same outputs as the run before of this code") : t("Different outputs from the run before of this code"));
    }
    var deps = R.el("p", "nb-prov-deps"), seen = {};
    (record.depends || []).forEach(function (edge) {
      var at = indexOfAnchor(edge.cell);
      if (seen[edge.cell] || at < 0) return;
      seen[edge.cell] = true;
      var link = deps.appendChild(button("nb-prov-cell", t("Cell {n}", { n: at + 1 })));
      link.addEventListener("click", function () { nb.select(at, true); });
    });
    if (deps.childNodes.length) { deps.insertBefore(R.el("span", "", t("Depends on") + ": "), deps.firstChild); panel.appendChild(deps); }
    var detail = R.el("div", "nb-prov-detail");
    detail.appendChild(R.el("p", "nb-prov-muted", "…"));
    panel.appendChild(detail);
    var actions = R.el("div", "nb-prov-actions");
    if (control()) {
      var redo = actions.appendChild(button("primary", t("Redo this"), "redo"));
      redo.addEventListener("click", function () { redoPlan(index, record); });
    }
    panel.appendChild(actions);
    line(panel, "nb-prov-say", t("A record says what ran and with what. A computed value is not a measurement."));
    g.kernel.runs(record.run).then(function (answer) {
      var full = (answer && answer.record) || {}, env = (answer && answer.environment) || {}, k = full.kernel || {}, b = full.backend || {};
      detail.textContent = "";
      var python = String(k.language || "python").toLowerCase() === "python", sandbox = (b.sandbox || "?") + (b.gpu ? " · GPU" : "");
      if (browsed) line(detail, "nb-prov-kernel", t("Kernel: Pyodide {pyodide} · Python {python} · in the browser: no network, nothing ran on this computer",
        { pyodide: k.implementation_version || "?", python: k.python || "?" }));
      else line(detail, "nb-prov-kernel", python ? t("Kernel: Python {python} · IPython {ipython} · ipykernel {ipykernel} · sandbox {sandbox} · network {network}",
        { python: k.python || "?", ipython: k.implementation_version || "?", ipykernel: k.ipykernel || "?", sandbox: sandbox, network: b.network || "off" })
        : t("Kernel: {language} {version} · {package} · sandbox {sandbox} · network {network}",     // Julia, R
          { language: NAMES[String(k.language).toLowerCase()] || k.language, version: k.language_version || "?",
            package: k.kernel_package || "?", sandbox: sandbox, network: b.network || "off" }));
      if (env.id) {
        var count = Object.keys(env.packages || {}).length;
        line(detail, "nb-prov-env-line", (env.language && env.language !== "python"
          ? t("Environment {id}: {language} {version}, {count} packages", { id: env.id, language: NAMES[env.language] || env.language,
            version: env.language_version || "?", count: count })
          : t("Environment {id}: Python {python}, {count} packages", { id: env.id, python: env.python || "?", count: count }))
          + (env.gpus && env.gpus.length ? " · " + env.gpus.join(", ") : ""));
        line(detail, env.id === present ? "nb-prov-ok" : "nb-prov-warn", env.id === present ? t("Installed now: the same environment")
          : t("Installed now: a different environment (Redo this names what differs)"));
      }
      if (browsed) line(detail, "nb-prov-muted", t("Files: only in the browser's memory, nothing read or written on this computer"));
      else {
        files(detail, t("Files read"), full.inputs || [], full.files_known !== false, python);
        files(detail, t("Files written"), full.written || [], full.files_known !== false, python);
      }
      line(detail, "nb-prov-code", "sha256 " + short(full.code_sha256) + " · " + (full.run || ""));
    }, function (error) { detail.textContent = error && error.message ? error.message : ""; });
  }

  // ----- the bar that says what would run; a click runs it ------------------------------------------------------
  function closePlan() { if (plan) { plan.remove(); plan = null; } }
  function showPlan(index, lines, cells, blocked) {
    closePlan();
    var section = sectionOf(index), body = section && section.querySelector(".nb-body");
    if (!body) return;
    plan = R.el("div", "nb-plan");
    plan.setAttribute("role", "group");
    plan.setAttribute("aria-label", lines[0].text);
    lines.forEach(function (item) { plan.appendChild(R.el(item.list ? "ul" : "p", item.cls || "", item.list ? null : item.text)); if (item.list) item.list.forEach(function (text) { plan.lastChild.appendChild(R.el("li", "", text)); }); });
    plan.appendChild(R.el("p", "nb-plan-say", t("Nothing runs until you click.")));
    var row = R.el("div", "nb-plan-actions"), go = row.appendChild(button("primary", t("Run them"), "go"));
    var cancel = row.appendChild(button("", t("Cancel"), "cancel"));
    go.disabled = !!blocked || !control();
    go.addEventListener("click", function () {
      closePlan();
      cells.forEach(function (at) { if (nb.runKey) nb.runKey(at); });
    });
    cancel.addEventListener("click", closePlan);
    plan.appendChild(row);
    body.appendChild(plan);
    (go.disabled ? cancel : go).focus();
  }
  function cost(cells) {
    var total = 0, unknown = false;
    cells.forEach(function (at) { var record = latest[nb.anchorOf(at)]; if (record) total += Number(record.seconds) || 0; else unknown = true; });
    return unknown ? t("Time not known: some of them never ran here") : t("About {seconds} s, from their last runs", { seconds: seconds(total) });
  }
  function numbers(cells) { return cells.map(function (at) { return at + 1; }).join(", "); }

  function downstream(index) {
    var asked = [];
    for (var i = 0; i < model.cells.length; i++) if (model.type(i) === "code") asked.push({ id: String(i), code: model.source(i) });
    g.kernel.graph(asked).then(function (answer) {
      var names = (answer && answer.cells) || {}, definer = {}, parents = {};
      for (var i = 0; i < model.cells.length; i++) {                 // the cells' order now: who defined each name last above
        var found = names[String(i)];
        if (!found) continue;
        parents[i] = found.uses.map(function (name) { return definer[name]; }).filter(function (at) { return at !== undefined; });
        found.defines.forEach(function (name) { definer[name] = i; });
      }
      var chosen = {}, anchors = {};
      chosen[index] = true;
      anchors[nb.anchorOf(index)] = true;
      for (var again = true; again;) {                               // until nothing more depends on what was chosen
        again = false;
        for (var j = 0; j < model.cells.length; j++) {
          if (chosen[j] || model.type(j) !== "code") continue;
          var record = latest[nb.anchorOf(j)];
          var reads = (parents[j] || []).some(function (at) { return chosen[at]; }) ||
            !!(record && (record.depends || []).some(function (edge) { return anchors[edge.cell]; }));
          if (reads) { chosen[j] = true; anchors[nb.anchorOf(j)] = true; again = true; }
        }
      }
      var cells = Object.keys(chosen).map(Number).sort(function (a, b) { return a - b; });
      var others = cells.filter(function (at) { return at !== index; });
      var head = others.length ? t("Runs cell {n} and the cells that depend on it: {cells}", { n: index + 1, cells: numbers(others) })
        : t("No other cell depends on cell {n}: only it would run", { n: index + 1 });
      showPlan(index, [{ text: head, cls: "nb-plan-head" }, { text: cost(cells), cls: "nb-plan-cost" }], cells, false);
    }, function (error) { nb.toast(error && error.message ? error.message : String(error)); });
  }

  function redoPlan(index, record) {
    g.kernel.redo(record.run).then(function (answer) {
      var steps = (answer && answer.steps) || [], cells = [], warnings = [], blocked = false;
      steps.forEach(function (step) {
        var at = indexOfAnchor(step.cell);
        if (at < 0 || model.type(at) !== "code") { blocked = true; return; }
        cells.push(at);
        if (hashOf(model.source(at)) !== step.code_hash) warnings.push(t("Cell {n} changed since: its code as it is now would run", { n: at + 1 }));
      });
      var lines = [{ text: t("Redo the run of cell {n}: cells {cells}, in the order they ran", { n: index + 1, cells: numbers(cells) }), cls: "nb-plan-head" },
                   { text: t("About {seconds} s, from their last runs", { seconds: seconds(answer.seconds) }), cls: "nb-plan-cost" }];
      if (blocked) lines.push({ text: t("A cell of this run is no longer in the notebook: it cannot be repeated"), cls: "nb-plan-warn" });
      if (answer.missing) lines.push({ text: t("{count} earlier runs it depended on are no longer kept: the redo may be incomplete", { count: answer.missing }), cls: "nb-plan-warn" });
      warnings.forEach(function (text) { lines.push({ text: text, cls: "nb-plan-warn" }); });
      var env = answer.environment || {};
      if (env.same) lines.push({ text: t("Environment then and now: the same"), cls: "nb-plan-ok" });
      else {
        var diff = (env.differences || []).map(function (d) { return d.what + ": " + [].concat(d.was || "?").join(", ") + " → " + [].concat(d.now || "?").join(", "); })
          .concat((env.changed || []).map(function (p) { return p.name + " " + p.was + " → " + p.now; }))
          .concat((env.added || []).map(function (p) { return "+ " + p.name + " " + p.now; }))
          .concat((env.removed || []).map(function (p) { return "− " + p.name + " " + p.was; }));
        var counts = env.counts || {}, total = (env.differences || []).length + (counts.changed || 0) + (counts.added || 0) + (counts.removed || 0);
        var listed = diff.slice(0, SHOWN);
        if (total > listed.length) listed.push(t("and {count} more", { count: total - listed.length }));
        lines.push({ text: t("Environment then and now: what differs"), cls: "nb-plan-warn" }, { list: listed, cls: "nb-plan-list" });
      }
      var inputs = (answer.inputs || []).map(function (item) {
        var said = { same: t("the same"), changed: t("changed since"), missing: t("Missing"), "not checked": t("Not checked") }[item.state] || item.state;
        return item.path + ": " + said;
      });
      if (inputs.length) lines.push({ text: t("Files read"), cls: "nb-plan-sub" }, { list: inputs.slice(0, SHOWN * 2), cls: "nb-plan-list" });
      showPlan(index, lines, cells, blocked);
    }, function (error) { nb.toast(error && error.message ? error.message : String(error)); });
  }

  // ----- each code cell: two tools ------------------------------------------------------------------------------
  function decorate(section, index) {
    if (model.type(index) !== "code" || section.querySelector('[data-act="provenance"]')) return;
    var toolbar = section.querySelector(".nb-tools");
    if (!toolbar) return;
    toolbar.insertBefore(icon(ICON_DOWN, t("Run what depends on this"), "downstream"), toolbar.firstChild);
    toolbar.insertBefore(icon(ICON_SOURCE, t("Where this came from"), "provenance"), toolbar.firstChild);
    var found = model.type(index) === "code" ? markOf(index) : null, dep = section.querySelector(".nb-dep");
    if (dep) { dep.textContent = found ? found.text : ""; dep.hidden = !found; }
  }
  document.addEventListener("keydown", function (event) {
    if (!plan || !plan.contains(document.activeElement)) return;
    event.stopPropagation();                            // the notebook's own keys (A, B, D D...) stay out of the bar
    if (event.key === "Escape") { event.preventDefault(); var cell = plan.closest(".nb-cell"); closePlan(); if (cell) cell.focus(); }
  }, true);
  nb.on("provenance", function (index) { if (on) source(index); });
  nb.on("downstream", function (index) { if (on && control()) downstream(index); });
  nb.on("changed", function (change) {
    if (!on) return;
    if (change && change.ran) { if (change.run) waiting[change.run] = waiting[change.run] || 0; schedule(); }
    else marks();
  });
  nb.on("built", function () { if (on) marks(); });
  document.addEventListener("visibilitychange", function () { if (on && !document.hidden) schedule(); });   // a file edited meanwhile
  nb.on("state", function (state) {
    var browser = !!(state && state.browser && state.browser.on && state.browser.records);
    if (on || !state || !state.is_owner || (!browser && (!state.enabled || state.reason))) return;
    on = true;
    var before = nb.decorate;
    nb.decorate = function (section, index) { if (before) before(section, index); decorate(section, index); };
    for (var i = 0; i < model.cells.length; i++) { var section = sectionOf(i); if (section) decorate(section, i); }
    document.querySelector(".nb").classList.add("has-provenance");
    load();
  });
  root.CodiCEBookProvenance = { reload: load, records: function () { return records; }, markOf: markOf };
})(window);
