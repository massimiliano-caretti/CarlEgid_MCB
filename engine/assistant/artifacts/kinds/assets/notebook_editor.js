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
// comment. Esc leaves the cell, Shift+Enter goes to the next one (running it, when the notebook runs), Ctrl+Enter
// runs it and stays, Tab indents.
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
          list.push({ label: label, type: type });
        }
        fixed.forEach(function (label) { add(label, "keyword"); });
        (typeof options.words === "function" ? options.words() : []).forEach(function (label) { add(label, "variable"); });
        if (!list.length) return null;                     // nothing to offer: Esc stays free to leave the cell
        return { from: word.from, options: list, validFor: /^[\w!]*$/ };
      };
    }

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
        CM.autocompletion({ override: [completions(options)], icons: false, activateOnTyping: code }),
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
