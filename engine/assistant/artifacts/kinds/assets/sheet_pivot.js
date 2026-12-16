// The spreadsheet kind, a simple pivot table (a part of sheet.js, see CarlEgidSheetParts): from the table around the
// selection (or the selected range) with a header row, the rows grouped by one column, optionally spread across the
// values of a second one, each group summarised by Sum, Count or Average of a third; written as plain values (not
// formulas: the table does not follow later edits of its source) to a new sheet "Pivot", with the totals.
// One undo step. CarlEgidSheetPivot.table(rows, options) is the computation (no DOM), shared with the tests.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, UI = root.CarlEgidSheetUI, h = UI.h;
  var MAX_KEYS = 1000;

  function keyOf(v) { return v === null || v === undefined || v === "" ? "" : typeof v === "string" ? "s" + v.toLowerCase() : "v" + String(v); }
  function order(a, b) { return F.compare(a.value, b.value); }
  // records: [[rowValue, colValue, value], ...]; how: sum | count | average -> {rows, cols, cell(r, c), rowTotal, colTotal, total}
  function table(records, how) {
    var rows = {}, cols = {}, cells = {}, rowList = [], colList = [];
    function slot(map, list, v) {
      var k = keyOf(v);
      if (!(k in map)) { if (list.length >= MAX_KEYS) return null; map[k] = { value: v === "" ? null : v, key: k }; list.push(map[k]); }
      return k;
    }
    function add(k, v) {
      var s = cells[k] || (cells[k] = { sum: 0, n: 0, count: 0 });
      if (v !== null && v !== undefined && v !== "") s.count++;
      if (typeof v === "number") { s.sum += v; s.n++; }
    }
    records.forEach(function (rec) {
      var r = slot(rows, rowList, rec[0]), c = slot(cols, colList, rec[1]);
      if (r === null || c === null) return;
      add(r + "\u0000" + c, rec[2]); add(r + "\u0000*", rec[2]); add("*\u0000" + c, rec[2]); add("*\u0000*", rec[2]);
    });
    rowList.sort(order);
    colList.sort(order);
    function result(k) {
      var s = cells[k];
      if (!s) return null;
      if (how === "count") return s.count;
      if (how === "average") return s.n ? +(s.sum / s.n).toPrecision(15) : null;
      return s.n ? +s.sum.toPrecision(15) : 0;
    }
    return { rows: rowList, cols: colList, cell: function (r, c) { return result((r ? r.key : "*") + "\u0000" + (c ? c.key : "*")); } };
  }

  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, A = ctx.actions;
    function source() {
      var s = ctx.sheet(), r = ctx.range(), size;
      if (r.r1 !== r.r2 || r.c1 !== r.c2) size = Ops.used(s);
      return !size ? Ops.region(s, r.r1, r.c1)
        : { r1: r.r1, c1: r.c1, r2: Math.min(r.r2, Math.max(size.rows - 1, r.r1)), c2: Math.min(r.c2, Math.max(size.cols - 1, r.c1)) };
    }
    function header(box, c) {
      var v = ctx.book().cellValue(ctx.active(), box.r1, c);
      return v !== null && v !== "" ? F.toText(v) : t("Column {name}", { name: F.colName(c) });
    }
    function build(box, rowCol, colCol, valueCol, how) {
      var book = ctx.book(), index = ctx.active(), records = [];
      for (var r = box.r1 + 1; r <= box.r2; r++) {
        var v = book.cellValue(index, r, valueCol);
        records.push([book.cellValue(index, r, rowCol), colCol < 0 ? null : book.cellValue(index, r, colCol), F.isErr(v) ? null : v]);
      }
      return table(records, how);
    }
    function write(result, names) {
      var cells = {}, cols = names.col ? result.cols : [null], width = cols.length + (names.col ? 1 : 0);
      function put(r, c, v, bold) {
        if (v === null || v === undefined) return;
        var cell = { v: v };
        if (bold) cell.b = true;
        cells[F.cellName(r, c)] = cell;
      }
      put(0, 0, names.col ? names.row + " \\ " + names.col : names.row, true);
      cols.forEach(function (c, i) { put(0, i + 1, names.col ? (c.value === null ? t("(empty)") : c.value) : names.value, true); });
      if (names.col) put(0, width, t("Total"), true);
      result.rows.forEach(function (row, i) {
        put(i + 1, 0, row.value === null ? t("(empty)") : row.value, false);
        cols.forEach(function (c, j) { put(i + 1, j + 1, result.cell(row, c), false); });
        if (names.col) put(i + 1, width, result.cell(row, null), true);
      });
      var last = result.rows.length + 1;
      put(last, 0, t("Total"), true);
      cols.forEach(function (c, j) { put(last, j + 1, result.cell(null, c), true); });
      if (names.col) put(last, width, result.cell(null, null), true);
      return cells;
    }
    A.pivot = function () {
      var box = source();
      if (box.r2 <= box.r1 || box.c2 < box.c1) { ctx.say(t("Select a table with a header row")); return; }
      UI.panel(t("Pivot table"), t, function (p) {
        function columns(none) {
          var options = none ? [["-1", t("(none)")]] : [];
          for (var c = box.c1; c <= box.c2; c++) options.push([String(c), header(box, c)]);
          return options;
        }
        var rowsBy = UI.select(columns(false), String(box.c1)), colsBy = UI.select(columns(true), "-1");
        var valueOf = UI.select(columns(false), String(Math.min(box.c2, box.c1 + 1)));
        var how = UI.select([["sum", t("Sum")], ["count", t("Count")], ["average", t("Average")]], "sum");
        p.appendChild(h("p", { "class": "muted", text: t("From {range}", { range: ctx.label(box) }) }));
        p.appendChild(UI.field(t("Rows"), rowsBy));
        p.appendChild(UI.field(t("Columns"), colsBy));
        p.appendChild(UI.field(t("Values"), valueOf));
        p.appendChild(UI.field(t("Summarize by"), how));
        p.appendChild(h("div", { "class": "row" }, [h("button", { type: "button", "class": "primary", text: t("Create"), on: { click: function () {
          var rc = +rowsBy.value, cc = +colsBy.value, vc = +valueOf.value, method = how.value;
          var result = build(box, rc, cc, vc, method);
          var label = how.options[how.selectedIndex].text + " " + header(box, vc);
          var cells = write(result, { row: header(box, rc), col: cc >= 0 ? header(box, cc) : "", value: label });
          var data = ctx.data(), taken = data.sheets.map(function (s) { return s.name.toLowerCase(); }), base = t("Pivot"), name = base, n = 2;
          while (taken.indexOf(name.toLowerCase()) >= 0) name = base + " " + n++;
          UI.closePanel();
          ctx.change(function () { data.sheets.push({ name: name, cells: cells, freeze: 1, colWidths: { A: 160 } }); });
          ctx.goSheet(data.sheets.length - 1);
          ctx.wrap.focus();
          ctx.say(t("Pivot table written to {sheet}", { sheet: name }));
        } } })]));
      });
    };
  });
  root.CarlEgidSheetPivot = { table: table };
})(window);
