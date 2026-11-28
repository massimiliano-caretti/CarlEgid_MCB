// The spreadsheet kind, operations on the cells (no DOM): references moved in formulas, rows / columns inserted and
// deleted (with the sheet's merges, formats, validation, charts, filter and hidden rows / columns), sorting,
// autofill, TSV copy / paste, number formats (sheet_format.js). CarlEgidSheetOps.*; formula.js comes first.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula;
  var STRING = /("(?:[^"]|"")*")/;
  var REF = /((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?(\$?)([A-Za-z]{1,3})(\$?)([0-9]{1,7})(?![A-Za-z0-9_(!])/g;

  function sheetOf(prefix) {
    if (!prefix) return null;
    var name = prefix.slice(0, -1);
    return name.charAt(0) === "'" ? name.slice(1, -1).replace(/''/g, "'") : name;
  }
  // every reference of a formula through move(ref) -> {row, col} | null (#REF!), strings left alone
  function mapRefs(formula, move) {
    return formula.split(STRING).map(function (part, index) {
      if (index % 2 === 1) return part;
      return part.replace(REF, function (all, prefix, absCol, letters, absRow, digits, offset, whole) {
        var before = whole.charAt(offset - 1);
        if (before && /[A-Za-z0-9_.$]/.test(before) && !prefix) return all;
        var ref = { sheet: sheetOf(prefix), row: parseInt(digits, 10) - 1, col: F.colIndex(letters.toUpperCase()),
                    absRow: !!absRow, absCol: !!absCol, end: whole.charAt(offset - 1) === ":" ? "end" : (whole.charAt(offset + all.length) === ":" ? "start" : "") };
        var moved = move(ref);
        if (!moved) return (prefix || "") + "#REF!";
        return (prefix || "") + absCol + F.colName(moved.col) + absRow + (moved.row + 1);
      });
    }).join("");
  }
  // a formula copied by (dr, dc): relative references follow, $ ones stay
  function shiftFormula(formula, dr, dc) {
    return mapRefs(formula, function (r) {
      var row = r.absRow ? r.row : r.row + dr, col = r.absCol ? r.col : r.col + dc;
      return row < 0 || col < 0 ? null : { row: row, col: col };
    });
  }
  function copyCell(cell, dr, dc) {
    var out = JSON.parse(JSON.stringify(cell));
    if (out.f) { out.f = shiftFormula(out.f, dr, dc); delete out.v; delete out.sp; delete out.sa; }
    return out;
  }

  // ----- rows and columns --------------------------------------------------------------------------------------
  // axis "row" | "col", at = index, count > 0 inserts, < 0 deletes; every formula of the book that points at the
  // sheet is rewritten (a deleted single reference becomes #REF!)
  function insertDelete(book, sheetIndex, axis, at, count) {
    var sheet = book.sheets[sheetIndex], moved = {};
    Object.keys(sheet.cells).forEach(function (name) {
      var p = F.parseCell(name), index = axis === "row" ? p.row : p.col;
      if (count < 0 && index >= at && index < at - count) return;
      if (index >= at) { if (axis === "row") p.row += count; else p.col += count; }
      moved[F.cellName(p.row, p.col)] = sheet.cells[name];
    });
    sheet.cells = moved;
    shiftExtras(sheet, axis, at, count);
    if (axis === "col" && sheet.colWidths) {
      var widths = {};
      Object.keys(sheet.colWidths).forEach(function (letters) {
        var c = F.colIndex(letters);
        if (count < 0 && c >= at && c < at - count) return;
        widths[F.colName(c >= at ? c + count : c)] = sheet.colWidths[letters];
      });
      sheet.colWidths = widths;
    }
    var name = sheet.name.toLowerCase();
    book.sheets.forEach(function (other, otherIndex) {
      Object.keys(other.cells).forEach(function (address) {
        var cell = other.cells[address];
        if (!cell.f) return;
        cell.f = mapRefs(cell.f, function (r) {
          var target = r.sheet === null ? otherIndex : -1;
          if (r.sheet !== null && r.sheet.toLowerCase() === name) target = sheetIndex;
          if (target !== sheetIndex) return { row: r.row, col: r.col };
          var value = axis === "row" ? r.row : r.col, next = value;
          if (count > 0 && value >= at) next = value + count;
          if (count < 0) {
            if (value >= at - count) next = value + count;
            else if (value >= at) {
              if (r.end === "") return null;
              next = r.end === "end" ? at - 1 : at;
              if (next < 0) return null;
            }
          }
          return axis === "row" ? { row: next, col: r.col } : { row: r.row, col: next };
        });
        delete cell.v;
      });
    });
  }

  // ----- sorting -----------------------------------------------------------------------------------------------
  function used(sheet) {
    var rows = 0, cols = 0;
    Object.keys(sheet.cells).forEach(function (name) {
      var p = F.parseCell(name);
      if (p.row + 1 > rows) rows = p.row + 1;
      if (p.col + 1 > cols) cols = p.col + 1;
    });
    return { rows: rows, cols: cols };
  }
  // the rows from `first` on sorted by column `col` (values from book's computed values), empty last
  function sortRows(sheet, book, sheetIndex, col, first, descending) {
    var size = used(sheet), rows = [];
    for (var r = first; r < size.rows; r++) {
      var cells = [];
      for (var c = 0; c < size.cols; c++) cells.push(sheet.cells[F.cellName(r, c)]);
      rows.push({ key: book.cellValue(sheetIndex, r, col), cells: cells });
    }
    rows.sort(function (a, b) {
      var ae = a.key === null || a.key === "", be = b.key === null || b.key === "";
      if (ae || be) return ae === be ? 0 : ae ? 1 : -1;
      var x = F.compare(F.isErr(a.key) ? a.key.error : a.key, F.isErr(b.key) ? b.key.error : b.key);
      return descending ? -x : x;
    });
    rows.forEach(function (item, index) {
      item.cells.forEach(function (cell, c) {
        var name = F.cellName(first + index, c);
        if (cell) sheet.cells[name] = cell; else delete sheet.cells[name];
      });
    });
  }

  // ----- autofill ----------------------------------------------------------------------------------------------
  // the cells of a source block (rows r1..r2, cols c1..c2) continued down to row `to`: a numeric column of 2+ values
  // continues its step, a single number or text repeats, a formula follows its relative references
  function autofill(sheet, r1, c1, r2, c2, to) {
    for (var c = c1; c <= c2; c++) {
      var source = [];
      for (var r = r1; r <= r2; r++) source.push(sheet.cells[F.cellName(r, c)] || null);
      var nums = source.every(function (cell) { return cell && !cell.f && typeof cell.v === "number"; });
      var step = nums && source.length > 1 ? (source[source.length - 1].v - source[0].v) / (source.length - 1) : 0;
      for (var target = r2 + 1; target <= to; target++) {
        var offset = target - r1, from = source[offset % source.length], name = F.cellName(target, c);
        if (!from) { delete sheet.cells[name]; continue; }
        if (nums && source.length > 1) {
          var made = JSON.parse(JSON.stringify(from));
          made.v = +(source[0].v + step * offset).toPrecision(15);
          sheet.cells[name] = made;
        } else sheet.cells[name] = copyCell(from, target - (r1 + offset % source.length), 0);
      }
    }
  }

  // ----- display (sheet_format.js: the page's locale) -------------------------------------------------------
  function display(value, cell, locale) { return root.CarlEgidSheetFormat.display(value, cell, locale); }
  function parseInput(text, cell, locale) { return root.CarlEgidSheetFormat.parseInput(text, cell, locale); }

  // ----- the sheet's parts after rows / columns are inserted or deleted ----------------------------------------
  // a range "A1:B5" moved like the cells (a range losing all of its rows / columns is null)
  function shiftRange(text, axis, at, count) {
    var b = root.CarlEgidSheetFormat.box(text);
    if (!b) return text;
    var lo = axis === "row" ? b.r1 : b.c1, hi = axis === "row" ? b.r2 : b.c2;
    if (count > 0) { if (lo >= at) lo += count; if (hi >= at) hi += count; }
    else {
      var gone = -count, end = at + gone;
      var move = function (v, isEnd) { return v >= end ? v - gone : v >= at ? (isEnd ? at - 1 : at) : v; };
      lo = move(lo, false); hi = move(hi, true);
      if (hi < lo) return null;
    }
    if (axis === "row") { b.r1 = lo; b.r2 = hi; } else { b.c1 = lo; b.c2 = hi; }
    var a = F.cellName(b.r1, b.c1), z = F.cellName(b.r2, b.c2);
    return String(text).indexOf(":") >= 0 ? a + ":" + z : a;
  }
  function shiftExtras(sheet, axis, at, count) {
    var keep = function (list, field) {
      return (list || []).map(function (item) {
        var moved = shiftRange(item[field], axis, at, count);
        if (moved === null) return null;
        item[field] = moved;
        return item;
      }).filter(Boolean);
    };
    if (sheet.merges) sheet.merges = sheet.merges.map(function (m) { return shiftRange(m, axis, at, count); }).filter(function (m) { return m && m.indexOf(":") > 0; });
    ["cf", "validation"].forEach(function (k) { if (sheet[k]) sheet[k] = keep(sheet[k], "range"); });
    if (sheet.charts) {
      sheet.charts = keep(sheet.charts, "range");
      sheet.charts.forEach(function (c) { if (c.at) c.at = shiftRange(c.at, axis, at, count) || F.cellName(axis === "row" ? at : 0, axis === "col" ? at : 0); });
    }
    if (sheet.filter) {
      var range = shiftRange(sheet.filter.range, axis, at, count);
      if (range === null) delete sheet.filter; else sheet.filter.range = range;
    }
    var index = function (v) { return count > 0 ? (v >= at ? v + count : v) : (v >= at - count ? v + count : v >= at ? null : v); };
    if (axis === "row") {
      if (sheet.hiddenRows) sheet.hiddenRows = sheet.hiddenRows.map(function (n) { var m = index(n - 1); return m === null ? null : m + 1; }).filter(Boolean);
      if (sheet.rowHeights) {
        var heights = {};
        Object.keys(sheet.rowHeights).forEach(function (n) { var m = index(+n - 1); if (m !== null) heights[String(m + 1)] = sheet.rowHeights[n]; });
        sheet.rowHeights = heights;
      }
    } else if (sheet.hiddenCols) {
      sheet.hiddenCols = sheet.hiddenCols.map(function (l) { var m = index(F.colIndex(l)); return m === null ? null : F.colName(m); }).filter(Boolean);
    }
  }

  // ----- TSV ---------------------------------------------------------------------------------------------------
  function tsvField(text) { return /[\t\n"]/.test(text) ? "\"" + text.replace(/"/g, "\"\"") + "\"" : text; }
  function toTsv(rows) { return rows.map(function (row) { return row.map(tsvField).join("\t"); }).join("\n"); }
  function fromTsv(text) {
    var rows = [[]], field = "", quoted = false, i = 0, s = String(text).replace(/\r\n?/g, "\n");
    if (s.charAt(s.length - 1) === "\n") s = s.slice(0, -1);
    for (; i < s.length; i++) {
      var ch = s.charAt(i);
      if (quoted) {
        if (ch === "\"" && s.charAt(i + 1) === "\"") { field += "\""; i++; } else if (ch === "\"") quoted = false; else field += ch;
      } else if (ch === "\"" && field === "") quoted = true;
      else if (ch === "\t") { rows[rows.length - 1].push(field); field = ""; }
      else if (ch === "\n") { rows[rows.length - 1].push(field); field = ""; rows.push([]); }
      else field += ch;
    }
    rows[rows.length - 1].push(field);
    return rows;
  }

  root.CarlEgidSheetOps = { mapRefs: mapRefs, shiftFormula: shiftFormula, copyCell: copyCell, insertDelete: insertDelete,
                            sortRows: sortRows, autofill: autofill, display: display, parseInput: parseInput,
                            toTsv: toTsv, fromTsv: fromTsv, used: used, shiftRange: shiftRange };
})(typeof window !== "undefined" ? window : globalThis);
