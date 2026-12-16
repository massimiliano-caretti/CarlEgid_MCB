// The notebook kind (CodiCEBook), the page: the cells drawn from the model (notebook_model.js) a few at a time, so
// the first screen paints at once on a long notebook; one cell selected, one cell edited by ONE editor moved from
// cell to cell (CodiCEBookEditor when the editor's bundle is there, a plain text box otherwise); cells added,
// removed, moved and switched between code and text; the keys of a notebook. Nothing runs from here: running a cell
// on this machine is notebook_kernel.js (the owner, on his click), through the hooks below. Saving, the draft,
// comments and the newer-version notice are in notebook_life.js.
//
//   window.CodiCEBook   {model, editable, cellOf(anchor), anchorOf(index), refresh(index), rebuild(), on(name, fn),
//                        emit(name, value), select(index), selected(), toast(text, action)}
//   hooks               decorate(section, index) on every cell drawn, headOf(index) -> {text, cls, after} the label
//                        over a cell's outputs (else "Stored [n]") and a node after them, runKey(index) a code cell
//                        left with Shift / Ctrl+Enter, complete(code, pos) the running kernel's completion (a promise,
//                        or null when none runs), suggest(index, code, pos) the completion MODEL's suggestion on
//                        Ctrl+Space (notebook_assist.js, a promise or null)
//   events              "changed" (a cell or the order changed), "built" (every cell drawn), "edit" / "leave",
//                        "more" (a cell's ⋯ button), "fold" ({index, which}: a hidden input / output's bar clicked)
//   several cells        Shift+J / K (or Shift+arrows) and Shift+click extend the selection from its anchor:
//                        range() -> [first, last]; D D deletes them all (Undo). Copy / paste / merge / split, line
//                        numbers, hiding a cell's code or output and the list of keys are notebook_cells.js.
(function (root) {
  "use strict";
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender;
  var payload = JSON.parse(document.getElementById("nb-data").textContent || "{}");
  var model = root.CodiCEBookModel.load(payload);
  var page = document.querySelector(".nb"), host = document.getElementById("nb-cells");
  var FIRST = 24, CHUNK = 40;
  var ICONS = {
    up: '<path d="m18 15-6-6-6 6"/>', down: '<path d="m6 9 6 6 6-6"/>',
    trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    comment: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z"/>',
    swap: '<path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/>',
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    more: '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>'
  };
  var listeners = {}, views = {}, selected = -1, anchor = -1, editing = -1, editor = null, pendingD = 0;
  var api = { model: model, editable: false };

  function on(name, fn) { (listeners[name] = listeners[name] || []).push(fn); }
  function emit(name, value) { (listeners[name] || []).forEach(function (fn) { try { fn(value); } catch (error) { /* a listener's error stays its own */ } }); }
  function icon(name) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = ICONS[name];
    return svg;
  }
  function button(cls, label, iconName, text) {
    var node = document.createElement("button");
    node.type = "button";
    node.className = cls;
    node.setAttribute("aria-label", label);
    node.title = label;
    if (iconName) node.appendChild(icon(iconName));
    if (text) node.appendChild(document.createTextNode(text));
    return node;
  }

  function anchorOf(index) { return model.id(index) || "cell-" + (index + 1); }
  function viewOf(index) { var cell = model.cells[index]; return cell ? views[cell.key] : null; }
  function indexOfView(node) {
    var section = node && node.closest ? node.closest(".nb-cell") : null;
    if (!section) return -1;
    for (var i = 0; i < model.cells.length; i++) if (model.cells[i].key === section.getAttribute("data-key")) return i;
    return -1;
  }

  // ----- drawing ----------------------------------------------------------------------------------------------
  function drawInput(section, index) {
    var input = section.querySelector(".nb-input"), kind = model.type(index), text = model.source(index);
    input.textContent = "";
    if (kind === "code") {
      var pre = R.el("pre", "nb-code");
      if (text && page.classList.contains("nb-lines")) {               // L: the line numbers, beside the code
        var count = text.split("\n").length, numbers = [];
        for (var n = 1; n <= count; n++) numbers.push(n);
        pre.appendChild(R.el("span", "nb-ln", numbers.join("\n"))).setAttribute("aria-hidden", "true");
      }
      pre.appendChild(text ? R.code(text, model.language) : R.el("span", "nb-empty", t("Write here")));
      input.appendChild(pre);
    } else if (kind === "markdown") {
      input.appendChild(text.trim() ? R.markdown(text, model.cell(index)) : R.el("p", "nb-empty", t("Write here")));
    } else input.appendChild(R.el("pre", "nb-raw", text));
  }

  function drawOutputs(section, index) {
    var box = section.querySelector(".nb-outputs"), data = model.cell(index);
    box.textContent = "";
    if (data.cell_type !== "code") return;
    var told = api.headOf ? api.headOf(index) : null;
    if (!(data.outputs || []).length && !told) return;
    var head = R.el("p", "nb-out-head" + (told && told.cls ? " " + told.cls : ""),
                    told ? told.text : typeof data.execution_count === "number" ? t("Stored output [{n}]", { n: data.execution_count }) : t("Stored output"));
    box.appendChild(head);
    box.appendChild(R.el("p", "nb-stale", t("The code changed after this output was stored")));
    R.outputs(data).forEach(function (node) { box.appendChild(node); });
    if (told && told.after) box.appendChild(told.after);
  }

  function tools(index) {
    var bar = R.el("div", "nb-tools");
    bar.setAttribute("role", "toolbar");
    bar.appendChild(button("nb-edit-only", t("Move up"), "up")).setAttribute("data-act", "up");
    bar.appendChild(button("nb-edit-only", t("Move down"), "down")).setAttribute("data-act", "down");
    bar.appendChild(button("nb-edit-only", t("Switch between code and text"), "swap")).setAttribute("data-act", "swap");
    var comment = bar.appendChild(button("nb-comment", t("Comment on this cell"), "comment"));
    comment.setAttribute("data-act", "comment");
    comment.hidden = true;
    bar.appendChild(button("nb-edit-only", t("Delete"), "trash")).setAttribute("data-act", "delete");
    bar.appendChild(button("nb-more", t("More actions"), "more")).setAttribute("data-act", "more");
    return bar;
  }

  function build(index) {
    var cell = model.cells[index], kind = model.type(index), data = model.cell(index);
    var section = R.el("section", "nb-cell");
    section.setAttribute("data-key", cell.key);
    section.setAttribute("data-kind", kind);
    section.setAttribute("data-cell", anchorOf(index));
    section.tabIndex = -1;
    var gutter = R.el("div", "nb-gutter", kind === "code" ? "[" + (typeof data.execution_count === "number" ? data.execution_count : " ") + "]" : "");
    gutter.setAttribute("aria-hidden", "true");
    var body = R.el("div", "nb-body"), shown = (data.metadata && data.metadata.jupyter) || {};
    section.classList.toggle("is-in-hidden", shown.source_hidden === true);
    section.classList.toggle("is-out-hidden", shown.outputs_hidden === true);
    body.appendChild(fold("in"));
    body.appendChild(R.el("div", "nb-input"));
    body.appendChild(fold("out"));
    body.appendChild(R.el("div", "nb-outputs"));
    body.appendChild(R.el("div", "nb-threads"));
    section.appendChild(gutter);
    section.appendChild(body);
    section.appendChild(tools(index));
    views[cell.key] = section;
    drawInput(section, index);
    drawOutputs(section, index);
    label(section, index);
    if (api.decorate) api.decorate(section, index);
    return section;
  }
  function fold(which) {                // the bar shown in place of a hidden input / output (O, Shift+O)
    var bar = R.el("button", "nb-fold nb-fold-" + which, which === "in" ? t("Code hidden: show it") : t("Output hidden: show it"));
    bar.type = "button";
    bar.setAttribute("data-fold", which);
    return bar;
  }
  function label(section, index) { section.setAttribute("aria-label", t("Cell {n}", { n: index + 1 })); }

  function gap(position) {
    var holder = R.el("div", "nb-gap");
    holder.setAttribute("data-at", String(position));
    holder.appendChild(button("", t("Add a code cell"), "plus", t("Code"))).setAttribute("data-add", "code");
    holder.appendChild(button("", t("Add a text cell"), "plus", t("Text"))).setAttribute("data-add", "markdown");
    return holder;
  }

  function rebuild() {
    var frag = document.createDocumentFragment();
    frag.appendChild(gap(0));
    for (var i = 0; i < model.cells.length; i++) {
      var section = views[model.cells[i].key] || build(i);
      section.setAttribute("data-cell", anchorOf(i));
      label(section, i);
      frag.appendChild(section);
      frag.appendChild(gap(i + 1));
    }
    host.textContent = "";
    host.appendChild(frag);
    host.classList.toggle("is-empty", !model.cells.length);
    if (selected >= model.cells.length) selected = model.cells.length - 1;
    mark();
  }

  function refresh(index) {
    var section = viewOf(index);
    if (!section) return;
    section.setAttribute("data-kind", model.type(index));
    if (editing !== index) drawInput(section, index);
    drawOutputs(section, index);
  }

  function firstDraw() {
    host.textContent = "";
    var count = model.cells.length, done = 0;
    host.appendChild(gap(0));
    function chunk(size) {
      var frag = document.createDocumentFragment();
      for (var end = Math.min(count, done + size); done < end; done++) { frag.appendChild(build(done)); frag.appendChild(gap(done + 1)); }
      host.appendChild(frag);
    }
    chunk(FIRST);
    if (root.performance && performance.mark) performance.mark("codicebook-first-cells");
    host.classList.toggle("is-empty", !count);
    (function next() {
      if (done >= count) {
        if (root.performance && performance.mark) performance.mark("codicebook-all-cells");
        setTimeout(function () { emit("built"); }, 0);            // after notebook_life.js has listened
        return;
      }
      setTimeout(function () { chunk(CHUNK); next(); }, 0);
    })();
  }

  // ----- selection ------------------------------------------------------------------------------------------
  function range() {
    if (selected < 0) return [-1, -1];
    var from = anchor < 0 || anchor >= model.cells.length ? selected : anchor;
    return [Math.min(from, selected), Math.max(from, selected)];
  }
  function mark() {
    var span = range();
    for (var i = 0; i < model.cells.length; i++) {
      var section = viewOf(i);
      if (!section) continue;
      section.classList.toggle("is-selected", i >= span[0] && i <= span[1]);
      section.classList.toggle("is-cursor", i === selected && span[0] !== span[1]);
      section.classList.toggle("is-editing", i === editing);
    }
  }
  function select(index, scroll, keep) {
    if (index < 0 || index >= model.cells.length) return;
    selected = index;
    if (!keep) anchor = index;
    mark();
    var section = viewOf(index);
    if (section && editing < 0) { section.focus({ preventScroll: true }); }
    if (section && scroll !== false) section.scrollIntoView({ block: "nearest", behavior: kit.reduced() ? "auto" : "smooth" });
  }

  // ----- the one editor ----------------------------------------------------------------------------------------
  function textEditor() {
    var box = null, area = null, callbacks = null;
    function grow() { area.style.height = "auto"; area.style.height = area.scrollHeight + 2 + "px"; }
    return {
      plain: true,
      attach: function (where, text, options, given) {
        callbacks = given;
        box = R.el("div", "nb-editor");
        area = document.createElement("textarea");
        area.spellcheck = options.kind === "markdown";
        area.value = text;
        area.setAttribute("aria-label", options.label);
        box.appendChild(area);
        where.appendChild(box);
        grow();
        area.addEventListener("input", function () { grow(); callbacks.change(area.value); });
        area.addEventListener("keydown", function (event) {
          if (event.key === "Tab" && !event.shiftKey) { event.preventDefault(); area.setRangeText("    ", area.selectionStart, area.selectionEnd, "end"); callbacks.change(area.value); }
          else if (event.key === "Escape") { event.preventDefault(); callbacks.leave(0); }
          else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); callbacks.leave(2); }
          else if (event.key === "Enter" && event.shiftKey) { event.preventDefault(); callbacks.leave(1); }
        });
        area.focus();
      },
      value: function () { return area ? area.value : ""; },
      cursor: function () { return area ? area.selectionStart : 0; },
      detach: function () { var value = area ? area.value : ""; if (box) box.remove(); box = area = null; return value; }
    };
  }
  function adapter() {
    var made = root.CodiCEBookEditor && root.CodiCEBookEditor.create ? root.CodiCEBookEditor.create() : null;
    return made || textEditor();
  }

  function edit(index, at) {
    if (!api.editable || index < 0 || index >= model.cells.length) return;
    if (editing === index) return;
    leave(0, true);
    editing = index;
    selected = index;
    var section = viewOf(index), input = section.querySelector(".nb-input");
    input.textContent = "";
    if (!editor || (editor.plain && root.CodiCEBookEditor && root.CodiCEBookEditor.ready())) editor = adapter();
    var kind = model.type(index);
    editor.attach(input, model.source(index), { kind: kind, language: kind === "code" ? model.language : "markdown",
                                                label: t("Cell {n}", { n: index + 1 }), at: at, words: words,
                                                complete: function (code, pos) { return api.complete ? api.complete(code, pos) : null; },
                                                suggest: function (code, pos) { return api.suggest ? api.suggest(index, code, pos) : null; } },
                  { change: function (text) { changed(index, text); }, leave: function (step) { leave(step); } });
    mark();
    emit("edit", index);
  }

  function leave(step, quiet) {
    if (editing < 0) return;
    var index = editing, text = editor.detach();
    editing = -1;
    changed(index, text);
    var section = viewOf(index);
    if (section) drawInput(section, index);
    mark();
    emit("leave", index);
    if (quiet) return;
    if (step > 0 && api.runKey && model.type(index) === "code") api.runKey(index);     // Shift / Ctrl+Enter: run it
    if (step === 1) {
      if (index + 1 >= model.cells.length) insert(model.cells.length, model.type(index) === "markdown" ? "markdown" : "code", true);
      else select(index + 1);
    } else select(index, false);
  }

  function changed(index, text) {
    if (!model.setSource(index, text)) return;
    var section = viewOf(index);
    if (section && model.type(index) === "code" && (model.cell(index).outputs || []).length) section.classList.add("is-stale");
    emit("changed", { index: index });
  }

  // the words already written in the notebook (the editor's first completion, before any kernel)
  function words() {
    var found = {};
    for (var i = 0; i < model.cells.length; i++) {
      if (model.type(i) !== "code") continue;
      var list = model.source(i).match(/[A-Za-z_][\w]{2,}/g) || [];
      for (var k = 0; k < list.length; k++) found[list[k]] = true;
    }
    return Object.keys(found);
  }

  // ----- changes of the order -------------------------------------------------------------------------------
  function insert(position, kind, andEdit) {
    if (!api.editable) return;
    leave(0, true);
    model.insert(position, kind, "");
    rebuild();
    select(position);
    emit("changed", { structure: true });
    if (andEdit) edit(position);
  }
  function remove(index) {
    if (!api.editable || index < 0) return;
    leave(0, true);
    var span = range(), first = span[0] <= index && index <= span[1] ? span[0] : index;
    var last = first === span[0] ? span[1] : index, gone = [];
    for (var i = last; i >= first; i--) { gone.unshift(model.remove(i)); delete views[gone[0].key]; }
    rebuild();
    select(Math.min(first, model.cells.length - 1), false);
    emit("changed", { structure: true });
    toast(gone.length > 1 ? t("{count} cells deleted", { count: gone.length }) : t("Cell deleted"), function () {
      gone.forEach(function (cell, k) { model.restore(first + k, cell); });
      rebuild();
      select(first);
      emit("changed", { structure: true });
    });
  }
  function move(index, by) {
    if (!api.editable) return;
    leave(0, true);
    if (!model.move(index, index + by)) return;
    rebuild();
    select(index + by);
    emit("changed", { structure: true });
  }
  function swap(index) {
    if (!api.editable) return;
    leave(0, true);
    if (!model.setType(index, model.type(index) === "code" ? "markdown" : "code")) return;
    var section = viewOf(index), fresh = build(index);
    section.replaceWith(fresh);
    mark();
    emit("changed", { index: index });
  }

  var toastNode = null, toastTimer = 0;
  function toast(text, action) {
    if (toastNode) toastNode.remove();
    clearTimeout(toastTimer);
    toastNode = R.el("div", "nb-toast");
    toastNode.setAttribute("role", "status");
    toastNode.appendChild(R.el("span", "", text));
    if (action) {
      var undo = R.el("button", "", t("Undo"));
      undo.type = "button";
      undo.addEventListener("click", function () { toastNode.remove(); toastNode = null; action(); });
      toastNode.appendChild(undo);
    }
    document.body.appendChild(toastNode);
    toastTimer = setTimeout(function () { if (toastNode) { toastNode.remove(); toastNode = null; } }, 6000);
  }

  // ----- pointer and keys -----------------------------------------------------------------------------------
  host.addEventListener("click", function (event) {
    var add = event.target.closest("[data-add]");
    if (add) { insert(+add.parentNode.getAttribute("data-at"), add.getAttribute("data-add"), true); return; }
    var act = event.target.closest("[data-act]");
    var index = indexOfView(event.target);
    if (index < 0) return;
    if (act) {
      var name = act.getAttribute("data-act");
      if (name === "up") move(index, -1); else if (name === "down") move(index, 1);
      else if (name === "swap") swap(index); else if (name === "delete") remove(index);
      else emit(name, index);
      return;
    }
    var folded = event.target.closest("[data-fold]");
    if (folded) { emit("fold", { index: index, which: folded.getAttribute("data-fold") }); return; }
    if (editing === index) return;
    if (event.shiftKey && selected >= 0 && editing < 0) { select(index, false, true); return; }   // Shift+click: a range
    if (event.target.closest(".nb-outputs, .nb-threads, a, button")) { select(index, false); return; }
    if (api.editable && model.type(index) === "code" && event.target.closest(".nb-input")) { edit(index); return; }
    select(index, false);
  });
  host.addEventListener("dblclick", function (event) {
    var index = indexOfView(event.target);
    if (index >= 0 && event.target.closest(".nb-input")) edit(index);
  });

  document.addEventListener("keydown", function (event) {
    if (editing >= 0 || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    var target = event.target;
    if (target && target.closest && target.closest("textarea, input, select, [contenteditable='true']")) return;
    var key = event.key, index = selected;
    if (key === "J" || key === "K" || (event.shiftKey && (key === "ArrowDown" || key === "ArrowUp"))) {
      event.preventDefault();                                             // the selection grows from its anchor
      select(key === "J" || key === "ArrowDown" ? Math.min(index + 1, model.cells.length - 1) : Math.max(index - 1, 0), true, true);
    }
    else if (key === "ArrowDown" || key === "j") { event.preventDefault(); select(Math.min(index + 1, model.cells.length - 1)); }
    else if (key === "ArrowUp" || key === "k") { event.preventDefault(); select(Math.max(index - 1, 0)); }
    else if (key === "Enter" && event.shiftKey) {
      event.preventDefault();
      if (api.runKey && index >= 0 && model.type(index) === "code") api.runKey(index);
      select(index + 1);
    }
    else if (key === "Enter" && index >= 0) { event.preventDefault(); edit(index); }
    else if (!api.editable) return;
    else if (key === "a") { event.preventDefault(); insert(Math.max(index, 0), "code", true); }
    else if (key === "b") { event.preventDefault(); insert(index + 1, "code", true); }
    else if (key === "m" && index >= 0 && model.type(index) === "code") swap(index);
    else if (key === "y" && index >= 0 && model.type(index) === "markdown") swap(index);
    else if (key === "d" && index >= 0) {
      if (Date.now() - pendingD < 600) { pendingD = 0; remove(index); } else pendingD = Date.now();
    }
  });

  api.cellOf = function (anchor) {
    for (var i = 0; i < model.cells.length; i++) if (anchorOf(i) === anchor) return viewOf(i);
    return null;
  };
  api.anchorOf = anchorOf;
  api.indexOf = indexOfView;
  api.refresh = refresh;
  api.rebuild = rebuild;
  api.on = on;
  api.emit = emit;
  api.select = select;
  api.selected = function () { return selected; };
  api.range = range;
  api.cursor = function () { return editing >= 0 && editor && editor.cursor ? editor.cursor() : -1; };
  api.forget = function (cell) { delete views[cell.key]; };
  api.toast = toast;
  api.edit = edit;
  api.leave = function () { leave(0, true); };
  api.editing = function () { return editing; };
  api.selectedText = function () { return editing >= 0 && editor && editor.selection ? editor.selection() : ""; };
  api.setEditable = function (value) {
    api.editable = !!value;
    page.classList.toggle("is-readonly", !value);
    if (!value) leave(0, true);
    else if (root.CodiCEBookEditor) root.CodiCEBookEditor.load();     // the editor's bundle, only for who edits
  };
  root.CodiCEBook = api;
  page.classList.add("is-readonly");
  firstDraw();
})(window);
