// The code kind's editor (kinds/code.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js): the snippet in CodeMirror 6 — the bundle the CodiCEBook uses (kinds/vendor/codemirror-*.js, a
// file of the version, fetched only now) — with line numbers, its own undo / redo, search (Ctrl+F), line wrapping,
// highlighting (Python, shell, Julia and R by their grammars; the C-like languages, SQL and the others by a small
// tokenizer of keywords, strings, comments and numbers; the page highlights every language once saved), and the language,
// which names the file (snippet.<extension>). Save publishes the file; a new extension removes the old file.
// Preview (HTML, SVG, Markdown, CSS) shows the code beside the editor (below it on a phone) and follows the typing;
// Run (Python, JavaScript) runs it in this browser, the output below: assets/code_run.js, loaded at the first press
// from the file main.code[data-run] names, as for a reader. CodeMirror comes from main.code[data-editor] (else the
// data's own path).
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el, given = E.data || {};
  var view = document.querySelector("main.code");
  if (!view) return;
  var LANGUAGES = [["Plain text", "txt"], ["Python", "py"], ["JavaScript", "js"], ["TypeScript", "ts"], ["JSX", "jsx"],
    ["TSX", "tsx"], ["HTML", "html"], ["CSS", "css"], ["JSON", "json"], ["YAML", "yaml"], ["TOML", "toml"],
    ["Markdown", "md"], ["SQL", "sql"], ["Shell", "sh"], ["Rust", "rs"], ["Go", "go"], ["C", "c"], ["C++", "cpp"],
    ["C#", "cs"], ["Java", "java"], ["Kotlin", "kt"], ["Swift", "swift"], ["Ruby", "rb"], ["PHP", "php"], ["Lua", "lua"],
    ["R", "r"], ["Julia", "jl"], ["Haskell", "hs"], ["LaTeX", "tex"], ["XML", "xml"]];
  var path = given.path || "snippet.txt", present = [path];
  var start = { ext: path.slice("snippet.".length) || "txt", code: given.code || "" };
  var CM = null, cm = null, wrap = false, wraps = null, language = null;
  var RUNNERS = { py: "python", js: "javascript", mjs: "javascript", cjs: "javascript" };
  var PREVIEWS = { html: "html", htm: "html", svg: "svg", md: "markdown", markdown: "markdown", css: "css" };
  var shown = null, output = null, loading = null;

  function runKit() {                   // assets/code_run.js, as code.js loads it for a reader
    if (root.CarlEgidCodeRun) return Promise.resolve(root.CarlEgidCodeRun);
    if (!loading) {
      loading = new Promise(function (resolve, reject) {
        var src = view.getAttribute("data-run"), script = document.createElement("script");
        if (!src) { reject(new Error("no run code")); return; }
        script.src = src;
        script.onload = function () { if (root.CarlEgidCodeRun) resolve(root.CarlEgidCodeRun); else reject(new Error("no run code")); };
        script.onerror = function () { loading = null; reject(new Error("no run code")); };
        document.head.appendChild(script);
      });
    }
    return loading;
  }

  function files(model) {
    var name = "snippet." + model.ext, out = {};
    out[name] = model.code;
    present.forEach(function (old) { if (old !== name) out[old] = null; });
    return out;
  }
  function binding(list, key) {
    for (var i = 0; i < list.length; i++) if (list[i].key === key) return list[i].run;
    return null;
  }
  var WORDS = {
    c: "if else for while do switch case default break continue return goto struct union enum typedef sizeof static const extern void int char float double long short unsigned signed auto register volatile inline true false NULL nullptr class public private protected virtual template typename namespace using new delete this try catch throw operator friend",
    js: "if else for while do switch case default break continue return function var let const class extends new delete this super typeof instanceof in of import export from as async await yield try catch finally throw true false null undefined void static get set interface type enum implements readonly public private protected abstract declare keyof namespace any unknown never string number boolean",
    rs: "fn let mut const static if else match for while loop break continue return struct enum impl trait pub use mod crate self Self super where as in ref move async await dyn unsafe type true false Some None Ok Err",
    go: "func var const type struct interface map chan package import if else for range switch case default break continue return go defer select fallthrough goto true false nil",
    java: "class interface enum extends implements new this super if else for while do switch case default break continue return try catch finally throw throws public private protected static final abstract void int long double float boolean char byte short import package true false null var val fun when object data companion override open in is as",
    sql: "select from where and or not insert into values update set delete create table drop alter index join left right inner outer on group by order having limit offset as distinct union all null is in like between case when then else end primary key foreign references default",
    rb: "def end if elsif else unless while until for in do return class module self nil true false and or not begin rescue ensure yield then case when require",
    php: "function if else elseif for foreach while do switch case default break continue return class new public private protected static echo null true false array as use namespace try catch throw",
    lua: "function local if then else elseif end for while do repeat until return break in and or not nil true false",
    hs: "module import where let in if then else case of data type class instance deriving do return",
    swift: "func var let if else for while repeat switch case default break continue return struct class enum protocol extension import guard in nil true false self init",
    cs: "class struct interface enum namespace using public private protected internal static readonly const void int string bool var new this base if else for foreach while do switch case default break continue return try catch finally throw true false null async await",
    css: "important inherit initial unset auto none", other: ""
  };
  var FAMILY = { c: "c", h: "c", cpp: "c", hpp: "c", js: "js", mjs: "js", ts: "js", tsx: "js", jsx: "js", json: "js",
                 rs: "rs", go: "go", java: "java", kt: "java", sql: "sql", rb: "rb", php: "php", lua: "lua", hs: "hs",
                 swift: "swift", cs: "cs", css: "css" };
  function tokenizer(ext) {             // keywords, strings, comments and numbers for the languages without a grammar
    var words = {}, hash = /^(rb|yaml|yml|toml|r|pl|nim|cr)$/.test(ext), dash = ext === "sql" || ext === "lua" || ext === "hs";
    (WORDS[FAMILY[ext] || "other"] || "").split(" ").forEach(function (word) { if (word) words[word] = true; });
    var mode = { name: ext, startState: function () { return { block: false, quote: "" }; }, token: token };
    return mode;
    function token(stream, state) {
        if (state.block) { if (stream.skipTo("*/")) { stream.next(); stream.next(); state.block = false; } else stream.skipToEnd(); return "comment"; }
        if (state.quote) { while (!stream.eol()) { var c = stream.next(); if (c === "\\") stream.next(); else if (c === state.quote) { state.quote = ""; break; } } return "string"; }
        if (stream.eatSpace()) return null;
        if (stream.match("//") || (hash && stream.match("#")) || (dash && stream.match("--"))) { stream.skipToEnd(); return "comment"; }
        if (stream.match("/*")) { state.block = true; return "comment"; }
        if (stream.match("<!--")) { stream.skipTo("-->") ? stream.match("-->") : stream.skipToEnd(); return "comment"; }
        var ch = stream.peek();
        if (ch === "\"" || ch === "'" || ch === "`") { state.quote = stream.next(); return token(stream, state); }
        if (stream.match(/^-?(?:0x[\da-f]+|\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?)/i)) return "number";
        if (stream.match(/^[A-Za-z_$][\w$]*/)) return words[stream.current()] || words[stream.current().toLowerCase()] && ext === "sql" ? "keyword" : null;
        stream.next();
        return null;
    }
  }
  function grammar(ext) { return [syntax(ext), CM.indentUnit.of(/^(py|rs|java|kt|cs|swift|php|c|cpp|h|hpp|go|jl)$/.test(ext) ? "    " : "  ")]; }
  function syntax(ext) {
    if (ext === "py") return CM.python();
    if (ext === "sh" || ext === "bash") return CM.StreamLanguage.define(CM.shell);
    if (ext === "jl") return CM.StreamLanguage.define(CM.julia);
    if (ext === "r") return CM.StreamLanguage.define(CM.r);
    if (ext === "txt" || ext === "md") return [];
    return CM.StreamLanguage.define(tokenizer(ext));
  }
  // the line numbers: a data-n on every line drawn (the bundle has no gutter), shown by the style sheet
  function numbers() {
    function paint(v) {
      var builder = new CM.RangeSetBuilder(), doc = v.state.doc;
      v.visibleRanges.forEach(function (range) {
        for (var pos = range.from; pos <= range.to;) {
          var line = doc.lineAt(pos);
          builder.add(line.from, line.from, CM.Decoration.line({ attributes: { "data-n": String(line.number) } }));
          pos = line.to + 1;
        }
      });
      return builder.finish();
    }
    return CM.ViewPlugin.fromClass(function (v) {
      this.decorations = paint(v);
      this.update = function (u) { if (u.docChanged || u.viewportChanged) this.decorations = paint(u.view); };
    }, { decorations: function (plugin) { return plugin.decorations; } });
  }

  function draw(host, model, ed) {
    if (cm) { cm.destroy(); cm = null; }
    if (shown) { shown.destroy(); shown = null; }
    if (output) { output.destroy(); output = null; }
    var bar = el("div", "co-bar");
    var pick = el("label", "ce-field co-lang");
    pick.appendChild(el("span", "ce-label", t("Language")));
    var select = el("select");
    select.setAttribute("data-k", "lang");
    var known = LANGUAGES.some(function (entry) { return entry[1] === model.ext; });
    (known ? LANGUAGES : LANGUAGES.concat([[model.ext, model.ext]])).forEach(function (entry) {
      var option = el("option", "", entry[0] + " (." + entry[1] + ")");
      option.value = entry[1];
      option.selected = entry[1] === model.ext;
      select.appendChild(option);
    });
    select.addEventListener("change", function () {
      model.ext = select.value;
      name.textContent = "snippet." + model.ext;
      cm.dispatch({ effects: language.reconfigure(grammar(model.ext)) });
      if (shown && !PREVIEWS[model.ext]) closePreview();
      else if (shown) shown.show(PREVIEWS[model.ext], model.code, true);
      tools();
      ed.changed();
    });
    pick.appendChild(select);
    bar.appendChild(pick);
    var file = el("p", "co-file");
    file.appendChild(el("span", "ce-label", t("File name")));
    var name = el("code", "", "snippet." + model.ext);
    file.appendChild(name);
    bar.appendChild(file);
    bar.appendChild(el("span", "ce-grow"));
    var search = ed.button("⌕ " + t("Search"), "", function () {
      var open = binding(CM.searchKeymap, "Mod-f");
      cm.focus();
      if (open) open(cm);
    });
    var lines = ed.button("↩ " + t("Wrap lines"), "", function () {
      wrap = !wrap;
      lines.setAttribute("aria-pressed", String(wrap));
      cm.dispatch({ effects: wraps.reconfigure(wrap ? CM.EditorView.lineWrapping : []) });
    });
    lines.setAttribute("aria-pressed", String(wrap));
    var work = el("div", "co-work"), below = el("div", "co-below");
    function closePreview() {
      if (shown) shown.destroy();
      shown = null;
      work.classList.remove("co-split");
      tools();
    }
    var preview = ed.button("◧ " + t("Preview"), "", function () {
      if (shown) { closePreview(); return; }
      runKit().then(function (R) {
        if (shown || !PREVIEWS[model.ext]) return;
        shown = R.preview(work, view.getAttribute("data-md"), function () { closePreview(); preview.focus(); });
        work.classList.add("co-split");
        shown.show(PREVIEWS[model.ext], model.code, true);
        tools();
      }, function () {});
    });
    var runIt = ed.button("▶ " + t("Run"), "", function () {
      runKit().then(function (R) {
        if (!RUNNERS[model.ext]) return;
        if (!output) output = R.output(below, function () { output.destroy(); output = null; runIt.focus(); });
        output.run(RUNNERS[model.ext], model.code);
      }, function () {});
    });
    function tools() {
      preview.hidden = !PREVIEWS[model.ext];
      preview.setAttribute("aria-pressed", String(!!shown));
      runIt.hidden = !RUNNERS[model.ext];
      if (output && !RUNNERS[model.ext]) { output.destroy(); output = null; }
    }
    tools();
    bar.appendChild(search);
    bar.appendChild(lines);
    bar.appendChild(preview);
    bar.appendChild(runIt);
    host.appendChild(bar);
    var box = el("div", "co-editor");
    work.appendChild(box);
    host.appendChild(work);
    host.appendChild(below);
    language = new CM.Compartment();
    wraps = new CM.Compartment();
    cm = new CM.EditorView({
      parent: box,
      state: CM.EditorState.create({ doc: model.code, extensions: [
        CM.history(), CM.drawSelection(), CM.highlightActiveLine(), CM.highlightSelectionMatches(), numbers(),
        CM.indentOnInput(), CM.bracketMatching(), CM.closeBrackets(), CM.syntaxHighlighting(CM.classHighlighter),
        CM.EditorState.tabSize.of(4), language.of(grammar(model.ext)), wraps.of(wrap ? CM.EditorView.lineWrapping : []),
        CM.keymap.of([].concat(CM.closeBracketsKeymap, CM.searchKeymap, CM.historyKeymap, CM.defaultKeymap, [CM.indentWithTab])),
        CM.EditorView.contentAttributes.of({ "aria-label": t("Code"), spellcheck: "false", "data-k": "code" }),
        CM.EditorView.updateListener.of(function (update) {
          if (!update.docChanged) return;
          model.code = update.state.doc.toString();
          if (shown) shown.show(PREVIEWS[model.ext], model.code);       // debounced in code_run.js
          ed.changed("code");
        })
      ] })
    });
  }
  function run(key) { return function () { var command = cm && binding(CM.historyKeymap, key); if (command) { command(cm); cm.focus(); } }; }

  function mount() {
    CM = root.CodeMirror6;
    if (!CM) return;
    E.mount({ name: "code", model: start, view: [view], empty: !start.code.trim(), files: files, draw: draw,
              undo: run("Mod-z"), redo: run("Mod-y"),
              saved: function (sent) { present = Object.keys(sent).filter(function (key) { return sent[key] !== null; }); },
              opened: function () { if (cm) cm.focus(); } });
  }
  if (root.CodeMirror6) { mount(); return; }
  var script = document.createElement("script");
  // the page's data-editor first: on the artifacts origin it is the one shared address (serving.shared_vendor)
  script.src = view.getAttribute("data-editor") || given.editor;
  script.onload = mount;
  document.head.appendChild(script);
})(window);
