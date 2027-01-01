// The notebook kind (CodiCEBook), its own packages (interface.notebook_environments; runtime/kernel_env.py): the
// notebook DECLARES what it needs in its own metadata (codicebook_environment.requirements), the owner approves that
// list once in the interface's own dialog (carlegid.kernel.environment(true): the page only asks for it, the engine
// records who, when and what), CarlEgid builds the notebook's environment once and its kernel runs there.
// Installing is declaring: a cell's !pip install never runs (the engine refuses it); this panel offers to declare
// what such cells name. Opening somebody else's notebook says what it needs and what this machine lacks, and nothing
// is built, downloaded or run until the owner's click. Only for the owner, with both switches on.
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.kernel ? root.carlegid : null;
  var nb = root.CodiCEBook;
  if (!g || !nb || typeof g.kernel.environment !== "function") return;
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender, model = nb.model;
  var KEY = "codicebook_environment", POLL_MS = 2500, MAX = 100;
  var OP = "(?:===|==|!=|<=|>=|~=|<|>)\\s*[A-Za-z0-9.*+!_-]+";
  var LINE = new RegExp("^([A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?)\\s*(\\[\\s*[A-Za-z0-9._-]+(?:\\s*,\\s*[A-Za-z0-9._-]+)*\\s*\\])?\\s*(" + OP + "(?:\\s*,\\s*" + OP + ")*)?$");
  var INSTALL = /^\s*[!%]{1,2}\s*(?:(?:python3?(?:\.\d+)?|py)\s+-m\s+)?(?:pip3?(?:\.\d+)?|uv\s+pip|uv|conda|mamba|micromamba)\s+(?:install|add)\b(.*)$/i;
  var SAY = "Packages are code written by others and run with these cells: declare only what you trust. CarlEgid's own environment is never changed, and a cell never installs anything: declare packages here instead.";
  var started = false, state = null, open = false, polling = 0, asked = [];
  var button = null, panel = null, nodes = {};

  function report(error) {
    var text = error && error.message ? error.message : String(error || "");
    if (text) nb.toast(text);
  }
  // one line as the engine writes it (kernel_env.parse_requirements): the name normalised, no spaces; "" = not one
  function normal(line) {
    var found = LINE.exec(String(line || "").trim());
    if (!found) return "";
    return found[1].replace(/[-_.]+/g, "-").toLowerCase() + (found[2] || "").replace(/\s+/g, "").toLowerCase() + (found[3] || "").replace(/\s+/g, "");
  }
  function nameOf(line) { return String(line).split(/[\[<>=!~ ]/)[0]; }
  function sorted(list) {
    var byName = {};
    list.forEach(function (line) { var n = normal(line); if (n) byName[nameOf(n)] = n; });
    return Object.keys(byName).map(function (name) { return byName[name]; }).sort();   // as the engine: by line
  }
  function current() {
    try {
      var block = (JSON.parse(model.head + model.tail).metadata || {})[KEY];
      return sorted(block && Array.isArray(block.requirements) ? block.requirements : []);
    } catch (error) { return []; }
  }
  function setList(list) {
    var clean = sorted(list).slice(0, MAX);
    if (model.setNotebookMeta(KEY, clean.length ? { requirements: clean } : undefined)) nb.emit("changed", { meta: true });
    draw();
  }
  function unsaved() { return !!state && JSON.stringify(current()) !== JSON.stringify(state.declared || []); }

  // what the cells ask to install (their lines never run): the names not declared yet
  function askedNames() {
    var declared = {}, found = [];
    current().forEach(function (line) { declared[nameOf(line)] = true; });
    for (var i = 0; i < model.cells.length; i++) {
      if (model.type(i) !== "code") continue;
      model.source(i).split("\n").forEach(function (line) {
        var hit = INSTALL.exec(line);
        if (!hit) return;
        var skip = false;
        hit[1].split(/&&|\|\||;|\||#/)[0].trim().split(/\s+/).forEach(function (token) {
          token = token.replace(/^['"]|['"]$/g, "");
          if (skip) { skip = false; return; }
          if (!token) return;
          if (token.charAt(0) === "-") { skip = /^(-r|-c|-e|-i|-f|-t|-n|-p|--requirement|--constraint|--editable|--index-url|--extra-index-url|--find-links|--target|--prefix|--root|--name)$/.test(token); return; }
          var n = normal(token);
          if (n && !declared[nameOf(n)] && found.indexOf(n) < 0) found.push(n);
        });
      });
    }
    return found;
  }

  // ----- drawing -------------------------------------------------------------------------------------------------
  function el(tag, cls, text) { return R.el(tag, cls, text); }
  function build() {
    var row = document.querySelector(".nb-top .nb-row");
    button = el("button", "nb-pkg");
    button.type = "button";
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "nb-pkg-panel");
    var anchor = row && (row.querySelector(".nb-access") || row.querySelector(".nb-run"));
    if (row) row.insertBefore(button, anchor ? anchor.nextSibling : null);
    button.addEventListener("click", function () { toggle(!open); });

    panel = el("section", "nb-pkg-panel");
    panel.id = "nb-pkg-panel";
    panel.hidden = true;
    panel.setAttribute("aria-label", t("Packages of this CodiCEBook"));
    var head = panel.appendChild(el("div", "nb-pkg-head"));
    head.appendChild(el("h2", "", t("Packages of this CodiCEBook")));
    nodes.state = head.appendChild(el("span", "nb-pkg-state"));
    nodes.state.setAttribute("role", "status");
    var close = head.appendChild(el("button", "nb-pkg-close", "×"));
    close.type = "button";
    close.setAttribute("aria-label", t("Close"));
    close.title = t("Close");
    close.addEventListener("click", function () { toggle(false); button.focus(); });
    nodes.list = panel.appendChild(el("ul", "nb-pkg-list"));
    nodes.list.addEventListener("click", function (event) {
      var node = event.target.closest("[data-drop]");
      if (!node) return;
      var drop = node.getAttribute("data-drop");
      setList(current().filter(function (line) { return line !== drop; }));
    });
    var form = panel.appendChild(el("form", "nb-pkg-add"));
    nodes.input = form.appendChild(el("input"));
    nodes.input.type = "text";
    nodes.input.spellcheck = false;
    nodes.input.setAttribute("autocomplete", "off");
    nodes.input.placeholder = t("A package and its versions, e.g. numpy>=1.26");
    nodes.input.setAttribute("aria-label", t("A package and its versions, e.g. numpy>=1.26"));
    var add = form.appendChild(el("button", "", t("Add")));
    add.type = "submit";
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      // "numpy >= 1.26, <2 pandas[parquet,s3]" -> numpy>=1.26,<2 and pandas[parquet,s3]
      var compact = nodes.input.value.replace(/\s*(===|==|!=|<=|>=|~=|<|>|,)\s*/g, "$1");
      var lines = compact.split(/\s+|,(?=[A-Za-z])(?![^\[]*\])/).filter(Boolean), bad = lines.filter(function (line) { return !normal(line); });
      if (bad.length) { nb.toast(t("Not a package line: {line}. A name, extras and versions only", { line: bad[0] })); return; }
      nodes.input.value = "";
      setList(current().concat(lines));
    });
    nodes.ask = panel.appendChild(el("p", "nb-pkg-ask"));
    nodes.notes = panel.appendChild(el("div", "nb-pkg-notes"));
    var actions = panel.appendChild(el("div", "nb-pkg-actions"));
    nodes.build = actions.appendChild(el("button", "primary", t("Build the environment")));
    nodes.build.type = "button";
    nodes.build.addEventListener("click", buildNow);
    nodes.approved = actions.appendChild(el("span", "nb-pkg-approved"));
    panel.appendChild(el("p", "nb-pkg-say", t(SAY)));
    nodes.log = panel.appendChild(el("details", "nb-pkg-log"));
    nodes.log.appendChild(el("summary", "", t("Build log")));
    nodes.logText = nodes.log.appendChild(el("pre"));
    var bar = document.querySelector(".nb-run-bar") || document.querySelector(".nb-top");
    if (bar) bar.parentNode.insertBefore(panel, bar.nextSibling);
  }

  function toggle(value, fresh) {             // fresh: the state was just read, not asked again
    open = !!value;
    panel.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
    if (open && !fresh) { refresh(); setTimeout(function () { if (open) nodes.input.focus(); }, 0); }
  }

  function chip(line, kind) {
    var item = el("li", "nb-pkg-chip is-" + kind);
    item.appendChild(el("code", "", line));
    var drop = item.appendChild(el("button", "", "×"));
    drop.type = "button";
    drop.setAttribute("data-drop", line);
    drop.setAttribute("aria-label", t("Remove {name}", { name: line }));
    drop.title = t("Remove {name}", { name: line });
    item.title = kind === "built" ? t("Its own environment is built and ready")
      : kind === "missing" ? t("Downloaded when it builds: {names}", { names: line })
      : kind === "present" ? t("Taken from CarlEgid's environment: {names}", { names: line }) : t("Unsaved: the list is saved before it builds");
    return item;
  }
  function line(cls, text) { return el("p", cls, text); }

  function draw() {
    if (!button) return;
    var list = current(), s = state || {}, missing = s.missing || [], dirty = unsaved();
    asked = askedNames();
    var said = !list.length ? t("No packages declared: the cells run in CarlEgid's environment, read-only")
      : dirty ? t("Unsaved: the list is saved before it builds")
      : s.building ? t("Building… the network reaches only the package registries")
      : s.ok === false ? t("The build failed: {detail}", { detail: s.detail || "?" })
      : s.built ? t("Its own environment is built and ready") : t("Not built yet");
    var kind = !list.length ? "none" : s.building ? "busy" : (s.built && !dirty) ? "ok" : "warn";
    button.textContent = list.length ? t("Packages · {count}", { count: list.length }) : t("Packages");
    button.className = "nb-pkg is-" + (asked.length && kind === "none" ? "warn" : kind);
    button.title = said;
    nodes.state.textContent = said;
    nodes.state.className = "nb-pkg-state is-" + kind;
    nodes.list.textContent = "";
    list.forEach(function (one) {
      var saved = (s.declared || []).indexOf(one) >= 0;
      nodes.list.appendChild(chip(one, !saved ? "unsaved" : s.built ? "built" : missing.indexOf(one) >= 0 ? "missing" : "present"));
    });
    nodes.ask.textContent = "";
    nodes.ask.hidden = !asked.length;
    if (asked.length) {
      nodes.ask.appendChild(el("span", "", t("Cells ask to install: {names}", { names: asked.join(", ") })));
      var declare = nodes.ask.appendChild(el("button", "", t("Declare them")));
      declare.type = "button";
      declare.addEventListener("click", function () { setList(current().concat(asked)); });
    }
    nodes.notes.textContent = "";
    if (s.refused && s.refused.length) nodes.notes.appendChild(line("is-warn", t("Not valid, never built: {lines}", { lines: s.refused.join(", ") })));
    if (!dirty && !s.built && missing.length) nodes.notes.appendChild(line("is-warn", t("Downloaded when it builds: {names}", { names: missing.join(", ") })));
    if (!dirty && !s.built && (s.present || []).length) nodes.notes.appendChild(line("", t("Taken from CarlEgid's environment: {names}", { names: s.present.join(", ") })));
    if (s.built && !dirty && s.running !== null && s.running !== undefined && s.running !== s.key) nodes.notes.appendChild(line("is-warn", t("Applies when the kernel restarts")));
    var approved = s.approved && !dirty ? s.approved : null;
    nodes.approved.textContent = approved ? t("Approved by {who} on {when}", { who: approved.by || "?", when: String(approved.at || "").replace("T", " ").slice(0, 16) }) : "";
    nodes.build.disabled = !list.length || !!s.building || (!!s.built && !dirty);
    nodes.build.hidden = !list.length;
    nodes.log.hidden = !s.log;
    nodes.logText.textContent = s.log || "";
    if (s.log && s.ok === false) nodes.log.open = true;
  }

  // ----- the engine: the state, the owner's approval and the build ------------------------------------------------
  function apply(found) {
    state = found || {};
    draw();
    clearTimeout(polling);
    if (state.building) polling = setTimeout(refresh, POLL_MS);
    return state;
  }
  function refresh() {
    var was = state && state.building;
    return g.kernel.environment(false).then(function (found) {
      apply(found);
      if (was && !found.building && root.CodiCEBookKernel && root.CodiCEBookKernel.reload) root.CodiCEBookKernel.reload();
      return found;
    }, report);
  }
  // the list saved first (the engine builds the SAVED notebook's list), then the owner's approval and the build
  function buildNow() {
    nodes.build.disabled = true;
    var first = unsaved() && nb.save ? Promise.resolve(nb.save()).then(refresh) : Promise.resolve(state);
    first.then(function () {
      if (unsaved()) throw new Error(t("Unsaved: the list is saved before it builds"));
      return g.kernel.environment(true);
    }).then(apply, function (error) { draw(); report(error); });
  }

  function start(now) {
    var browsed = !!now && now.where === "browser";    // the browser kernel has only Pyodide's packages: not this
    if (started) { button.hidden = browsed; if (browsed && open) toggle(false, true); return; }
    if (browsed || !now || !now.control || !now.state || !now.state.environments) return;
    started = true;
    build();
    draw();
    g.kernel.environment(false).then(function (found) {
      apply(found);
      if ((found.declared || []).length && !found.built && !found.building) toggle(true, true);   // says what it needs
    }, function () { return null; });
  }

  nb.on("kernel", start);
  nb.on("changed", function () { if (started) draw(); });
  nb.on("saved", function () { if (started) refresh(); });
})(window);
