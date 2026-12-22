// The mermaid kind's source editor, as Mermaid Live has it (kinds/mermaid.py; loaded for the owner or an editor by
// assets/edit_boot.js, on assets/edit_core.js): "Edit source" opens diagram.mmd in CodeMirror 6 (the bundle the code
// kind uses, a file of the version fetched with the button: line numbers, own undo / redo, search) beside the drawing,
// which is drawn again DEBOUNCE_MS after the typing stops (assets/mermaid.js CarlEgidMermaid.draw, the readable first
// view kept). Code Mermaid cannot read leaves the last good drawing in place, dimmed, and says what is wrong in plain
// words (the line, marked in the editor too; Mermaid's own message under "details"); the autosave and Done wait for
// a diagram that draws, Save (Ctrl+S) publishes what is written. Text always goes in as text.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el, given = E.data || {}, M = root.CarlEgidMermaid;
  var view = document.querySelector("main.diagram"), stage = document.getElementById("diagram");
  if (!view || !M) return;
  var DEBOUNCE_MS = 250, CLOSERS = { SQE: 1, PE: 1, DIAMOND_STOP: 1, STADIUMEND: 1, SUBROUTINEEND: 1, CYLINDEREND: 1,
    DOUBLECIRCLEEND: 1, TAGEND: 1, TRAPEND: 1, INVTRAPEND: 1, "-)": 1 };
  var CM = null, cm = null, timer = 0, problem = null, badLine = 0, chip = null, box = null, drawn = given.code || "";
  var waiting = null;                                           // opened before CodeMirror came: drawn when it does
  var WORDS = ("flowchart graph sequenceDiagram classDiagram stateDiagram stateDiagram-v2 erDiagram journey gantt pie " +
    "quadrantChart requirementDiagram gitGraph mindmap timeline sankey-beta xychart-beta block-beta packet-beta " +
    "architecture-beta kanban subgraph end participant actor note loop alt else opt par and critical break rect " +
    "activate deactivate autonumber class state title section dateFormat axisFormat style classDef linkStyle click " +
    "direction TB TD BT RL LR over of left right as").split(" ");
  var KEY = {};
  WORDS.forEach(function (word) { KEY[word] = true; });

  // ----- Mermaid's error in plain words ----------------------------------------------------------------------------
  function lineOf(error, code) {
    var text = String((error && error.message) || error || ""), lines = code.split("\n").length;
    var found = /on line (\d+)/i.exec(text), at = /at offset: (\d+)/i.exec(text);
    var line = found ? +found[1] : at ? code.slice(0, +at[1]).split("\n").length : 0;
    while (line > 1 && line > lines) line -= 1;                 // the end of the text: its last line
    while (line > 1 && !code.split("\n")[line - 1].trim()) line -= 1;
    return line;
  }
  function plain(error, code) {
    var text = String((error && (error.message || error.str)) || error || ""), hash = (error && error.hash) || {};
    if ((error && error.name === "UnknownDiagramError") || /No diagram type detected/i.test(text)) {
      return { line: 1, text: t("The first line should name the kind of diagram, for example flowchart TD, sequenceDiagram or pie") };
    }
    var line = lineOf(error, code) || 1, token = String(hash.token === undefined || hash.token === null ? "" : hash.token);
    var got = (/got '([^']+)'/.exec(text) || [])[1] || token, word = String(hash.text || "").trim();
    var odd = /unexpected character: ->(.+?)<-/.exec(text);
    var closing = (hash.expected || []).some(function (name) { return CLOSERS[String(name).replace(/'/g, "")]; });
    if (closing && !word) return { line: line, text: t("Line {line}: a bracket opened here is not closed", { line: line }) };
    if (/^(EOF|NEWLINE|EOF_IN_STRUCT)$/.test(got)) return { line: line, text: t("Line {line} stops before it is complete", { line: line }) };
    if (odd || word) return { line: line, text: t("Line {line}: “{word}” is not expected here", { line: line, word: (odd ? odd[1] : word).slice(0, 40) }) };
    return { line: line, text: t("Line {line}: Mermaid cannot read this", { line: line }) };
  }

  // ----- drawing as the text changes --------------------------------------------------------------------------------
  function later(code) {
    clearTimeout(timer);
    chip.textContent = "…";
    chip.className = "mm-chip";
    timer = setTimeout(function () { timer = 0; attempt(code); }, DEBOUNCE_MS);
  }
  function attempt(code) {
    return M.draw(code).then(function (error) {
      var current = !cm || cm.state.doc.toString() === code;
      if (error === false) { if (current) later(code); return; }   // replaced (a new theme): drawn again after it
      if (!current) return;                                      // the text moved on: its own drawing is coming
      problem = error ? plain(error, code) : null;
      if (!error) drawn = code;
      show(error);
    });
  }
  function show(error) {
    stage.classList.toggle("mm-stale", !!problem);
    chip.textContent = problem ? "⚠" : "✓ " + t("Drawn");
    chip.className = "mm-chip " + (problem ? "mm-bad" : "mm-ok");
    box.textContent = "";
    box.hidden = !problem;
    badLine = problem ? problem.line : 0;
    if (cm) cm.dispatch({});                                    // the marked line drawn again
    if (!problem) return;
    box.appendChild(el("strong", "", problem.text));
    box.appendChild(el("p", "mm-kept", t("The drawing shown is the last one that worked")));
    var more = el("details"), raw = String((error && (error.message || error.str)) || error);
    more.appendChild(el("summary", "", t("Mermaid's own message")));
    more.appendChild(el("pre", "", raw.slice(0, 2000)));
    box.appendChild(more);
  }

  // ----- CodeMirror: Mermaid's words, the line numbers, the line with the problem ----------------------------------
  function language() {
    return CM.StreamLanguage.define({ name: "mermaid", startState: function () { return {}; }, token: function (stream) {
      if (stream.eatSpace()) return null;
      if (stream.match("%%")) { stream.skipToEnd(); return "comment"; }
      if (stream.match(/^"[^"]*"?/)) return "string";
      if (stream.match(/^\|[^|]*\|?/)) return "string";
      if (stream.match(/^<?(?:[-=.]{2,}|~~~)[>ox)]?>?/)) return "operator";
      if (stream.match(/^\d+(?:\.\d+)?%?/)) return "number";
      if (stream.match(/^[A-Za-z][\w-]*/)) return KEY[stream.current()] ? "keyword" : null;
      stream.next();
      return null;
    } });
  }
  function marks() {
    function paint(v) {
      var builder = new CM.RangeSetBuilder(), doc = v.state.doc;
      v.visibleRanges.forEach(function (range) {
        for (var pos = range.from; pos <= range.to;) {
          var line = doc.lineAt(pos), attrs = { "data-n": String(line.number) };
          if (line.number === badLine) attrs["class"] = "mm-bad-line";
          builder.add(line.from, line.from, CM.Decoration.line({ attributes: attrs }));
          pos = line.to + 1;
        }
      });
      return builder.finish();
    }
    return CM.ViewPlugin.fromClass(function (v) {
      this.decorations = paint(v);
      this.update = function (u) { this.decorations = paint(u.view); };
    }, { decorations: function (plugin) { return plugin.decorations; } });
  }
  function binding(list, key) {
    for (var i = 0; i < list.length; i++) if (list[i].key === key) return list[i].run;
    return null;
  }

  function draw(host, model, ed) {
    var caret = cm ? cm.state.selection.main.head : -1;         // drawn again (Done waiting): the caret stays
    if (cm) { cm.destroy(); cm = null; }
    var bar = el("div", "co-bar mm-bar");
    bar.appendChild(el("strong", "mm-title", t("Diagram source")));
    if (!CM) { bar.appendChild(el("span", "mm-chip", "…")); host.appendChild(bar); waiting = ed; return; }
    chip = el("span", "mm-chip mm-ok", "✓ " + t("Drawn"));
    chip.setAttribute("aria-live", "polite");
    bar.appendChild(chip);
    bar.appendChild(el("span", "ce-grow"));
    bar.appendChild(ed.button("⌕ " + t("Search"), "", function () {
      var open = binding(CM.searchKeymap, "Mod-f");
      cm.focus();
      if (open) open(cm);
    }));
    host.appendChild(bar);
    var frame = el("div", "co-editor mm-editor");
    host.appendChild(frame);
    box = el("div", "mm-problem");
    box.setAttribute("role", "status");
    box.hidden = true;
    host.appendChild(box);
    cm = new CM.EditorView({
      parent: frame,
      state: CM.EditorState.create({ doc: model.code, selection: caret >= 0 && caret <= model.code.length ? { anchor: caret } : undefined, extensions: [
        CM.history(), CM.drawSelection(), CM.highlightActiveLine(), CM.highlightSelectionMatches(), marks(),
        CM.bracketMatching(), CM.closeBrackets(), CM.syntaxHighlighting(CM.classHighlighter), language(),
        CM.EditorState.tabSize.of(4), CM.EditorView.lineWrapping,
        CM.keymap.of([].concat(CM.closeBracketsKeymap, CM.searchKeymap, CM.historyKeymap, CM.defaultKeymap, [CM.indentWithTab])),
        CM.EditorView.contentAttributes.of({ "aria-label": t("Diagram source"), spellcheck: "false", "data-k": "code" }),
        CM.EditorView.updateListener.of(function (update) {
          if (!update.docChanged) return;
          model.code = update.state.doc.toString();
          later(model.code);
          ed.changed("code");
        })
      ] })
    });
    if (caret >= 0) cm.dispatch({ scrollIntoView: true });
    if (model.code !== drawn) later(model.code); else show(null);   // a restored draft is drawn too
  }
  function run(key) { return function () { var command = cm && binding(CM.historyKeymap, key); if (command) { command(cm); cm.focus(); } }; }

  function mount() {
    E.mount({ name: "mermaid", model: { code: given.code || "" }, view: [view], live: true, draw: draw,
              files: function (model) { return { "diagram.mmd": model.code }; },
              undo: run("Mod-z"), redo: run("Mod-y"),
              hold: function () { return !!problem || !!timer; },
              check: function () { return problem ? { key: "code", message: problem.text } : null; },
              opened: function () { requestAnimationFrame(M.refit); if (cm) cm.focus(); },
              closed: function () {
                clearTimeout(timer);
                timer = 0;
                stage.classList.remove("mm-stale");
                requestAnimationFrame(M.refit);
              } });
    var opener = document.querySelector(".ce-edit-btn");
    if (opener) opener.textContent = "✎ " + t("Edit source");
  }
  function arrived() {                                          // the button is there before CodeMirror (444 KB)
    CM = root.CodeMirror6 || null;
    var ed = waiting;
    waiting = null;
    if (CM && ed && document.body.classList.contains("ce-editing")) { ed.redraw(); if (cm) cm.focus(); }
  }
  mount();
  if (root.CodeMirror6) { arrived(); return; }
  var script = document.createElement("script");
  script.src = given.editor;
  script.onload = arrived;
  document.head.appendChild(script);
})(window);
