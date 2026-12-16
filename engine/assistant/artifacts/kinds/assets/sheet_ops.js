// The spreadsheet kind, operations on the cells (no DOM): references moved in formulas, rows / columns inserted and
// deleted (with the sheet's merges, formats, validation, charts, filter and hidden rows / columns), sorting (a range
// or the table around a cell, formulas re-based), autofill, TSV copy / paste, number formats (sheet_format.js).
// CarlEgidSheetOps.*; formula.js comes first.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula;
  var STRING = /("(?:[^"]|"")*")/;
  var REF = /((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?(\$?)([A-Za-z]{1,3})(\$?)([0-9]{1,7})(?![A-Za-z0-9_(!])/g;
  // whole columns (A:C) and whole rows (2:5)
  var LINES = /((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?(\$?)([A-Za-z]{1,3}|[0-9]{1,7}):(\$?)([A-Za-z]{1,3}|[0-9]{1,7})(?![A-Za-z0-9_(!:])/g;

  function sheetOf(prefix) {
    if (!prefix) return null;
    var name = prefix.slice(0, -1);
    return name.charAt(0) === "'" ? name.slice(1, -1).replace(/''/g, "'") : name;
  }
  // every reference of a formula through move(ref) -> {row, col} | null (#REF!), strings left alone; the two ends of
  // a whole-column (whole-row) reference come as ranges' ends with only their col (row) read
  function mapLines(part, move) {
    if (part.indexOf(":") < 0) return part;
    return part.replace(LINES, function (all, prefix, abs1, one, abs2, two, offset, whole) {
      var before = whole.charAt(offset - 1), rows = /\d/.test(one);
      if (rows !== /\d/.test(two) || (before && /[A-Za-z0-9_.$:]/.test(before) && !prefix)) return all;
      var sheet = sheetOf(prefix), ends = [[one, abs1, "start"], [two, abs2, "end"]].map(function (e) {
        var at = rows ? +e[0] - 1 : F.colIndex(e[0].toUpperCase()), abs = !!e[1];
        var moved = move({ sheet: sheet, row: rows ? at : 0, col: rows ? 0 : at, absRow: rows ? abs : true, absCol: rows ? true : abs, end: e[2], line: rows ? "row" : "col" });
        return moved ? [at, rows ? moved.row : moved.col, e[1]] : null;
      });
      // gone, or every line it covered deleted (its ends crossed)
      if (!ends[0] || !ends[1] || ends[0][1] < 0 || (ends[1][1] < ends[0][1] && ends[1][0] >= ends[0][0])) return (prefix || "") + "#REF!";
      var name = function (e) { return e[2] + (rows ? e[1] + 1 : F.colName(e[1])); };
      return (prefix || "") + name(ends[0]) + ":" + name(ends[1]);
    });
  }
  function mapRefs(formula, move) {
    return (formula.indexOf("\"") < 0 ? [formula] : formula.split(STRING)).map(function (part, index) {
      if (index % 2 === 1) return part;
      part = mapLines(part, move);
      var startSheet = null;                        // Sheet!A1:B5: the range's end is on the start's sheet
      return part.replace(REF, function (all, prefix, absCol, letters, absRow, digits, offset, whole) {
        var before = whole.charAt(offset - 1);
        if (before && /[A-Za-z0-9_.$]/.test(before) && !prefix) return all;
        var end = before === ":" ? "end" : (whole.charAt(offset + all.length) === ":" ? "start" : "");
        var sheet = end === "end" && !prefix ? startSheet : sheetOf(prefix);
        startSheet = end === "start" ? sheet : null;
        var ref = { sheet: sheet, row: parseInt(digits, 10) - 1, col: F.colIndex(letters.toUpperCase()),
                    absRow: !!absRow, absCol: !!absCol, end: end };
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
    // the named ranges ({Name: "Sheet!$A$1:$B$5"}) move with their cells, as the formulas do
    if (book.names) Object.keys(book.names).forEach(function (key) { book.names[key] = mapRefs(book.names[key], mover(-1)); });
    book.sheets.forEach(function (other, otherIndex) {
      Object.keys(other.cells).forEach(function (address) {
        var cell = other.cells[address];
        if (!cell.f) return;
        cell.f = mapRefs(cell.f, mover(otherIndex));
        delete cell.v;
      });
    });
    function mover(otherIndex) {
      return function (r) {
          var target = r.sheet === null ? otherIndex : -1;
          if (r.sheet !== null && r.sheet.toLowerCase() === name) target = sheetIndex;
          if (target !== sheetIndex || (r.line && (r.line === "col") === (axis === "row"))) return { row: r.row, col: r.col };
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
      };
    }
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
  function letterCache() { var letters = []; return function (c) { return letters[c] || (letters[c] = F.colName(c)); }; }
  function filled(cell) { return !!cell && (!!cell.f || (cell.v !== undefined && cell.v !== null && cell.v !== "")); }
  // the table around a cell, as Excel's current region: grown while a row or a column next to it (corners included)
  // has a filled cell; a blank row or column ends it
  function region(sheet, row, col) {
    var cells = sheet.cells, b = { r1: row, c1: col, r2: row, c2: col }, letter = letterCache();
    function rowFilled(r, c1, c2) { if (r < 0) return false; for (var c = Math.max(0, c1); c <= c2; c++) if (filled(cells[letter(c) + (r + 1)])) return true; return false; }
    function colFilled(c, r1, r2) { if (c < 0) return false; var l = letter(c); for (var r = Math.max(0, r1); r <= r2; r++) if (filled(cells[l + (r + 1)])) return true; return false; }
    var rows = true, cols = true;                     // a side is looked at again only when the other one grew
    while (rows || cols) {
      if (rows) {
        rows = false;
        while (rowFilled(b.r2 + 1, b.c1 - 1, b.c2 + 1)) { b.r2++; cols = true; }
        while (rowFilled(b.r1 - 1, b.c1 - 1, b.c2 + 1)) { b.r1--; cols = true; }
      }
      if (cols) {
        cols = false;
        while (colFilled(b.c2 + 1, b.r1 - 1, b.r2 + 1)) { b.c2++; rows = true; }
        while (colFilled(b.c1 - 1, b.r1 - 1, b.r2 + 1)) { b.c1--; rows = true; }
      }
    }
    return b;
  }
  // the box's first row reads as a header: frozen, or text only over a column whose next row is not text, or bold
  function hasHeader(sheet, book, index, box) {
    if (box.r2 <= box.r1) return false;
    if ((sheet.freeze || 0) > box.r1) return true;
    var texts = 0, bold = false, under = false;
    for (var c = box.c1; c <= box.c2; c++) {
      var cell = sheet.cells[F.cellName(box.r1, c)], v = book.cellValue(index, box.r1, c);
      if (v === null || v === "") continue;
      if (typeof v !== "string" || (cell && cell.f)) return false;
      texts++;
      if (cell && cell.b) bold = true;
      var below = book.cellValue(index, box.r1 + 1, c);
      if (below !== null && below !== "" && typeof below !== "string") under = true;
    }
    return texts > 0 && (bold || under);
  }
  // the first of the box's last TAIL rows with a formula over a range of the rows above it (a totals row): it and the
  // rows after it are not data and stay where they are; the last data row is returned
  var TAIL = 10, RANGE = /(?:^|[^A-Za-z0-9_$.!])\$?[A-Za-z]{1,3}\$?([0-9]{1,7}):\$?[A-Za-z]{1,3}\$?([0-9]{1,7})(?![0-9])/g;
  function dataEnd(sheet, box, first) {
    var letter = letterCache();
    for (var r = Math.max(first + 1, box.r2 - TAIL + 1); r <= box.r2; r++) {
      for (var c = box.c1; c <= box.c2; c++) {
        var cell = sheet.cells[letter(c) + (r + 1)];
        if (!cell || !cell.f || cell.f.indexOf(":") < 0) continue;
        var text = cell.f.split(STRING).filter(function (part, i) { return i % 2 === 0; }).join(" "), m;
        RANGE.lastIndex = 0;
        while ((m = RANGE.exec(text))) {
          var a = Math.min(+m[1], +m[2]) - 1, z = Math.max(+m[1], +m[2]) - 1;
          if (z < r && z >= first && a >= first - 1) return r - 1;
        }
      }
    }
    return box.r2;
  }
  // the rows of box (r1..r2, c1..c2) sorted by keys [{col, desc}] (values from the book's computed values; empty
  // cells last, ties keep their order). A formula of the box keeps pointing at the same logical cells: a single
  // reference to a cell of the box follows that cell to its new row; ranges and cells outside the box stay.
  function sortRange(sheet, book, index, box, keys) {
    var rows = [], place = {}, own = String(sheet.name || "").toLowerCase(), letter = letterCache();
    for (var r = box.r1; r <= box.r2; r++) {
      var cells = [];
      for (var c = box.c1; c <= box.c2; c++) cells.push(sheet.cells[letter(c) + (r + 1)]);
      rows.push({ from: r, cells: cells, keys: keys.map(function (k) { return book.cellValue(index, r, k.col); }) });
    }
    rows.sort(function (a, b) {
      for (var i = 0; i < keys.length; i++) {
        var x = a.keys[i], y = b.keys[i], xe = x === null || x === "", ye = y === null || y === "";
        if (xe || ye) { if (xe !== ye) return xe ? 1 : -1; continue; }
        var d = F.compare(F.isErr(x) ? x.error : x, F.isErr(y) ? y.error : y);
        if (d) return keys[i].desc ? -d : d;
      }
      return a.from - b.from;
    });
    rows.forEach(function (item, i) { place[item.from] = box.r1 + i; });
    function inBox(row, col) { return row >= box.r1 && row <= box.r2 && col >= box.c1 && col <= box.c2; }
    function rebase(formula) {
      if (formula.indexOf("\"") >= 0 || formula.indexOf("!") >= 0) {
        return mapRefs(formula, function (ref) {
          var here = ref.sheet === null || ref.sheet.toLowerCase() === own;
          if (here && ref.end === "" && inBox(ref.row, ref.col)) return { row: place[ref.row], col: ref.col };
          return { row: ref.row, col: ref.col };
        });
      }
      // the common case (no text, no other sheet) without mapRefs' objects: 20k formulas sort at the speed of the rest
      return formula.replace(REF, function (all, prefix, absCol, letters, absRow, digits, offset, whole) {
        var before = whole.charAt(offset - 1), row = +digits - 1;
        if ((before && /[A-Za-z0-9_.$:]/.test(before)) || whole.charAt(offset + all.length) === ":") return all;
        if (!inBox(row, F.colIndex(letters.toUpperCase())) || place[row] === row) return all;
        return absCol + letters + absRow + (place[row] + 1);
      });
    }
    rows.forEach(function (item, i) {
      item.cells.forEach(function (cell, c) {
        var name = letter(box.c1 + c) + (box.r1 + i + 1);
        if (!cell) { delete sheet.cells[name]; return; }
        if (cell.f) { cell.f = rebase(cell.f); delete cell.v; delete cell.sp; delete cell.sa; }
        sheet.cells[name] = cell;
      });
    });
    return rows.length;
  }
  // the rows from `first` on sorted by column `col` over the used columns (the older call, kept for its callers)
  function sortRows(sheet, book, sheetIndex, col, first, descending) {
    var size = used(sheet);
    if (size.rows <= first) return 0;
    return sortRange(sheet, book, sheetIndex, { r1: first, c1: 0, r2: size.rows - 1, c2: Math.max(size.cols - 1, col) },
                     [{ col: col, desc: !!descending }]);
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
                            sortRows: sortRows, sortRange: sortRange, region: region, hasHeader: hasHeader,
                            dataEnd: dataEnd, filled: filled, autofill: autofill, display: display, parseInput: parseInput,
                            toTsv: toTsv, fromTsv: fromTsv, used: used, shiftRange: shiftRange };
})(typeof window !== "undefined" ? window : globalThis);
