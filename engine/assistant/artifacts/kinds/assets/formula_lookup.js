// The spreadsheet kind, lookup, reference and array functions of the formula engine (after formula_functions.js):
// HLOOKUP LOOKUP XMATCH CHOOSE ADDRESS ROW COLUMN ROWS COLUMNS OFFSET INDIRECT (a reference written as text, read
// by the formula parser: never code), and the dynamic arrays that spill (formula_graph.js places them): UNIQUE SORT
// SORTBY FILTER SEQUENCE TRANSPOSE TAKE DROP VSTACK HSTACK CHOOSECOLS CHOOSEROWS RANDARRAY.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, L = F.lib;
  var err = F.err, isErr = F.isErr, toBool = F.toBool, Matrix = F.Matrix;
  var isRange = L.isRange, scalar = L.scalar, num = L.num, need = L.need;

  function asArray(v) { return isRange(v) ? v : Matrix.from([[v]]); }
  function rowsOf(m) {
    var out = [];
    for (var r = 0; r < m.rows(); r++) { var line = []; for (var c = 0; c < m.cols(); c++) line.push(m.at(r, c)); out.push(line); }
    return out;
  }
  function transpose(rows) {
    if (!rows.length) return rows;
    return rows[0].map(function (_, c) { return rows.map(function (r) { return r[c]; }); });
  }
  function option(a, i, fallback) {
    if (a.length <= i || a[i] === null) return fallback;
    return num(a[i]);
  }
  function sameRow(x, y) {
    if (x.length !== y.length) return false;
    for (var i = 0; i < x.length; i++) {
      if (isErr(x[i]) || isErr(y[i])) { if (!(isErr(x[i]) && isErr(y[i]) && x[i].error === y[i].error)) return false; }
      else if (F.compare(x[i], y[i]) !== 0 || (x[i] === null) !== (y[i] === null)) return false;
    }
    return true;
  }
  function refNode(nodes, book, sheet) {            // the cell / range written as an argument: {sheet, r1, c1, r2, c2}
    var n = nodes && nodes[0];
    if (!n) return book.current ? { sheet: book.current.sheet, r1: book.current.row, c1: book.current.col, r2: book.current.row, c2: book.current.col } : null;
    if (n.type !== "cell" && n.type !== "range") return null;
    var s = n.sheet === null || n.sheet === undefined ? sheet : book.sheetIndex(n.sheet);
    return s < 0 ? null : { sheet: s, r1: n.r1, c1: n.c1, r2: n.r2, c2: n.c2 };
  }
  function position(column) {                       // ROW / COLUMN: of the argument, or of the formula's own cell
    return function (a, book, sheet, nodes) {
      if (a.length > 1) return err("#VALUE!");
      var r = refNode(a.length ? nodes : null, book, sheet);
      if (!r) return err("#VALUE!");
      var from = column ? r.c1 : r.r1, to = column ? r.c2 : r.r2, list = [];
      for (var i = from; i <= to; i++) list.push(i + 1);
      if (list.length === 1) return list[0];
      return column ? Matrix.from([list]) : Matrix.from(list.map(function (x) { return [x]; }));
    };
  }
  function keyCompare(x, y) {
    if (isErr(x)) return isErr(y) ? 0 : 1;
    if (isErr(y)) return -1;
    if (x === null) return y === null ? 0 : 1;
    if (y === null) return -1;
    return F.compare(x, y);
  }
  function takeDrop(drop) {
    return function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var rows = rowsOf(asArray(a[0])), r = option(a, 1, null), c = option(a, 2, null);
      if (isErr(r) || isErr(c)) return err("#VALUE!");
      function cut(list, n) {
        if (n === null) return list;
        n = Math.trunc(n);
        if (drop) return n >= 0 ? list.slice(n) : list.slice(0, list.length + n);
        return n >= 0 ? list.slice(0, n) : list.slice(Math.max(0, list.length + n));
      }
      rows = cut(rows, r).map(function (line) { return cut(line, c); });
      return rows.length && rows[0].length ? Matrix.from(rows) : err("#CALC!");
    };
  }
  function stack(vertical) {
    return function (a) {
      if (!a.length) return err("#VALUE!");
      var parts = a.map(function (v) { return rowsOf(asArray(v)); }), out = [];
      if (vertical) parts.forEach(function (p) { out.push.apply(out, p); });
      else {
        var height = Math.max.apply(null, parts.map(function (p) { return p.length; }));
        for (var r = 0; r < height; r++) {
          var line = [];
          parts.forEach(function (p) { var w = p[0].length; for (var c = 0; c < w; c++) line.push(r < p.length ? p[r][c] : err("#N/A")); });
          out.push(line);
        }
      }
      return Matrix.from(out);
    };
  }
  function choose(byColumn) {
    return function (a) {
      if (a.length < 2) return err("#VALUE!");
      var rows = rowsOf(asArray(a[0])), list = byColumn ? transpose(rows) : rows, out = [];
      for (var i = 1; i < a.length; i++) {
        var n = num(a[i]);
        if (isErr(n)) return n;
        n = Math.trunc(n);
        var at = n > 0 ? n - 1 : list.length + n;
        if (!n || at < 0 || at >= list.length) return err("#VALUE!");
        out.push(list[at]);
      }
      return Matrix.from(byColumn ? transpose(out) : out);
    };
  }

  var FUNCTIONS = {
    HLOOKUP: function (a) {
      if (need(a, 3, 4) || !isRange(a[1])) return err("#VALUE!");
      var wanted = scalar(a[0]), index = num(a[2]), approximate = a.length > 3 && a[3] !== null ? toBool(scalar(a[3])) : true;
      if (isErr(wanted)) return wanted;
      if (isErr(index)) return index;
      if (index < 1 || index > a[1].rows()) return err("#REF!");
      var at = L.findIn(L.row(a[1], 0), wanted, approximate ? 1 : 0);
      return at < 0 ? err("#N/A") : a[1].at(Math.trunc(index) - 1, at);
    },
    LOOKUP: function (a) {
      if (need(a, 2, 3) || !isRange(a[1])) return err("#VALUE!");
      var wanted = scalar(a[0]);
      if (isErr(wanted)) return wanted;
      var at = L.findIn(L.line(a[1]), wanted, 1);
      if (at < 0) return err("#N/A");
      var result = a.length > 2 && isRange(a[2]) ? a[2] : a[1];
      return result.cols() === 1 || result.rows() > 1 && a.length < 3 ? result.at(at, result.cols() - 1) : result.at(0, at);
    },
    XMATCH: function (a) {
      if (need(a, 2, 4) || !isRange(a[1])) return err("#VALUE!");
      var wanted = scalar(a[0]), mode = option(a, 2, 0), search = option(a, 3, 1), list = L.line(a[1]);
      if (isErr(wanted)) return wanted;
      if (search < 0) list = list.slice().reverse();
      var at = L.findIn(list, wanted, mode === -1 ? 1 : mode === 1 ? -1 : 0);
      if (at < 0) return err("#N/A");
      return search < 0 ? list.length - at : at + 1;
    },
    CHOOSE: function (a) {
      if (a.length < 2) return err("#VALUE!");
      var n = num(a[0]);
      if (isErr(n)) return n;
      n = Math.trunc(n);
      return n < 1 || n >= a.length ? err("#VALUE!") : a[n];
    },
    ADDRESS: function (a) {
      if (need(a, 2, 5)) return err("#VALUE!");
      var r = num(a[0]), c = num(a[1]), abs = option(a, 2, 1);
      if (isErr(r) || isErr(c) || isErr(abs) || r < 1 || c < 1) return err("#VALUE!");
      var colAbs = abs === 1 || abs === 3 ? "$" : "", rowAbs = abs === 1 || abs === 2 ? "$" : "";
      var out = colAbs + F.colName(Math.trunc(c) - 1) + rowAbs + Math.trunc(r);
      var sheetName = a.length > 4 && a[4] !== null ? L.text(a[4]) : "";
      if (isErr(sheetName)) return sheetName;
      return sheetName ? (/^[A-Za-z_][A-Za-z0-9_.]*$/.test(sheetName) ? sheetName : "'" + sheetName.replace(/'/g, "''") + "'") + "!" + out : out;
    },
    ROW: position(false), COLUMN: position(true),
    ROWS: function (a) { return need(a, 1) ? err("#VALUE!") : asArray(a[0]).rows(); },
    COLUMNS: function (a) { return need(a, 1) ? err("#VALUE!") : asArray(a[0]).cols(); },
    OFFSET: function (a, book, sheet, nodes) {
      if (need(a, 3, 5)) return err("#VALUE!");
      var r = refNode(nodes, book, sheet), dr = num(a[1]), dc = num(a[2]);
      if (!r) return err("#VALUE!");
      if (isErr(dr)) return dr;
      if (isErr(dc)) return dc;
      var h = option(a, 3, r.r2 - r.r1 + 1), w = option(a, 4, r.c2 - r.c1 + 1);
      if (isErr(h) || isErr(w) || h < 1 || w < 1) return err("#REF!");
      var r1 = r.r1 + Math.trunc(dr), c1 = r.c1 + Math.trunc(dc);
      if (r1 < 0 || c1 < 0) return err("#REF!");
      return new F.Range(book, r.sheet, r1, c1, r1 + Math.trunc(h) - 1, c1 + Math.trunc(w) - 1);
    },
    INDIRECT: function (a, book, sheet) {
      if (need(a, 1, 2)) return err("#VALUE!");
      var s = L.text(a[0]);
      if (isErr(s)) return s;
      if (a.length > 1 && a[1] !== null && toBool(scalar(a[1])) === false) return err("#REF!");   // R1C1: not read
      var tree;
      try { tree = F.parse(s.trim()); } catch (e) { return err("#REF!"); }
      if (tree.type !== "cell" && tree.type !== "range") return err("#REF!");
      return book.evalNode(tree, sheet);
    },
    UNIQUE: function (a) {
      if (need(a, 1, 3)) return err("#VALUE!");
      var byCol = a.length > 1 && a[1] !== null && toBool(scalar(a[1])) === true;
      var once = a.length > 2 && a[2] !== null && toBool(scalar(a[2])) === true;
      var rows = rowsOf(asArray(a[0]));
      if (byCol) rows = transpose(rows);
      var groups = [];
      rows.forEach(function (line) {
        for (var i = 0; i < groups.length; i++) if (sameRow(groups[i].line, line)) { groups[i].n++; return; }
        groups.push({ line: line, n: 1 });
      });
      var out = groups.filter(function (g) { return !once || g.n === 1; }).map(function (g) { return g.line; });
      if (!out.length) return err("#CALC!");
      return Matrix.from(byCol ? transpose(out) : out);
    },
    SORT: function (a) {
      if (need(a, 1, 4)) return err("#VALUE!");
      var index = option(a, 1, 1), order = option(a, 2, 1), byCol = a.length > 3 && a[3] !== null && toBool(scalar(a[3])) === true;
      if (isErr(index) || isErr(order)) return err("#VALUE!");
      var rows = rowsOf(asArray(a[0]));
      if (byCol) rows = transpose(rows);
      index = Math.trunc(index) - 1;
      if (index < 0 || (rows[0] && index >= rows[0].length)) return err("#VALUE!");
      var sorted = rows.map(function (line, i) { return { line: line, i: i }; }).sort(function (x, y) {
        return (keyCompare(x.line[index], y.line[index]) * (order < 0 ? -1 : 1)) || x.i - y.i;
      }).map(function (x) { return x.line; });
      return Matrix.from(byCol ? transpose(sorted) : sorted);
    },
    SORTBY: function (a) {
      if (a.length < 2) return err("#VALUE!");
      var rows = rowsOf(asArray(a[0])), keys = [];
      for (var i = 1; i < a.length; i += 2) {
        var by = asArray(a[i]), order = i + 1 < a.length && a[i + 1] !== null ? num(a[i + 1]) : 1;
        if (isErr(order) || by.rows() * by.cols() !== rows.length) return err("#VALUE!");
        keys.push({ values: by.values(), order: order < 0 ? -1 : 1 });
      }
      var sorted = rows.map(function (line, j) { return { line: line, j: j }; }).sort(function (x, y) {
        for (var k = 0; k < keys.length; k++) {
          var c = keyCompare(keys[k].values[x.j], keys[k].values[y.j]) * keys[k].order;
          if (c) return c;
        }
        return x.j - y.j;
      }).map(function (x) { return x.line; });
      return Matrix.from(sorted);
    },
    FILTER: function (a) {
      if (need(a, 2, 3)) return err("#VALUE!");
      var data = asArray(a[0]), include = asArray(a[1]), rows = rowsOf(data), out = [];
      var byRow = include.cols() === 1 && include.rows() === data.rows();
      var byCol = !byRow && include.rows() === 1 && include.cols() === data.cols();
      if (!byRow && !byCol) return err("#VALUE!");
      var flags = include.values();
      for (var i = 0; i < flags.length; i++) {
        if (isErr(flags[i])) return flags[i];
        var keep = toBool(flags[i]);
        if (isErr(keep)) return err("#VALUE!");
        if (!keep) continue;
        if (byRow) out.push(rows[i]); else out.push(rows.map(function (line) { return line[i]; }));
      }
      if (!out.length) return a.length > 2 && a[2] !== null ? a[2] : err("#CALC!");
      return Matrix.from(byRow ? out : transpose(out));
    },
    SEQUENCE: function (a) {
      if (need(a, 1, 4)) return err("#VALUE!");
      var rows = num(a[0]), cols = option(a, 1, 1), start = option(a, 2, 1), step = option(a, 3, 1);
      if ([rows, cols, start, step].some(isErr)) return err("#VALUE!");
      rows = Math.trunc(rows); cols = Math.trunc(cols);
      if (rows < 1 || cols < 1) return err("#CALC!");
      if (rows * cols > 100000) return err("#NUM!");
      var data = [];
      for (var i = 0; i < rows * cols; i++) data.push(start + i * step);
      return new Matrix(rows, cols, data);
    },
    RANDARRAY: function (a) {
      var rows = option(a, 0, 1), cols = option(a, 1, 1);
      if (isErr(rows) || isErr(cols) || rows < 1 || cols < 1 || rows * cols > 100000) return err("#VALUE!");
      var data = [];
      for (var i = 0; i < Math.trunc(rows) * Math.trunc(cols); i++) data.push(F.random());
      return new Matrix(Math.trunc(rows), Math.trunc(cols), data);
    },
    TRANSPOSE: function (a) { return need(a, 1) ? err("#VALUE!") : Matrix.from(transpose(rowsOf(asArray(a[0])))); },
    TAKE: takeDrop(false), DROP: takeDrop(true),
    VSTACK: stack(true), HSTACK: stack(false),
    CHOOSECOLS: choose(true), CHOOSEROWS: choose(false)
  };
  Object.keys(FUNCTIONS).forEach(function (name) { F.FUNCTIONS[name] = FUNCTIONS[name]; });
  F.lib.rowsOf = rowsOf;
})(typeof window !== "undefined" ? window : globalThis);
