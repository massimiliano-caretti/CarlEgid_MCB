// The spreadsheet kind, the editor: selection (mouse, keyboard, shift), editing in the cell or the formula bar,
// copy / cut / paste of ranges as TSV, undo / redo, autofill by the fill handle, sheet tabs, the sum / average /
// count of the selection, "Ask CarlEgid" over a range, Save (Ctrl+S) as a new version; a click (or a drag) on the
// grid while a formula is written puts the cell's reference (the range) in it. The toolbar's other actions,
// the panels, the filter and the charts are parts (sheet_actions.js, sheet_panels.js, sheet_filter.js,
// sheet_chart.js) that register on CarlEgidSheetParts and get this editor's context (ctx below).
// An edit of cells recomputes only the formulas that read them (formula_graph.js) and redraws only the cells in
// sight; its undo step keeps those cells only (a whole-book snapshot only for rows / columns / sheets).
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, Fmt = root.CarlEgidSheetFormat, Office = root.CarlEgidOffice, t = Office.t;
  var MAX_UNDO = 100, MAX_ASK = 5000;
  var island = document.getElementById("carlegid-source");
  var data = JSON.parse((island && island.textContent) || "{}");
  if (!Array.isArray(data.sheets) || !data.sheets.length) data.sheets = [{ name: "Sheet1", cells: {} }];
  var active = Math.min(data.active || 0, data.sheets.length - 1);
  var book = new F.Workbook(data).recalc();
  var sel = { r1: 0, c1: 0, r2: 0, c2: 0 };
  var editing = null, undo = [], redo = [], clip = null, compiled = null, draftRule = null;
  var $ = function (q) { return document.querySelector(q); };
  var wrap = $(".grid-wrap"), nameBox = $(".name-box"), input = $(".formula-input"), stats = $(".sel-stats");
  var tabs = $(".sheet-tabs"), editor = document.createElement("textarea"), asker = Office.asker(), status = $(".office-status");
  editor.className = "cell-editor";
  editor.hidden = true;
  editor.setAttribute("aria-label", t("Cell"));
  editor.spellcheck = false;

  function sheet() { return data.sheets[active]; }
  var ctx = {
    t: t, wrap: wrap, actions: {}, hooks: { validate: [], refresh: [], draw: [], key: [], pointer: [] },
    data: function () { return data; }, sheet: sheet, active: function () { return active; }, book: function () { return book; },
    range: range, label: label, select: select, change: change, forRange: forRange, refresh: refresh, commit: commit,
    selection: function () { return sel; },
    say: function (text) { if (status) status.textContent = text; }, filtered: {}
  };
  var view = ctx.view = new root.CarlEgidSheetView(wrap, {
    sheet: sheet, book: function () { return book; }, index: function () { return active; },
    selection: function () { return sel; }, filtered: function () { return ctx.filtered; },
    rules: function () { return compiled || (compiled = Fmt.rules(sheet(), book, active, draftRule)); },
    checkbox: function (r, c) { return ctx.checkbox ? ctx.checkbox(r, c) : false; },
    onResize: function (col, width) { change(function () { (sheet().colWidths = sheet().colWidths || {})[F.colName(col)] = width; }, { props: true }); }
  });
  view.canvas.appendChild(editor);
  var control = Office.editor({
    files: function () { return { "sheet.json": serialize() }; }, label: t("Edited in the spreadsheet"),
    status: status, dot: $(".office-dot")
  });

  // ----- state -------------------------------------------------------------------------------------------------
  function serialize() {
    data.active = active;
    data.sheets.forEach(function (s, index) {
      Object.keys(s.cells).forEach(function (name) {
        var cell = s.cells[name];
        if (!cell.f) return;
        var p = F.parseCell(name), v = book.cellValue(index, p.row, p.col), sp = book.spills[F.Workbook.key(index, p.row, p.col)];
        if (v === null || F.isErr(v)) delete cell.v; else cell.v = v;
        delete cell.sp; delete cell.sa;
        if (sp && (sp.r2 > sp.r1 || sp.c2 > sp.c1) && (sp.r2 - sp.r1 + 1) * (sp.c2 - sp.c1 + 1) <= 10000) {
          cell.sp = [sp.r2 - sp.r1 + 1, sp.c2 - sp.c1 + 1];
          cell.sa = [];
          for (var r = sp.r1; r <= sp.r2; r++) {
            var line = [];
            for (var c = sp.c1; c <= sp.c2; c++) { var x = book.cellValue(index, r, c); line.push(x === null || F.isErr(x) ? null : x); }
            cell.sa.push(line);
          }
        }
      });
    });
    return JSON.stringify(data);
  }
  function copy(v) { return v === undefined ? undefined : JSON.parse(JSON.stringify(v)); }
  function sheetProps(s) { var out = {}; Object.keys(s).forEach(function (k) { if (k !== "cells") out[k] = copy(s[k]); }); return out; }
  // a change: `mutate` edits data; opts.cells (names on the active sheet) or opts.props (the sheet's parts, not its
  // cells) keep the undo step small and the recalculation incremental; nothing named = the whole book
  function change(mutate, opts) {
    opts = opts || {};
    var step;
    if (opts.cells) {
      step = { sheet: active, cells: {} };
      opts.cells.forEach(function (n) { step.cells[n] = copy(sheet().cells[n]); });
      if (opts.props) step.props = sheetProps(sheet());
    } else if (opts.props) step = { sheet: active, props: sheetProps(sheet()) };
    else step = { book: JSON.stringify(data), active: active };
    undo.push(step);
    if (undo.length > MAX_UNDO) undo.shift();
    redo = [];
    mutate();
    after(step, opts.keepView !== false && !!opts.cells && !opts.props);
  }
  function after(step, cellsOnly) {
    compiled = null;
    if (step.book) { book.load(data); book.recalc(); }
    else if (step.cells) {
      var touched = Object.keys(step.cells).map(function (n) { var p = F.parseCell(n); return { row: p.row, col: p.col }; });
      book.update(step.sheet, touched);
    }
    ctx.hooks.draw.forEach(function (fn) { fn(); });
    control.changed();
    if (cellsOnly && !wraps(step)) view.drawRows(); else view.draw();
    refresh();
  }
  function wraps(step) {
    return Object.keys(step.cells).some(function (n) { var c = sheet().cells[n], b = step.cells[n]; return (c && c.wrap) || (b && b.wrap); });
  }
  function restore(from, to) {
    if (!from.length) return;
    var step = from.pop(), back;
    if (step.book) {
      back = { book: JSON.stringify(data), active: active };
      data = JSON.parse(step.book);
      active = Math.min(step.active, data.sheets.length - 1);
    } else {
      var s = data.sheets[step.sheet];
      if (!s) return;
      active = step.sheet;
      back = { sheet: step.sheet };
      if (step.cells) {
        back.cells = {};
        Object.keys(step.cells).forEach(function (n) {
          back.cells[n] = copy(s.cells[n]);
          if (step.cells[n] === undefined) delete s.cells[n]; else s.cells[n] = step.cells[n];
        });
      }
      if (step.props) {
        back.props = sheetProps(s);
        Object.keys(s).forEach(function (k) { if (k !== "cells") delete s[k]; });
        Object.keys(step.props).forEach(function (k) { s[k] = step.props[k]; });
      }
    }
    to.push(back);
    after(step, false);
    drawTabs();
  }
  function range() {
    return { r1: Math.min(sel.r1, sel.r2), r2: Math.max(sel.r1, sel.r2), c1: Math.min(sel.c1, sel.c2), c2: Math.max(sel.c1, sel.c2) };
  }
  function label(r) {
    var a = F.cellName(r.r1, r.c1), b = F.cellName(r.r2, r.c2);
    return a === b ? a : a + ":" + b;
  }
  function forRange(fn, limit) {
    var r = range(), last = Math.min(r.r2, view.dims.rows - 1, r.r1 + (limit || 100000));
    for (var row = r.r1; row <= last; row++) for (var col = r.c1; col <= r.c2; col++) fn(row, col, F.cellName(row, col));
  }
  function names() { var out = []; forRange(function (row, col, n) { out.push(n); }); return out; }
  ctx.names = names;
  // a conditional format being written (sheet_cf.js): {index, rule} drawn on the sheet, not kept; null: none
  ctx.previewRule = function (draft) {
    if (!draft && !draftRule) return;
    draftRule = draft;
    compiled = null;
    view.drawRows();
  };

  // ----- what is shown -----------------------------------------------------------------------------------------
  function refresh() {
    var r = range(), name = F.cellName(sel.r1, sel.c1), cell = sheet().cells[name];
    nameBox.value = label(r);
    if (!editing) input.value = cell ? (cell.f || (cell.v === undefined ? "" : rawText(cell))) : "";
    var sum = 0, count = 0, filled = 0;
    if ((r.r2 - r.r1 + 1) * (r.c2 - r.c1 + 1) <= 100000) {
      forRange(function (row, col) {
        var v = book.cellValue(active, row, col);
        if (v !== null && v !== "") filled++;
        if (typeof v === "number") { sum += v; count++; }
      });
    }
    stats.textContent = filled > 1 && count ? t("Sum {sum} · Average {average} · Count {count}",
      { sum: F.formatGeneral(sum), average: F.formatGeneral(+(sum / count).toPrecision(10)), count: filled }) : "";
    $('[data-act="undo"]').disabled = !undo.length;
    $('[data-act="redo"]').disabled = !redo.length;
    ctx.hooks.refresh.forEach(function (fn) { fn(cell || {}); });
    view.mark();
  }
  function rawText(cell) {
    if ((cell.fmt === "date" || cell.fmt === "time" || cell.fmt === "datetime") && typeof cell.v === "number") return Fmt.display(cell.v, cell);
    if (cell.fmt === "percent" && typeof cell.v === "number") return F.formatGeneral(+(cell.v * 100).toPrecision(12)) + "%";
    return typeof cell.v === "boolean" ? (cell.v ? "TRUE" : "FALSE") : String(cell.v);
  }
  ctx.rawText = rawText;
  function drawTabs() {
    tabs.textContent = "";
    data.sheets.forEach(function (s, index) {
      var tab = document.createElement("button");
      tab.type = "button";
      tab.className = "sheet-tab" + (index === active ? " on" : "");
      tab.textContent = s.name;
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", index === active ? "true" : "false");
      tab.addEventListener("click", function () { goSheet(index); });
      tab.addEventListener("dblclick", function () { renameSheet(index); });
      tabs.appendChild(tab);
    });
  }
  function goSheet(index) { if (active !== index) { commit(); draftRule = null; active = index; sel = { r1: 0, c1: 0, r2: 0, c2: 0 }; drawAll(); } }
  ctx.goSheet = goSheet;
  function drawAll() { compiled = null; ctx.hooks.draw.forEach(function (fn) { fn(); }); drawTabs(); view.draw(); refresh(); }
  ctx.drawAll = drawAll;
  function select(r1, c1, r2, c2, reveal) {
    sel = { r1: r1, c1: c1, r2: r2 === undefined ? r1 : r2, c2: c2 === undefined ? c1 : c2 };
    if (reveal !== false) view.reveal(sel.r2, sel.c2);
    asker.hide();
    refresh();
  }

  // ----- editing -----------------------------------------------------------------------------------------------
  function startEdit(text, fromBar) {
    var name = F.cellName(sel.r1, sel.c1), cell = sheet().cells[name];
    editing = { row: sel.r1, col: sel.c1 };
    pointing = null;
    var value = text !== undefined ? text : cell ? (cell.f || (cell.v === undefined ? "" : rawText(cell))) : "";
    input.value = value;
    if (fromBar) return;
    var box = view.rect(sel.r1, sel.c1, sel.r1, sel.c1);
    editor.style.cssText = "left:" + box.left + "px;top:" + box.top + "px;min-width:" + box.width + "px;height:" + box.height + "px";
    editor.hidden = false;
    editor.value = value;
    editor.focus();
    editor.setSelectionRange(value.length, value.length);
  }
  function commit() {
    if (!editing) return;
    var at = editing, text = editor.hidden ? input.value : editor.value;
    editing = null;
    editor.hidden = true;
    var name = F.cellName(at.row, at.col), before = sheet().cells[name];
    var current = before ? (before.f || (before.v === undefined ? "" : rawText(before))) : "";
    if (text === current) { refresh(); return; }
    var made = Ops.parseInput(text, before);
    for (var i = 0; i < ctx.hooks.validate.length; i++) {
      var problem = ctx.hooks.validate[i](at.row, at.col, made);
      if (problem) { ctx.say(problem); refresh(); return; }
    }
    change(function () { if (made) sheet().cells[name] = made; else delete sheet().cells[name]; }, { cells: [name] });
  }
  ctx.setCell = function (row, col, made) {
    var name = F.cellName(row, col);
    change(function () { if (made) sheet().cells[name] = made; else delete sheet().cells[name]; }, { cells: [name] });
  };
  function cancel() { editing = null; editor.hidden = true; refresh(); wrap.focus(); }
  function move(dr, dc, extend) {
    var rows = view.dims.rows, cols = view.dims.cols;
    if (extend) { select(sel.r1, sel.c1, clamp(sel.r2 + dr, rows), clamp(sel.c2 + dc, cols)); return; }
    var r = sel.r1, c = sel.c1, m = view.merges[r + ":" + c];
    if (m) { if (dr > 0) r = m.r2; if (dc > 0) c = m.c2; }
    r = clamp(r + dr, rows); c = clamp(c + dc, cols);
    while (dr && r > 0 && r < rows - 1 && view.rowHeight(r) === 0) r += dr;
    while (dc && c > 0 && c < cols - 1 && view.width(c) === 0) c += dc;
    var cover = view.covered[r + ":" + c];
    if (cover) { r = cover.r1; c = cover.c1; }
    select(r, c);
  }
  function clamp(v, n) { return Math.max(0, Math.min(n - 1, v)); }

  editor.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.altKey) { event.preventDefault(); commit(); move(event.shiftKey ? -1 : 1, 0); wrap.focus(); }
    else if (event.key === "Enter" && event.altKey) { event.preventDefault(); editor.setRangeText("\n", editor.selectionStart, editor.selectionEnd, "end"); }
    else if (event.key === "Tab") { event.preventDefault(); commit(); move(0, event.shiftKey ? -1 : 1); wrap.focus(); }
    else if (event.key === "Escape") { event.preventDefault(); cancel(); }
    event.stopPropagation();
  });
  editor.addEventListener("input", function () { pointing = null; input.value = editor.value; });

  // ----- pointing at cells while a formula is written (as in Google Sheets and Excel): after "=", an operator, "(",
  // "," or ";" a click puts the cell's reference in the formula and a drag its range; a second click replaces it
  var pointing = null;                                // {start, end, row, col}: the reference the last click put in
  function canPoint() {
    if (!editing || editor.hidden || editor.value.charAt(0) !== "=" || editor.selectionStart !== editor.selectionEnd) return false;
    var at = editor.selectionStart;
    return (pointing && pointing.end === at) || /[=+\-*\/^(,;:&<>]\s*$/.test(editor.value.slice(0, at));
  }
  function point(row, col, toRow, toCol) {
    var a = F.cellName(Math.min(row, toRow), Math.min(col, toCol)), b = F.cellName(Math.max(row, toRow), Math.max(col, toCol));
    var ref = a === b ? a : a + ":" + b, at = editor.selectionStart, start = pointing && pointing.end === at ? pointing.start : at;
    editor.setRangeText(ref, start, at, "end");
    pointing = { start: start, end: start + ref.length, row: row, col: col, dragging: Boolean(pointing && pointing.dragging) };
    input.value = editor.value;
  }
  input.addEventListener("focus", function () { if (!editing) startEdit(undefined, true); });
  input.addEventListener("input", function () { if (!editor.hidden) editor.value = input.value; });
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter") { event.preventDefault(); commit(); move(1, 0); wrap.focus(); }
    else if (event.key === "Escape") { event.preventDefault(); cancel(); }
  });
  input.addEventListener("blur", function () { if (editing && editor.hidden) commit(); });
  nameBox.addEventListener("keydown", function (event) {
    if (event.key !== "Enter") return;
    event.preventDefault();
    var parts = nameBox.value.trim().toUpperCase().split(":"), a = F.parseCell(parts[0]), b = parts[1] ? F.parseCell(parts[1]) : a;
    if (a && b) { select(a.row, a.col, b.row, b.col); wrap.focus(); }
  });

  // ----- keyboard on the grid ----------------------------------------------------------------------------------
  wrap.addEventListener("keydown", function (event) {
    if (editing || event.target !== wrap) return;
    var ctrl = event.ctrlKey || event.metaKey, key = event.key;
    for (var i = 0; i < ctx.hooks.key.length; i++) if (ctx.hooks.key[i](event)) { event.preventDefault(); return; }
    var moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (moves[key]) { event.preventDefault(); move(moves[key][0], moves[key][1], event.shiftKey); return; }
    if (key === "Enter") { event.preventDefault(); if (event.shiftKey) move(-1, 0); else startEdit(); return; }
    if (key === "Tab") { event.preventDefault(); move(0, event.shiftKey ? -1 : 1); return; }
    if (key === "F2") { event.preventDefault(); startEdit(); return; }
    if (key === "PageDown" || key === "PageUp") {
      event.preventDefault();
      move((key === "PageDown" ? 1 : -1) * Math.max(1, Math.floor(wrap.clientHeight / root.CarlEgidSheetView.ROW_H) - 2), 0, event.shiftKey);
      return;
    }
    if (key === "Home") { event.preventDefault(); select(ctrl ? 0 : sel.r1, 0); return; }
    if (key === "Delete" || key === "Backspace") { event.preventDefault(); clearRange(); return; }
    if (ctrl && (key === "z" || key === "Z") && !event.shiftKey) { event.preventDefault(); restore(undo, redo); return; }
    if (ctrl && (key === "y" || key === "Y" || ((key === "z" || key === "Z") && event.shiftKey))) { event.preventDefault(); restore(redo, undo); return; }
    var shortcut = ctrl && { b: "bold", i: "italic", u: "underline", f: "find", h: "find" }[key.toLowerCase()];
    if (shortcut && ctx.actions[shortcut]) { event.preventDefault(); ctx.actions[shortcut](); return; }
    if (ctrl && (key === "a" || key === "A")) { event.preventDefault(); select(0, 0, view.dims.rows - 1, view.dims.cols - 1, false); return; }
    if (!ctrl && !event.altKey && key.length === 1) { event.preventDefault(); startEdit(key); }
  });
  ctx.clearRange = clearRange;
  function clearRange() {
    var list = names();
    change(function () {
      list.forEach(function (name) {
        var c = sheet().cells[name];
        if (!c) return;
        delete c.v; delete c.f; delete c.sp; delete c.sa;
        if (!Object.keys(c).length) delete sheet().cells[name];
      });
    }, { cells: list.length <= 20000 ? list : undefined });
  }

  // ----- clipboard ---------------------------------------------------------------------------------------------
  function copyText() {
    var r = range(), rows = [], cells = [];
    for (var row = r.r1; row <= Math.min(r.r2, r.r1 + 20000); row++) {
      var line = [], raw = [];
      for (var col = r.c1; col <= r.c2; col++) {
        var cell = sheet().cells[F.cellName(row, col)], v = book.cellValue(active, row, col);
        line.push(Ops.display(v, cell || {}));
        raw.push(cell ? copy(cell) : null);
      }
      rows.push(line);
      cells.push(raw);
    }
    clip = { text: Ops.toTsv(rows), cells: cells, row: r.r1, col: r.c1 };
    return clip.text;
  }
  ctx.copyText = copyText;
  document.addEventListener("copy", function (event) {
    if (editing || document.activeElement !== wrap) return;
    event.preventDefault();
    event.clipboardData.setData("text/plain", copyText());
  });
  document.addEventListener("cut", function (event) {
    if (editing || document.activeElement !== wrap) return;
    event.preventDefault();
    event.clipboardData.setData("text/plain", copyText());
    clearRange();
  });
  document.addEventListener("paste", function (event) {
    if (editing || document.activeElement !== wrap) return;
    event.preventDefault();
    paste(event.clipboardData.getData("text/plain"));
  });
  // TSV text pasted at the selection (the cells themselves, formulas moved, when it is what this sheet copied)
  ctx.paste = paste;
  ctx.copied = function () { return clip ? clip.text : null; };
  function paste(text) {
    var mine = clip && clip.text === text;
    var rows = mine ? clip.cells : Ops.fromTsv(text), top = sel.r1, left = sel.c1, touched = [];
    rows.forEach(function (line, dr) { line.forEach(function (v, dc) { touched.push(F.cellName(top + dr, left + dc)); }); });
    change(function () {
      rows.forEach(function (line, dr) {
        line.forEach(function (value, dc) {
          var name = F.cellName(top + dr, left + dc);
          var made = mine ? (value ? Ops.copyCell(value, top - clip.row, left - clip.col) : null) : Ops.parseInput(value, sheet().cells[name]);
          if (made) sheet().cells[name] = made; else delete sheet().cells[name];
        });
      });
    }, { cells: touched.length <= 20000 ? touched : undefined, keepView: false });
    select(top, left, top + rows.length - 1, left + Math.max.apply(null, rows.map(function (l) { return l.length; })) - 1);
  }

  // ----- mouse -------------------------------------------------------------------------------------------------
  var dragging = false, filling = null;
  wrap.addEventListener("pointerdown", function (event) {
    if (event.target === editor) return;
    for (var i = 0; i < ctx.hooks.pointer.length; i++) if (ctx.hooks.pointer[i](event)) return;
    var grip = event.target.closest("[data-grip]");
    if (grip) { event.preventDefault(); view.startResize(+grip.getAttribute("data-grip"), event.clientX); return; }
    if (event.target === view.handle) { event.preventDefault(); filling = range(); return; }
    var unhide = event.target.closest("[data-unhide-row],[data-unhide-col]");
    if (unhide && ctx.actions.unhideAt) { event.preventDefault(); ctx.actions.unhideAt(unhide); return; }
    var at = view.cellAt(event.clientX, event.clientY);
    if (!at.rowHead && !at.colHead && canPoint()) {
      event.preventDefault();
      point(at.row, at.col, at.row, at.col);
      pointing.dragging = true;
      editor.focus();
      return;
    }
    if (editing) commit();
    if (at.colHead && at.rowHead) { select(0, 0, view.dims.rows - 1, view.dims.cols - 1, false); wrap.focus(); return; }
    if (at.colHead) { select(0, event.shiftKey ? sel.c1 : at.col, view.dims.rows - 1, at.col, false); wrap.focus(); return; }
    if (at.rowHead) { select(event.shiftKey ? sel.r1 : at.row, 0, at.row, view.dims.cols - 1, false); wrap.focus(); return; }
    if (event.shiftKey) select(sel.r1, sel.c1, at.row, at.col, false); else select(at.row, at.col, at.row, at.col, false);
    dragging = true;
    wrap.focus();
  });
  document.addEventListener("pointermove", function (event) {
    if (pointing && pointing.dragging) {
      var to = view.cellAt(event.clientX, event.clientY);
      if (!to.rowHead && !to.colHead) point(pointing.row, pointing.col, to.row, to.col);
      return;
    }
    if (!dragging && !filling) return;
    var at = view.cellAt(event.clientX, event.clientY);
    if (filling) { view.showFill(filling.r1, filling.c1, Math.max(at.row, filling.r2), filling.c2); return; }
    if (at.row !== sel.r2 || at.col !== sel.c2) select(sel.r1, sel.c1, at.row, at.col, false);
  });
  document.addEventListener("pointerup", function (event) {
    if (pointing && pointing.dragging) { pointing.dragging = false; return; }
    if (filling) {
      var source = filling, to = view.cellAt(event.clientX, event.clientY).row, list = [];
      filling = null;
      view.showFill(null);
      if (to > source.r2) {
        for (var r = source.r2 + 1; r <= to; r++) for (var c = source.c1; c <= source.c2; c++) list.push(F.cellName(r, c));
        change(function () { Ops.autofill(sheet(), source.r1, source.c1, source.r2, source.c2, to); }, { cells: list, keepView: false });
        select(source.r1, source.c1, to, source.c2, false);
      }
      return;
    }
    if (!dragging) return;
    dragging = false;
    offerSelection();
  });
  wrap.addEventListener("dblclick", function (event) {
    if (event.target.closest(".c") || event.target.closest(".ly")) { var at = view.cellAt(event.clientX, event.clientY); if (!at.rowHead && !at.colHead) startEdit(); }
  });

  function offerSelection() {
    var r = range(), count = (r.r2 - r.r1 + 1) * (r.c2 - r.c1 + 1);
    if (count < 2 || count > MAX_ASK) { asker.hide(); return; }
    var where = sheet().name + "!" + label(r), text = where + "\n" + copyText();
    var box = view.rect(r.r1, r.c1, r.r2, r.c2), bounds = wrap.getBoundingClientRect();
    var left = bounds.left + box.left - wrap.scrollLeft, top = bounds.top + box.top - wrap.scrollTop;
    asker.show(text.slice(0, Office.MAX_SELECTION), { left: left, top: top, bottom: top + Math.min(box.height, wrap.clientHeight) },
               { selector: where });
  }

  // ----- toolbar and sheets ------------------------------------------------------------------------------------
  ctx.actions.save = function () { commit(); control.save(); };
  ctx.actions.undo = function () { restore(undo, redo); };
  ctx.actions.redo = function () { restore(redo, undo); };
  ctx.actions["sheet-add"] = function () {
    var taken = data.sheets.map(function (s) { return s.name.toLowerCase(); }), n = data.sheets.length + 1, base = t("Sheet");
    while (taken.indexOf((base + n).toLowerCase()) >= 0) n++;
    change(function () { data.sheets.push({ name: base + n, cells: {} }); active = data.sheets.length - 1; });
    drawTabs();
  };
  ctx.actions["sheet-delete"] = function () {
    if (data.sheets.length < 2) return;
    change(function () { data.sheets.splice(active, 1); active = Math.max(0, active - 1); });
    drawTabs();
  };
  function renameSheet(index) {
    var tab = tabs.children[index], field = document.createElement("input");
    field.className = "sheet-rename";
    field.value = data.sheets[index].name;
    field.maxLength = 31;
    tab.replaceWith(field);
    field.focus();
    field.select();
    function done(keep) {
      var name = field.value.replace(/[\\/?*[\]:]/g, "").trim();
      var clash = data.sheets.some(function (s, i) { return i !== index && s.name.toLowerCase() === name.toLowerCase(); });
      if (keep && name && !clash && name !== data.sheets[index].name) change(function () { data.sheets[index].name = name; });
      drawTabs();
    }
    field.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { event.preventDefault(); done(true); }
      if (event.key === "Escape") { event.preventDefault(); done(false); }
      event.stopPropagation();
    });
    field.addEventListener("blur", function () { done(true); });
  }

  (root.CarlEgidSheetParts || []).forEach(function (part) { part(ctx); });
  document.querySelectorAll("[data-act]").forEach(function (control_) {
    var name = control_.getAttribute("data-act");
    if (control_.tagName === "SELECT" || control_.type === "color") return;
    control_.addEventListener("mousedown", function (event) { event.preventDefault(); });
    control_.addEventListener("click", function () {
      if (ctx.actions[name]) ctx.actions[name](control_);
      // back to the grid, unless the action opened a panel or a menu that took the focus (keyboard users stay in it)
      var now = document.activeElement;
      if (name !== "save" && !(now && now.closest && now.closest(".sh-panel, .sh-pop, .sh-more"))) wrap.focus();
    });
  });

  drawAll();
  // A frame cannot take the focus before the person has touched it (Chrome refuses and logs a policy violation, as
  // in every miniature of the artifacts page): the grid takes it on load only when the page may have it.
  var activation = navigator.userActivation;
  if (root === root.top || !activation || activation.hasBeenActive) wrap.focus({ preventScroll: true });
  root.CarlEgidSheet = ctx;
})(window);
