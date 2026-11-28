// The spreadsheet kind, the toolbar's formatting and structure actions (a part of sheet.js, see CarlEgidSheetParts):
// bold / italic / underline, alignment, wrap, text and fill colour, borders, number formats and decimals, merge,
// clear formatting, insert / delete rows and columns, hide / show them, sort, freeze the first row or up to the
// selection; and the toolbar's pressed states (green when on).
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, Fmt = root.CarlEgidSheetFormat;
  var STYLE_KEYS = ["b", "i", "u", "align", "wrap", "c", "bg", "bd", "fmt", "dec"];
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var $ = function (q) { return document.querySelector(q); }, A = ctx.actions;
    function cellAt(name) { var s = ctx.sheet(); return s.cells[name] || (s.cells[name] = {}); }
    function tidy(name) { var s = ctx.sheet(), c = s.cells[name]; if (c && !Object.keys(c).length) delete s.cells[name]; }
    // set (or with value undefined remove) a style key over the selection
    function style(key, value, toggle) {
      var list = ctx.names(), first = ctx.sheet().cells[list[0]] || {};
      if (toggle) value = first[key] === value ? undefined : value;
      ctx.change(function () {
        list.forEach(function (n) { var c = cellAt(n); if (value === undefined || value === false) delete c[key]; else c[key] = value; tidy(n); });
      }, { cells: list.length <= 50000 ? list : undefined });
    }
    A.bold = function () { style("b", true, true); };
    A.italic = function () { style("i", true, true); };
    A.underline = function () { style("u", true, true); };
    A.wrap = function () { style("wrap", true, true); };
    ["left", "center", "right"].forEach(function (a) { A["align-" + a] = function () { style("align", a, true); }; });
    function decimals(step) {
      var list = ctx.names();
      ctx.change(function () {
        list.forEach(function (n) {
          var c = ctx.sheet().cells[n];
          if (!c) return;
          var d = typeof c.dec === "number" ? c.dec : (c.fmt === "percent" ? 0 : 2);
          c.dec = Math.max(0, Math.min(10, d + step));
          if (!c.fmt) c.fmt = "number";
        });
      }, { cells: list });
    }
    A["dec-more"] = function () { decimals(1); };
    A["dec-less"] = function () { decimals(-1); };
    A["clear-format"] = function () {
      var list = ctx.names();
      ctx.change(function () {
        list.forEach(function (n) { var c = ctx.sheet().cells[n]; if (!c) return; STYLE_KEYS.forEach(function (k) { delete c[k]; }); tidy(n); });
      }, { cells: list });
    };
    $('[data-act="fmt"]').addEventListener("change", function (event) {
      var fmt = event.target.value;
      style("fmt", fmt === "general" ? undefined : fmt);
      ctx.wrap.focus();
    });
    $('[data-act="borders"]').addEventListener("change", function (event) {
      var how = event.target.value, r = ctx.range(), list = ctx.names();
      event.target.value = "";
      if (!how) return;
      ctx.change(function () {
        ctx.forRange(function (row, col, n) {
          var sides = "";
          if (how === "outline") sides = (row === r.r1 ? "t" : "") + (col === r.c2 ? "r" : "") + (row === r.r2 ? "b" : "") + (col === r.c1 ? "l" : "");
          else if (how === "bottom") sides = row === r.r2 ? "b" : "";
          var c = cellAt(n);
          if (how === "none") delete c.bd;
          else if (how === "all") c.bd = "trbl";
          else if (sides) c.bd = mergeSides(c.bd, sides);
          tidy(n);
        });
      }, { cells: list });
      ctx.wrap.focus();
    });
    function mergeSides(old, add) { return "trbl".split("").filter(function (s) { return (old || "").indexOf(s) >= 0 || add.indexOf(s) >= 0; }).join(""); }
    ["color", "fill"].forEach(function (kind) {
      var picker = $('[data-act="' + kind + '"]');
      picker.addEventListener("input", function () { style(kind === "color" ? "c" : "bg", picker.value); });
    });
    A["fill-none"] = function () { style("bg", undefined); };

    // ----- merging -------------------------------------------------------------------------------------------
    A.merge = function () {
      var r = ctx.range(), s = ctx.sheet(), merges = s.merges || [];
      var hit = merges.filter(function (m) { var b = Fmt.box(m); return b && !(b.r2 < r.r1 || b.r1 > r.r2 || b.c2 < r.c1 || b.c1 > r.c2); });
      if (hit.length) {
        ctx.change(function () { s.merges = merges.filter(function (m) { return hit.indexOf(m) < 0; }); if (!s.merges.length) delete s.merges; }, { props: true });
        return;
      }
      if (r.r1 === r.r2 && r.c1 === r.c2) return;
      if ((r.r2 - r.r1 + 1) * (r.c2 - r.c1 + 1) > 10000) return;
      var list = ctx.names();
      ctx.change(function () {
        list.slice(1).forEach(function (n) { var c = s.cells[n]; if (c) { delete c.v; delete c.f; tidy(n); } });
        s.merges = merges.concat([ctx.label(r)]);
      }, { cells: list, props: true });
    };

    // ----- rows and columns ----------------------------------------------------------------------------------
    var data = ctx.data;
    A["row-insert"] = function () { var r = ctx.range(); ctx.change(function () { Ops.insertDelete(data(), ctx.active(), "row", r.r1, 1); }); };
    A["row-delete"] = function () { var r = ctx.range(); ctx.change(function () { Ops.insertDelete(data(), ctx.active(), "row", r.r1, -(r.r2 - r.r1 + 1)); }); };
    A["col-insert"] = function () { var r = ctx.range(); ctx.change(function () { Ops.insertDelete(data(), ctx.active(), "col", r.c1, 1); }); };
    A["col-delete"] = function () { var r = ctx.range(); ctx.change(function () { Ops.insertDelete(data(), ctx.active(), "col", r.c1, -(r.c2 - r.c1 + 1)); }); };
    A["hide-rows"] = function () {
      var r = ctx.range(), s = ctx.sheet();
      if (r.r2 - r.r1 + 1 >= ctx.view.dims.rows - 1) return;
      ctx.change(function () {
        var set = {};
        (s.hiddenRows || []).forEach(function (n) { set[n] = true; });
        for (var row = r.r1; row <= Math.min(r.r2, r.r1 + 20000); row++) set[row + 1] = true;
        s.hiddenRows = Object.keys(set).map(Number).sort(function (a, b) { return a - b; });
      }, { props: true });
    };
    A["hide-cols"] = function () {
      var r = ctx.range(), s = ctx.sheet();
      if (r.c2 - r.c1 + 1 >= ctx.view.dims.cols - 1) return;
      ctx.change(function () {
        var set = {};
        (s.hiddenCols || []).forEach(function (l) { set[l] = true; });
        for (var col = r.c1; col <= r.c2; col++) set[F.colName(col)] = true;
        s.hiddenCols = Object.keys(set);
      }, { props: true });
    };
    // show the hidden rows / columns inside the selection (all of them when one cell is selected)
    A.unhide = function () {
      var r = ctx.range(), s = ctx.sheet(), all = r.r1 === r.r2 && r.c1 === r.c2;
      if (!(s.hiddenRows || []).length && !(s.hiddenCols || []).length) return;
      ctx.change(function () {
        if (s.hiddenRows) s.hiddenRows = s.hiddenRows.filter(function (n) { return !all && (n - 1 < r.r1 || n - 1 > r.r2); });
        if (s.hiddenCols) s.hiddenCols = s.hiddenCols.filter(function (l) { var c = F.colIndex(l); return !all && (c < r.c1 || c > r.c2); });
        if (s.hiddenRows && !s.hiddenRows.length) delete s.hiddenRows;
        if (s.hiddenCols && !s.hiddenCols.length) delete s.hiddenCols;
      }, { props: true });
    };
    A.unhideAt = function (marker) {
      var s = ctx.sheet(), row = marker.getAttribute("data-unhide-row"), col = marker.getAttribute("data-unhide-col");
      ctx.change(function () {
        if (row !== null) {                          // every hidden row right above the marker
          var r = +row, set = {};
          (s.hiddenRows || []).forEach(function (n) { set[n] = true; });
          while (r >= 0 && set[r + 1]) { delete set[r + 1]; r--; }
          s.hiddenRows = Object.keys(set).map(Number);
          if (!s.hiddenRows.length) delete s.hiddenRows;
        } else {
          var c = +col, cols = {};
          (s.hiddenCols || []).forEach(function (l) { cols[F.colIndex(l)] = true; });
          while (c >= 0 && cols[c]) { delete cols[c]; c--; }
          s.hiddenCols = Object.keys(cols).map(function (i) { return F.colName(+i); });
          if (!s.hiddenCols.length) delete s.hiddenCols;
        }
      }, { props: true });
    };
    function sortBy(descending) {
      var s = ctx.sheet(), r = ctx.range(), first = Math.max(s.freeze || 0, 0);
      ctx.change(function () { Ops.sortRows(s, ctx.book(), ctx.active(), r.c1, first, descending); });
    }
    A["sort-asc"] = function () { sortBy(false); };
    A["sort-desc"] = function () { sortBy(true); };
    A.freeze = function () {
      var s = ctx.sheet();
      ctx.change(function () { if (s.freeze === 1 && !s.freezeCols) delete s.freeze; else { s.freeze = 1; delete s.freezeCols; } }, { props: true });
    };
    // freeze the rows above and the columns left of the selected cell (again: unfreeze)
    A["freeze-sel"] = function () {
      var s = ctx.sheet(), r = ctx.range();
      ctx.change(function () {
        if (s.freeze === r.r1 && (s.freezeCols || 0) === r.c1 && (r.r1 || r.c1)) { delete s.freeze; delete s.freezeCols; return; }
        if (r.r1) s.freeze = Math.min(r.r1, 1000); else delete s.freeze;
        if (r.c1) s.freezeCols = Math.min(r.c1, 100); else delete s.freezeCols;
      }, { props: true });
    };

    // ----- the toolbar's state -------------------------------------------------------------------------------
    function pressed(act, on) {
      var b = $('[data-act="' + act + '"]');
      if (b) { b.setAttribute("aria-pressed", on ? "true" : "false"); b.classList.add("on-green"); }
    }
    ctx.hooks.refresh.push(function (cell) {
      var s = ctx.sheet(), r = ctx.range();
      $('[data-act="fmt"]').value = cell.fmt || "general";
      pressed("bold", !!cell.b);
      pressed("italic", !!cell.i);
      pressed("underline", !!cell.u);
      pressed("wrap", !!cell.wrap);
      ["left", "center", "right"].forEach(function (a) { pressed("align-" + a, cell.align === a); });
      pressed("freeze", s.freeze === 1 && !s.freezeCols);
      pressed("freeze-sel", !!(s.freeze || s.freezeCols) && !(s.freeze === 1 && !s.freezeCols));
      pressed("merge", (s.merges || []).some(function (m) { var b = Fmt.box(m); return b && b.r1 === r.r1 && b.c1 === r.c1; }));
      $('[data-act="color"]').value = cell.c || "#28251f";
      $('[data-act="fill"]').value = cell.bg || "#fffefb";
    });
  });
})(window);
