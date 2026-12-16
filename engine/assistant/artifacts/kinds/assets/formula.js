// The spreadsheet kind, formula engine: a safe parser (no eval) and an evaluator over a workbook.
//
//   CarlEgidFormula.parse(text)            the syntax tree of "=..." (throws a FormulaError on bad syntax)
//   CarlEgidFormula.Workbook(data)         data = sheet.json; .recalc() computes every formula in dependency order;
//                                          .update(sheet, [{row, col}]) recomputes only what reads those cells
//                                          (formula_graph.js); .value(sheet, "A1") the computed value
//   values                                 number, string, boolean, null (empty) or {error: "#DIV/0!"}; a function
//                                          may return an array (Matrix) that spills into the cells right and below
//   errors                                 #REF! #DIV/0! #VALUE! #NAME? #N/A #NUM! #CIRC! (a cell in a cycle)
//                                          #SPILL! (an array blocked by a filled cell) #CALC! (an empty array)
// Functions are in formula_functions.js and formula_*.js (CarlEgidFormula.FUNCTIONS); names in other languages
// (SOMMA, CERCA.VERT...) come from CarlEgidFormula.ALIASES; dates are serial days since 1899-12-30.
(function (root) {
  "use strict";

  function err(code) { return { error: code }; }
  function isErr(v) { return v !== null && typeof v === "object" && typeof v.error === "string"; }
  function FormulaError(message) { this.message = message; this.name = "FormulaError"; }
  FormulaError.prototype = Object.create(Error.prototype);

  // ----- addresses ---------------------------------------------------------------------------------------------

  function colIndex(letters) {
    var n = 0;
    for (var i = 0; i < letters.length; i++) n = n * 26 + (letters.charCodeAt(i) - 64);
    return n - 1;
  }
  var COL_NAMES = [];
  function colName(index) {
    if (COL_NAMES[index]) return COL_NAMES[index];
    var s = "", n = index + 1;
    while (n > 0) { var m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); }
    if (index < 1024) COL_NAMES[index] = s;
    return s;
  }
  var CELL = /^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$/;
  function parseCell(text) {
    var m = CELL.exec(text);
    if (!m) return null;
    var row = parseInt(m[2], 10) - 1, col = colIndex(m[1].toUpperCase());
    return row < 0 ? null : { row: row, col: col };
  }
  function cellName(row, col) { return colName(col) + (row + 1); }

  // ----- tokens ------------------------------------------------------------------------------------------------

  var NAME = "[A-Za-z_\\u00C0-\\u024F][A-Za-z0-9_.\\u00C0-\\u024F]*";
  // a cell, a range, whole columns (A:C) or whole rows (2:5)
  var REF_BODY = "(?:\\$?[A-Za-z]{1,3}\\$?[0-9]{1,7}(?::\\$?[A-Za-z]{1,3}\\$?[0-9]{1,7})?|\\$?[A-Za-z]{1,3}:\\$?[A-Za-z]{1,3}|\\$?[0-9]{1,7}:\\$?[0-9]{1,7})";
  var MAX_ROWS = 1048576, MAX_COLS = 16384;          // Excel's sheet: a whole column is A1:A1048576
  var TOKEN = new RegExp([
    "(\\s+)",                                                        // 1 space
    "(\"(?:[^\"]|\"\")*\")",                                         // 2 string
    "((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!" + REF_BODY + ")(?![A-Za-z0-9_(])", // 3 sheet ref
    "(" + REF_BODY + ")(?![A-Za-z0-9_(])",                           // 4 ref
    "((?:[0-9]+\\.?[0-9]*|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?)",          // 5 number
    "(" + NAME + ")(?=\\s*\\()",                                     // 6 function
    "(TRUE|FALSE|VERO|FALSO)(?![A-Za-z0-9_])",                       // 7 boolean
    "(#(?:REF!|DIV/0!|VALUE!|NAME\\?|N/A|NUM!|CIRC!|NULL!|SPILL!|CALC!))", // 8 error literal
    "(<=|>=|<>|[-+*/^&=<>%(),;{}])",                                 // 9 operator
    "(" + NAME + ")(?![A-Za-z0-9_.(!])"                              // 10 a defined name (book.names)
  ].join("|"), "iy");

  function tokenize(text) {
    var tokens = [], at = 0;
    while (at < text.length) {
      TOKEN.lastIndex = at;
      var m = TOKEN.exec(text);
      if (!m) throw new FormulaError("Unexpected character at " + (at + 1) + ": " + text.charAt(at));
      at = TOKEN.lastIndex;
      if (m[1]) continue;
      if (m[2]) tokens.push({ t: "str", v: m[2].slice(1, -1).replace(/""/g, "\"") });
      else if (m[3]) tokens.push({ t: "ref", v: m[3] });
      else if (m[4]) tokens.push({ t: "ref", v: m[4] });
      else if (m[5]) tokens.push({ t: "num", v: parseFloat(m[5]) });
      else if (m[6]) tokens.push({ t: "fn", v: m[6].toUpperCase().replace(/^_XLFN\.(_XLWS\.)?/, "") });
      else if (m[7]) tokens.push({ t: "bool", v: /^(TRUE|VERO)$/i.test(m[7]) });
      else if (m[8]) tokens.push({ t: "err", v: m[8].toUpperCase() });
      else if (m[9]) tokens.push({ t: "op", v: m[9] });
      else tokens.push({ t: "name", v: m[10] });
    }
    return tokens;
  }

  // ----- parser (precedence climbing) --------------------------------------------------------------------------

  var BINARY = { "=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5 };
  var MAX_DEPTH = 200;

  function parseRef(text) {
    var sheet = null, body = text, bang = text.lastIndexOf("!");
    if (bang >= 0) {
      sheet = text.slice(0, bang);
      if (sheet.charAt(0) === "'") sheet = sheet.slice(1, -1).replace(/''/g, "'");
      body = text.slice(bang + 1);
    }
    var parts = body.split(":"), a = parseCell(parts[0]), b = parts[1] ? parseCell(parts[1]) : a;
    var line = parts[1] ? /^\$?([A-Za-z]{1,3}|[0-9]{1,7})$/.exec(parts[0]) : null, end = line && /^\$?([A-Za-z]{1,3}|[0-9]{1,7})$/.exec(parts[1]);
    if (!a && line && end && /\d/.test(line[1]) === /\d/.test(end[1])) {          // whole columns / whole rows
      if (/\d/.test(line[1])) {
        a = { row: +line[1] - 1, col: 0 }; b = { row: +end[1] - 1, col: MAX_COLS - 1 };
        if (a.row < 0 || b.row < 0) return { type: "error", v: "#REF!" };
      } else { a = { row: 0, col: colIndex(line[1].toUpperCase()) }; b = { row: MAX_ROWS - 1, col: colIndex(end[1].toUpperCase()) }; }
    }
    if (!a || !b) return { type: "error", v: "#REF!" };
    return { type: parts[1] ? "range" : "cell", sheet: sheet, r1: Math.min(a.row, b.row), c1: Math.min(a.col, b.col),
             r2: Math.max(a.row, b.row), c2: Math.max(a.col, b.col) };
  }

  function parse(text) {
    var source = String(text || "");
    if (source.charAt(0) === "=") source = source.slice(1);
    var tokens = tokenize(source), pos = 0;
    function peek() { return tokens[pos]; }
    function isOp(tok, v) { return tok && tok.t === "op" && tok.v === v; }
    function isSep(tok) { return isOp(tok, ",") || isOp(tok, ";"); }
    function expect(v) {
      if (!isOp(peek(), v)) throw new FormulaError("Expected " + v);
      pos++;
    }
    function arrayLiteral(depth) {                  // {1,2;3,4}: "," between columns, ";" between rows
      var rows = [[]];
      for (;;) {
        var item = expression(0, depth + 1);
        if (item.type !== "num" && item.type !== "str" && item.type !== "bool" && item.type !== "error"
            && !(item.type === "unary" && item.arg.type === "num")) throw new FormulaError("An array holds constants");
        rows[rows.length - 1].push(item.type === "unary" ? { type: "num", v: item.op === "-" ? -item.arg.v : item.arg.v } : item);
        if (isOp(peek(), ",")) { pos++; continue; }
        if (isOp(peek(), ";")) { pos++; rows.push([]); continue; }
        break;
      }
      expect("}");
      var width = rows[0].length;
      if (rows.some(function (r) { return r.length !== width; })) throw new FormulaError("Array rows differ in length");
      return { type: "array", rows: rows };
    }
    function primary(depth) {
      if (depth > MAX_DEPTH) throw new FormulaError("Formula too deeply nested");
      var tok = tokens[pos++];
      if (!tok) throw new FormulaError("Unexpected end of formula");
      if (tok.t === "num") return { type: "num", v: tok.v };
      if (tok.t === "str") return { type: "str", v: tok.v };
      if (tok.t === "bool") return { type: "bool", v: tok.v };
      if (tok.t === "err") return { type: "error", v: tok.v };
      if (tok.t === "ref") return parseRef(tok.v);
      if (tok.t === "name") return { type: "name", v: tok.v };
      if (tok.t === "fn") {
        expect("(");
        var args = [];
        if (!isOp(peek(), ")")) {
          for (;;) {
            if (isSep(peek()) || isOp(peek(), ")")) args.push({ type: "blank" });
            else args.push(expression(0, depth + 1));
            if (isSep(peek())) { pos++; continue; }
            break;
          }
        }
        expect(")");
        return { type: "call", name: tok.v, args: args };
      }
      if (isOp(tok, "{")) return arrayLiteral(depth);
      if (isOp(tok, "(")) { var inner = expression(0, depth + 1); expect(")"); return inner; }
      if (isOp(tok, "-") || isOp(tok, "+")) return { type: "unary", op: tok.v, arg: expression(6, depth + 1) };
      throw new FormulaError("Unexpected " + (tok.v === undefined ? tok.t : tok.v));
    }
    function expression(minimum, depth) {
      var left = primary(depth);
      for (;;) {
        var tok = peek();
        if (isOp(tok, "%")) { pos++; left = { type: "percent", arg: left }; continue; }
        if (!tok || tok.t !== "op" || !(tok.v in BINARY) || BINARY[tok.v] < minimum) break;
        var level = BINARY[tok.v];
        pos++;
        var right = expression(tok.v === "^" ? level : level + 1, depth + 1);
        left = { type: "bin", op: tok.v, left: left, right: right };
      }
      return left;
    }
    if (!tokens.length) throw new FormulaError("Empty formula");
    var tree = expression(0, 0);
    if (pos < tokens.length) throw new FormulaError("Unexpected " + tokens[pos].v);
    return tree;
  }

  // the cell and range references of a tree; `names` collects the function names it calls; with a book, a defined
  // name counts as the range it stands for
  function references(tree, out, names, book) {
    out = out || [];
    if (!tree) return out;
    if (tree.type === "cell" || tree.type === "range") out.push(tree);
    else if (tree.type === "name") { var ref = book && book.nameRef(tree.v); if (ref && ref.type !== "error") out.push(ref); }
    else if (tree.type === "bin") { references(tree.left, out, names, book); references(tree.right, out, names, book); }
    else if (tree.type === "unary" || tree.type === "percent") references(tree.arg, out, names, book);
    else if (tree.type === "call") {
      if (names) names.push(tree.name);
      tree.args.forEach(function (a) { references(a, out, names, book); });
    }
    return out;
  }
  function lookupFunction(name) {
    var api = root.CarlEgidFormula, fn = api.FUNCTIONS[name];
    if (fn) return fn;
    var alias = api.ALIASES[name] || api.ALIASES[name.normalize ? name.normalize("NFD").replace(/[̀-ͯ]/g, "") : name];
    return alias ? api.FUNCTIONS[alias] : undefined;
  }
  function canonical(name) {
    var api = root.CarlEgidFormula;
    if (api.FUNCTIONS[name]) return name;
    var plain = name.normalize ? name.normalize("NFD").replace(/[̀-ͯ]/g, "") : name;
    return api.ALIASES[name] || api.ALIASES[plain] || name;
  }

  // ----- coercion ----------------------------------------------------------------------------------------------

  function toNumber(v) {
    if (isErr(v)) return v;
    if (v === null || v === undefined || v === "") return 0;
    if (typeof v === "number") return v;
    if (typeof v === "boolean") return v ? 1 : 0;
    var text = String(v).trim().replace(/,(?=\d{3}\b)/g, ""), n = Number(text.replace(/%$/, ""));
    if (text === "" || isNaN(n)) return err("#VALUE!");
    return /%$/.test(text) ? n / 100 : n;
  }
  function toText(v) {
    if (v === null || v === undefined) return "";
    if (typeof v === "boolean") return v ? "TRUE" : "FALSE";
    if (typeof v === "number") return formatGeneral(v);
    if (isErr(v)) return v.error;
    return String(v);
  }
  function toBool(v) {
    if (isErr(v)) return v;
    if (typeof v === "boolean") return v;
    if (v === null || v === "") return false;
    if (typeof v === "number") return v !== 0;
    var up = String(v).toUpperCase();
    if (up === "TRUE" || up === "VERO") return true;
    if (up === "FALSE" || up === "FALSO") return false;
    return err("#VALUE!");
  }
  function formatGeneral(n) {
    if (!isFinite(n)) return "#NUM!";
    if (Number.isInteger(n)) return String(n);
    return String(parseFloat(n.toPrecision(12)));
  }
  function compare(a, b) {
    // Excel order: numbers < text < booleans; text case-insensitive; empty equals 0 / "" / FALSE
    function rank(v) { return typeof v === "number" ? 0 : typeof v === "string" ? 1 : typeof v === "boolean" ? 2 : 0; }
    if (a === null) a = typeof b === "string" ? "" : typeof b === "boolean" ? false : 0;
    if (b === null) b = typeof a === "string" ? "" : typeof a === "boolean" ? false : 0;
    var ra = rank(a), rb = rank(b);
    if (ra !== rb) return ra < rb ? -1 : 1;
    if (typeof a === "string") { a = a.toLowerCase(); b = b.toLowerCase(); }
    return a < b ? -1 : a > b ? 1 : 0;
  }

  // ----- arrays: a range of the sheet or a computed matrix, read the same way ----------------------------------

  function Range(book, sheet, r1, c1, r2, c2) {
    this.book = book; this.sheet = sheet; this.r1 = r1; this.c1 = c1; this.r2 = r2; this.c2 = c2;
  }
  Range.prototype.rows = function () { return this.r2 - this.r1 + 1; };
  Range.prototype.cols = function () { return this.c2 - this.c1 + 1; };
  Range.prototype.at = function (r, c) { return this.book.cellValue(this.sheet, this.r1 + r, this.c1 + c); };
  // the values row by row; a huge whole-column (whole-row) range stops at the sheet's last used row (column)
  Range.prototype.values = function () {
    var out = [], last = this.book.lastRow(this.sheet), r2 = Math.min(this.r2, Math.max(last, this.r1));
    var c2 = this.c2 - this.c1 > 255 ? Math.min(this.c2, Math.max(this.book.lastCol(this.sheet), this.c1)) : this.c2;
    for (var r = this.r1; r <= r2; r++) for (var c = this.c1; c <= c2; c++) out.push(this.book.cellValue(this.sheet, r, c));
    return out;
  };
  function Matrix(rows, cols, data) { this.h = rows; this.w = cols; this.data = data; }
  Matrix.prototype.rows = function () { return this.h; };
  Matrix.prototype.cols = function () { return this.w; };
  Matrix.prototype.at = function (r, c) {
    var v = this.data[r * this.w + c];
    return v === undefined ? null : v;
  };
  Matrix.prototype.values = function () { return this.data.slice(); };
  Matrix.from = function (rows) {                   // rows of values -> Matrix (short rows filled with #N/A)
    var width = rows.reduce(function (w, r) { return Math.max(w, r.length); }, 0), data = [];
    rows.forEach(function (r) { for (var c = 0; c < width; c++) data.push(c < r.length ? r[c] : err("#N/A")); });
    return new Matrix(rows.length, width, data);
  };
  function isArray(v) { return v instanceof Range || v instanceof Matrix; }

  // ----- the workbook ------------------------------------------------------------------------------------------

  function Workbook(data) {
    this.load(data);
  }
  Workbook.prototype.load = function (data) {
    this.sheets = (data && Array.isArray(data.sheets) && data.sheets.length ? data.sheets : [{ name: "Sheet1", cells: {} }]);
    this.sheets.forEach(function (s) { s.cells = s.cells || {}; });
    this.values = {};
    this.spill = {};                                // key of a spilled cell -> key of its anchor
    this.spills = {};                               // key of an anchor -> {sheet, r1, c1, r2, c2}
    this.lastRows = {};
    this.lastCols = {};
    this.setNames(data && data.names);
  };
  // the defined names ({Name: "Sheet1!$A$1:$B$5"}, as Excel's workbook names), found whatever their case
  Workbook.prototype.setNames = function (names) {
    var map = this.names = {};
    this.nameTrees = {};
    if (names && typeof names === "object") Object.keys(names).forEach(function (k) { map[k.toLowerCase()] = String(names[k]); });
  };
  Workbook.prototype.nameRef = function (name) {
    var low = String(name).toLowerCase(), text = this.names[low];
    if (!text) return null;
    if (low in this.nameTrees) return this.nameTrees[low];
    var tree;
    try { tree = parse(text); } catch (e) { tree = null; }
    return (this.nameTrees[low] = tree && (tree.type === "cell" || tree.type === "range") ? tree : { type: "error", v: "#REF!" });
  };
  Workbook.prototype.sheetIndex = function (name) {
    if (name === null || name === undefined) return -1;
    var low = String(name).toLowerCase();
    for (var i = 0; i < this.sheets.length; i++) if (this.sheets[i].name.toLowerCase() === low) return i;
    return -1;
  };
  function key(sheet, row, col) { return sheet + ":" + row + ":" + col; }
  Workbook.key = key;
  Workbook.prototype.raw = function (sheet, row, col) {
    var s = this.sheets[sheet];
    return s ? s.cells[cellName(row, col)] : undefined;
  };
  // the value of a cell: computed for a formula (or spilled into it), typed for a constant
  Workbook.prototype.cellValue = function (sheet, row, col) {
    var k = key(sheet, row, col);
    if (k in this.values) return this.values[k];
    var cell = this.raw(sheet, row, col);
    if (!cell) return null;
    if (cell.f) return null;                        // not computed yet (only while ordering)
    return cell.v === undefined || cell.v === "" ? null : cell.v;
  };
  Workbook.prototype.lastRow = function (sheet) {
    if (sheet in this.lastRows) return this.lastRows[sheet];
    var s = this.sheets[sheet], last = 0;
    if (s) for (var name in s.cells) { var at = parseCell(name); if (at && at.row > last) last = at.row; }
    for (var k in this.spills) { var sp = this.spills[k]; if (sp.sheet === sheet && sp.r2 > last) last = sp.r2; }
    this.lastRows[sheet] = last;
    return last;
  };
  Workbook.prototype.lastCol = function (sheet) {
    if (sheet in this.lastCols) return this.lastCols[sheet];
    var s = this.sheets[sheet], last = 0;
    if (s) for (var name in s.cells) { var at = parseCell(name); if (at && at.col > last) last = at.col; }
    for (var k in this.spills) { var sp = this.spills[k]; if (sp.sheet === sheet && sp.c2 > last) last = sp.c2; }
    this.lastCols[sheet] = last;
    return last;
  };
  Workbook.prototype.value = function (sheet, name) {
    var at = parseCell(name), s = typeof sheet === "number" ? sheet : this.sheetIndex(sheet);
    return at && s >= 0 ? this.cellValue(s, at.row, at.col) : err("#REF!");
  };
  // the anchor of the array a cell shows ({sheet, r1, c1, r2, c2}), null when it is not part of one
  Workbook.prototype.spillOf = function (sheet, row, col) {
    var k = key(sheet, row, col), anchor = this.spills[k] ? k : this.spill[k];
    return anchor ? this.spills[anchor] : null;
  };

  // ----- evaluation --------------------------------------------------------------------------------------------

  // the value a formula cell takes: a scalar; an array spills (placed by formula_graph.js's place())
  Workbook.prototype.evaluate = function (tree, sheet) {
    var v = this.evalNode(tree, sheet);
    if (v instanceof Range && v.rows() === 1 && v.cols() === 1) v = v.at(0, 0);
    if (isArray(v)) return v.rows() * v.cols() ? v : err("#CALC!");
    if (typeof v === "number" && !isFinite(v)) return err("#NUM!");
    return v === undefined ? null : v;
  };
  Workbook.prototype.evalNode = function (n, sheet) {
    switch (n.type) {
      case "num": case "str": case "bool": return n.v;
      case "blank": return null;
      case "error": return err(n.v);
      case "array": return Matrix.from(n.rows.map(function (r) { return r.map(function (x) { return x.type === "error" ? err(x.v) : x.v; }); }));
      case "name": {
        var named = this.nameRef(n.v);
        return named ? this.evalNode(named, sheet) : err("#NAME?");
      }
      case "cell": case "range": {
        var s = n.sheet === null || n.sheet === undefined ? sheet : this.sheetIndex(n.sheet);
        if (s < 0) return err("#REF!");
        if (n.type === "cell") return this.cellValue(s, n.r1, n.c1);
        return new Range(this, s, n.r1, n.c1, n.r2, n.c2);
      }
      case "unary": case "percent": {
        var arg = this.evalNode(n.arg, sheet), op = n.type === "percent" ? "%" : n.op;
        return elementwise(arg, null, function (x) {
          var u = toNumber(x);
          return isErr(u) ? u : op === "-" ? -u : op === "%" ? u / 100 : u;
        });
      }
      case "bin": {
        var self = this;
        return elementwise(this.evalNode(n.left, sheet), this.evalNode(n.right, sheet), function (a, b) { return self.binary(n.op, a, b); });
      }
      case "call": {
        var fn = lookupFunction(n.name);
        if (!fn) return err("#NAME?");
        var me = this;
        if (fn.lazy) return fn(n.args, this, sheet);
        return fn(n.args.map(function (a) { return a.type === "blank" ? null : me.evalNode(a, sheet); }), this, sheet, n.args);
      }
    }
    return err("#VALUE!");
  };
  // an operator over arrays: element by element (a single row / column / cell is repeated across the other)
  function elementwise(a, b, fn) {
    var single = function (v) { return isArray(v) && v.rows() === 1 && v.cols() === 1 ? v.at(0, 0) : v; };
    a = single(a); b = single(b);
    if (!isArray(a) && !isArray(b)) return fn(a, b);
    var rows = Math.max(isArray(a) ? a.rows() : 1, isArray(b) ? b.rows() : 1);
    var cols = Math.max(isArray(a) ? a.cols() : 1, isArray(b) ? b.cols() : 1), data = new Array(rows * cols);
    function pick(v, r, c) {
      if (!isArray(v)) return v;
      var rr = v.rows() === 1 ? 0 : r, cc = v.cols() === 1 ? 0 : c;
      return rr < v.rows() && cc < v.cols() ? v.at(rr, cc) : err("#N/A");
    }
    for (var r = 0; r < rows; r++) for (var c = 0; c < cols; c++) data[r * cols + c] = fn(pick(a, r, c), pick(b, r, c));
    return new Matrix(rows, cols, data);
  }
  Workbook.prototype.scalar = function (n, sheet) {
    var v = this.evalNode(n, sheet);
    if (isArray(v)) return v.rows() === 1 && v.cols() === 1 ? v.at(0, 0) : err("#VALUE!");
    return v;
  };
  Workbook.prototype.binary = function (op, a, b) {
    if (isErr(a)) return a;
    if (isErr(b)) return b;
    if (op === "&") return toText(a) + toText(b);
    if (op in { "=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1 }) {
      var c = compare(a, b);
      return op === "=" ? c === 0 : op === "<>" ? c !== 0 : op === "<" ? c < 0 : op === ">" ? c > 0 : op === "<=" ? c <= 0 : c >= 0;
    }
    var x = toNumber(a), y = toNumber(b);
    if (isErr(x)) return x;
    if (isErr(y)) return y;
    if (op === "+") return x + y;
    if (op === "-") return x - y;
    if (op === "*") return x * y;
    if (op === "/") return y === 0 ? err("#DIV/0!") : x / y;
    if (op === "^") { var r = Math.pow(x, y); return isFinite(r) ? r : err("#NUM!"); }
    return err("#VALUE!");
  };

  var api = root.CarlEgidFormula || {};
  api.parse = parse;
  api.tokenize = tokenize;
  api.references = references;
  api.lookupFunction = lookupFunction;
  api.canonical = canonical;
  api.Workbook = Workbook;
  api.Range = Range;
  api.Matrix = Matrix;
  api.isArray = isArray;
  api.elementwise = elementwise;
  api.FormulaError = FormulaError;
  api.MAX_ROWS = MAX_ROWS;
  api.MAX_COLS = MAX_COLS;
  api.err = err;
  api.isErr = isErr;
  api.toNumber = toNumber;
  api.toText = toText;
  api.toBool = toBool;
  api.compare = compare;
  api.formatGeneral = formatGeneral;
  api.parseCell = parseCell;
  api.cellName = cellName;
  api.colName = colName;
  api.colIndex = colIndex;
  api.FUNCTIONS = api.FUNCTIONS || {};
  api.ALIASES = api.ALIASES || {};
  api.VOLATILE = { RAND: 1, RANDBETWEEN: 1, RANDARRAY: 1, NOW: 1, TODAY: 1, OFFSET: 1, INDIRECT: 1 };
  api.random = function () { return Math.random(); };
  root.CarlEgidFormula = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
