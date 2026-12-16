// The notebook kind (CodiCEBook), the cell editor: ONE CodeMirror 6 view (kinds/vendor/codemirror-*.min.js, the
// global CodeMirror6, built by scripts/dev/vendor_codemirror/build.sh) moved to the cell being edited and taken away when
// it is left, never one per cell. An unfocused cell stays static highlighted text (notebook_render.js).
//
//   CodiCEBookEditor.load()      fetches the bundle once, off the first paint (the .nb element's data-editor names
//                                it; a page without it, like the standalone export, keeps the plain text box)
//   CodiCEBookEditor.ready()     true once the bundle is there
//   CodiCEBookEditor.create()    the editor notebook.js drives: attach(where, text, options, callbacks), value(),
//                                detach() -> the text; null before ready()
// Python by its real grammar with IPython's magics (%line, %%cell, !shell, ?help) coloured as magics, not errors, and
// a %%bash / %%sh cell as shell; Julia, R and shell by their modes; Markdown and raw cells as plain text. Completion,
// first layer: the language's words and the words already written in the notebook, never inside a string or a
// comment; second layer, only while the notebook's kernel runs (options.complete, notebook_kernel.js: the owner's,
// idle): the kernel's own names (a DataFrame's columns, an object's methods, after a dot too), merged with the first
// when they come (an answer older than the cursor is dropped; the words never wait for it). Third, only on Ctrl+Space
// and only with the assistant on (options.suggest, notebook_assist.js): the completion MODEL's suggestion, which is
// invented text, never what the kernel holds. Every option sits under the heading of where it comes from (the
// notebook's words, the kernel's memory, the model's invention) and the model's is styled apart (nb-opt-model, its
// own heading and colour, the disclaimer beside it), so the two are never confused. Esc leaves the cell, Shift+Enter
// goes to the next one (running it, when the notebook runs), Ctrl+Enter runs it and stays, Tab indents.
(function (root) {
  "use strict";
  var loading = null;
  var KEYWORDS = {
    python: "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case print len range self abs dict list set tuple str int float bool open sum min max zip enumerate isinstance super sorted map filter round type format",
    julia: "function end if elseif else for while begin let module using import export return struct mutable abstract type macro quote do try catch finally true false nothing in const local global break continue println length collect push! map filter sum",
    r: "function if else for while repeat break next return TRUE FALSE NULL NA Inf NaN library require c list data.frame print paste length mean sum seq_along",
    shell: "if then else elif fi for in do done case esac while until function echo export cd ls cat grep"
  };
  var MAGIC_LINE = /^[ \t]*(%%?[\w.]+|!|\?)|\?\??[ \t]*$/, MAX_MAGIC_LINES = 2000;

  function ready() { return !!root.CodeMirror6; }
  function load() {
    if (ready()) return Promise.resolve(true);
    if (loading) return loading;
    var page = document.querySelector(".nb[data-editor]");
    if (!page) return Promise.resolve(false);
    loading = new Promise(function (resolve) {
      var script = document.createElement("script");
      script.src = page.getAttribute("data-editor");
      script.onload = function () { resolve(ready()); };
      script.onerror = function () { resolve(false); };
      document.head.appendChild(script);
    });
    return loading;
  }

  function create() {
    var CM = root.CodeMirror6;
    if (!CM) return null;
    var view = null, callbacks = null, attached = false;
    var t = root.CarlEgidKit ? root.CarlEgidKit.t : function (text) { return text; };
    function heading(cls, label) {          // a section's heading, with the class that colours it
      return { name: label, rank: cls === "words" ? 0 : cls === "kernel" ? 1 : 2, header: function () {
        var node = document.createElement("completion-section");
        node.className = "nb-sec nb-sec-" + cls;
        node.textContent = label;
        return node;
      } };
    }
    var WORDS = heading("words", t("Words of this notebook"));
    var KERNEL = heading("kernel", t("In the kernel's memory now"));
    var MODEL = heading("model", t("Suggested by the model: invented, not checked"));

    // IPython's magics: a mark over each magic line (the grammar would call them errors)
    var magicMark = CM.Decoration.mark({ class: "cm-magic" });
    var magics = CM.ViewPlugin.fromClass(function (v) {
      this.decorations = paint(v);
      this.update = function (update) { if (update.docChanged) this.decorations = paint(update.view); };
    }, { decorations: function (plugin) { return plugin.decorations; } });
    function paint(v) {                       // a cell is small: every line (at most MAX_MAGIC_LINES)
      var builder = new CM.RangeSetBuilder(), doc = v.state.doc;
      for (var n = 1; n <= Math.min(doc.lines, MAX_MAGIC_LINES); n++) {
        var line = doc.line(n);
        if (line.length && MAGIC_LINE.test(line.text)) builder.add(line.from, line.to, magicMark);
      }
      return builder.finish();
    }

    function languageOf(options, text) {
      if (options.kind !== "code") return [];
      var first = text.split("\n", 1)[0];
      if (/^%%(bash|sh)\b|^%%script\s+(ba)?sh\b/.test(first)) return [CM.StreamLanguage.define(CM.shell), magics];
      if (options.language === "julia") return [CM.StreamLanguage.define(CM.julia)];
      if (options.language === "r" || options.language === "ir") return [CM.StreamLanguage.define(CM.r)];
      return [CM.python(), magics];
    }

    function completions(options) {
      var language = options.kind === "code" ? (options.language === "ir" ? "r" : options.language || "python") : "";
      var fixed = (KEYWORDS[language] || "").split(" ").filter(Boolean);
      return function (context) {
        var word = context.matchBefore(/[A-Za-z_][\w!]*$/);       // a name, never a number or after a dot (a kernel's)
        if (!word || (word.from === word.to && !context.explicit)) return null;
        if (word.from > 0 && /[\w.]/.test(context.state.sliceDoc(word.from - 1, word.from))) return null;
        var head = word.text.charAt(0);
        var node = CM.syntaxTree(context.state).resolveInner(context.pos, -1);
        for (var n = node; n; n = n.parent) if (/String|Comment/.test(n.name)) return null;
        var seen = {}, list = [];
        function add(label, type) {
          if (seen[label] || label === word.text || label.charAt(0) !== head) return;
          seen[label] = 1;
          list.push({ label: label, type: type, section: WORDS });
        }
        fixed.forEach(function (label) { add(label, "keyword"); });
        (typeof options.words === "function" ? options.words() : []).forEach(function (label) { add(label, "variable"); });
        if (!list.length) return null;                     // nothing to offer: Esc stays free to leave the cell
        return { from: word.from, options: list, validFor: /^[\w!]*$/ };
      };
    }

    // the kernel's completion: asked with the whole cell and the cursor in code points (the Jupyter protocol's)
    var asked = 0;
    function points(text) {
      var n = 0;
      for (var i = 0; i < text.length; i++) { var c = text.charCodeAt(i); if (c < 0xdc00 || c > 0xdfff) n++; }
      return n;
    }
    function offsetOf(text, wanted) {
      var at = 0;
      for (var n = 0; at < text.length && n < wanted; n++) { var c = text.charCodeAt(at); at += c >= 0xd800 && c <= 0xdbff ? 2 : 1; }
      return at;
    }
    function kernelCompletions(options) {
      return function (context) {
        if (options.kind !== "code" || (options.language || "python") !== "python" || typeof options.complete !== "function") return null;
        var word = context.matchBefore(/[\w.]*$/);
        if (!context.explicit && (!word || word.from === word.to)) return null;
        for (var n = CM.syntaxTree(context.state).resolveInner(context.pos, -1); n; n = n.parent) if (/String|Comment/.test(n.name)) return null;
        var text = context.state.doc.toString(), mine = ++asked;
        var pending = options.complete(text, points(text.slice(0, context.pos)));
        if (!pending || typeof pending.then !== "function") return null;      // no kernel running: the words alone
        return pending.then(function (answer) {
          if (mine !== asked || context.aborted || !answer || !answer.matches || !answer.matches.length) return null;
          var from = offsetOf(text, answer.start), to = offsetOf(text, answer.end);
          if (to !== context.pos || from > to) return null;
          var seen = {}, list = [];
          answer.matches.forEach(function (label) { if (!seen[label]) { seen[label] = 1; list.push({ label: String(label), type: "kernel", section: KERNEL }); } });
          // typed on meanwhile: an answer older than the cursor, never shown (valid for nothing: asked again)
          var now = context.view && context.view.state;
          var stale = !!now && (now.doc !== context.state.doc || now.selection.main.head !== context.pos);
          return { from: from, to: to, options: list, validFor: stale ? function () { return false; } : /^\w*$/ };
        }, function () { return null; });
      };
    }

    // the completion model's suggestion: only when asked (Ctrl+Space), dropped once the user typed on
    var suggested = 0;
    function suggestion(options) {
      return function (context) {
        if (!context.explicit || options.kind !== "code" || typeof options.suggest !== "function") return null;
        var mine = ++suggested, at = context.pos, pending = options.suggest(context.state.doc.toString(), at);
        if (!pending || typeof pending.then !== "function") return null;
        return pending.then(function (answer) {
          var now = context.view && context.view.state;
          if (mine !== suggested || context.aborted || !answer || !answer.text) return null;
          if (now && (now.doc !== context.state.doc || now.selection.main.head !== at)) return null;
          var lines = String(answer.text).split("\n"), first = lines[0].trim() || (lines[1] || "").trim();
          return { from: at, to: at, options: [{                  // nothing typed yet: never filtered away
            label: (first || "…").slice(0, 80) + (lines.length > 1 ? "  …" : ""), apply: String(answer.text),
            type: "model", section: MODEL, boost: -99, detail: t("not checked"),
            info: function () { return explained(answer); } }] };
        }, function () { return null; });
      };
    }
    function explained(answer) {             // beside the option: what it is, then the whole text
      var box = document.createElement("div"), say = document.createElement("p"), code = document.createElement("pre");
      box.className = "nb-suggest-info";
      say.textContent = t("Invented by the model from the code around the cursor: read it before you run it. It is not what the kernel holds.");
      code.textContent = String(answer.text);
      box.appendChild(say);
      box.appendChild(code);
      if (answer.model) { var by = document.createElement("small"); by.textContent = t("Model: {model}", { model: answer.model }); box.appendChild(by); }
      return box;
    }
    function optionClass(option) { return option.type === "model" ? "nb-opt-model" : option.type === "kernel" ? "nb-opt-kernel" : ""; }

    function extensions(options, text) {
      var code = options.kind === "code";
      return [
        CM.history(), CM.drawSelection(), CM.highlightActiveLine(), CM.highlightSelectionMatches(),
        CM.indentUnit.of("    "), CM.EditorState.tabSize.of(4),
        code ? [CM.indentOnInput(), CM.bracketMatching(), CM.closeBrackets()] : CM.EditorView.lineWrapping,
        CM.syntaxHighlighting(CM.classHighlighter),
        // before the completion's own keys (both "highest": the first listed wins): Esc closes a list on screen, else
        // leaves the cell, also while a completion is still being looked up
        CM.Prec.highest(CM.keymap.of([
          { key: "Escape", run: function (v) { if (CM.completionStatus(v.state) === "active" || !callbacks) return false; callbacks.leave(0); return true; } },
          { key: "Shift-Enter", run: function () { if (callbacks) callbacks.leave(1); return true; } },
          { key: "Mod-Enter", run: function () { if (callbacks) callbacks.leave(2); return true; } }
        ])),
        CM.autocompletion({ override: [completions(options), kernelCompletions(options), suggestion(options)], icons: false,
                            activateOnTyping: code, optionClass: optionClass }),
        CM.keymap.of([].concat(CM.closeBracketsKeymap, CM.searchKeymap, CM.historyKeymap, CM.defaultKeymap, [CM.indentWithTab])),
        CM.EditorView.editorAttributes.of({ class: "nb-editor nb-cm" }),
        CM.EditorView.contentAttributes.of({ "aria-label": options.label, spellcheck: code ? "false" : "true" }),
        CM.EditorView.updateListener.of(function (update) {
          if (update.docChanged && callbacks) callbacks.change(update.state.doc.toString());
        }),
        languageOf(options, text)
      ];
    }

    return {
      attach: function (where, text, options, given) {
        callbacks = given;
        var state = CM.EditorState.create({ doc: text, extensions: extensions(options, text),
                                            selection: { anchor: Math.min(options.at === undefined ? text.length : options.at, text.length) } });
        if (!view) view = new CM.EditorView({ state: state });
        else view.setState(state);
        where.appendChild(view.dom);
        attached = true;
        view.focus();
      },
      value: function () { return attached ? view.state.doc.toString() : ""; },
      cursor: function () { return attached ? view.state.selection.main.head : 0; },
      selection: function () {
        if (!attached) return "";
        var range = view.state.selection.main;
        return view.state.sliceDoc(range.from, range.to);
      },
      detach: function () {
        if (!attached) return "";
        var text = view.state.doc.toString();
        callbacks = null;
        attached = false;
        view.dom.remove();
        return text;
      }
    };
  }

  root.CodiCEBookEditor = { load: load, ready: ready, create: create };
})(window);
