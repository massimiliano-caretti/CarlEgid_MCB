// The spreadsheet kind, the formula engine's dependency graph (formula.js comes first): the full recalculation, the
// incremental one after an edit, and the arrays that spill.
//
//   book.recalc()                   every formula, each after the formula cells it reads (Kahn's order); a cell in a
//                                   cycle (or reading one) is #CIRC!
//   book.update(sheet, [{row,col}]) after those cells changed (a value typed, a formula written or cleared): only the
//                                   formulas that read them, directly or through others, and the volatile ones
//                                   (RAND, NOW, OFFSET, INDIRECT...) are computed again; falls back to recalc() when
//                                   arrays spill or many cells changed
// The graph: a formula's references are resolved once; the formulas reading a cell are found through an index by
// address (single cells) and a list of the ranges per sheet; the formula cells inside a range through a per-column
// list sorted by row (binary search), so a sheet of 100,000 cells never compares every formula with every other.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, W = F.Workbook, key = W.key, err = F.err, isErr = F.isErr;
  var MAX_INCREMENTAL = 400, SPILL_PASSES = 4, DYNAMIC = { OFFSET: 1, INDIRECT: 1 };

  function lowerBound(list, row) {
    var lo = 0, hi = list.length;
    while (lo < hi) { var mid = (lo + hi) >> 1; if (list[mid].row < row) lo = mid + 1; else hi = mid; }
    return lo;
  }

  // ----- building the graph ------------------------------------------------------------------------------------
  W.prototype.record = function (sheet, row, col, formula) {
    var c = { k: key(sheet, row, col), sheet: sheet, row: row, col: col, f: formula, users: [], deps: [] };
    var names = [];
    try { c.tree = F.parse(formula); } catch (e) { c.tree = null; }
    var refs = c.tree ? F.references(c.tree, [], names, this) : [];
    c.refs = [];
    for (var i = 0; i < refs.length; i++) {
      var r = refs[i], s = r.sheet === null || r.sheet === undefined ? sheet : this.sheetIndex(r.sheet);
      if (s >= 0) c.refs.push({ sheet: s, r1: r.r1, c1: r.c1, r2: r.r2, c2: r.c2, single: r.type === "cell" });
    }
    names = names.map(F.canonical);
    c.volatile = names.some(function (n) { return F.VOLATILE[n]; });
    c.dynamic = names.some(function (n) { return DYNAMIC[n]; });
    return c;
  };
  W.prototype.indexRecord = function (c) {
    var self = this;
    c.refs.forEach(function (r) {
      if (r.single) (self.singleUsers[key(r.sheet, r.r1, r.c1)] = self.singleUsers[key(r.sheet, r.r1, r.c1)] || []).push(c);
      else (self.rangeUsers[r.sheet] = self.rangeUsers[r.sheet] || []).push({ r: r, c: c });
    });
  };
  // the formula records inside a reference
  W.prototype.formulasIn = function (r) {
    var cols = this.byCol[r.sheet], out = [];
    if (!cols) return out;
    if (r.single) { var one = this.records[key(r.sheet, r.r1, r.c1)]; return one ? [one] : out; }
    var cs = r.c2 - r.c1 + 1 > cols.keys.length ? cols.keys : null;
    var visit = function (col) {
      var list = cols[col];
      if (!list) return;
      for (var i = lowerBound(list, r.r1); i < list.length && list[i].row <= r.r2; i++) out.push(list[i]);
    };
    if (cs) cs.forEach(function (col) { if (col >= r.c1 && col <= r.c2) visit(col); });
    else for (var col = r.c1; col <= r.c2; col++) visit(col);
    return out;
  };
  // the formula records that read the cell (sheet, row, col)
  W.prototype.readers = function (sheet, row, col) {
    var out = (this.singleUsers[key(sheet, row, col)] || []).slice(), ranges = this.rangeUsers[sheet] || [];
    for (var i = 0; i < ranges.length; i++) {
      var r = ranges[i].r;
      if (row >= r.r1 && row <= r.r2 && col >= r.c1 && col <= r.c2) out.push(ranges[i].c);
    }
    return out;
  };
  W.prototype.build = function () {
    var self = this, all = [];
    this.records = {}; this.byCol = {}; this.singleUsers = {}; this.rangeUsers = {};
    for (var s = 0; s < this.sheets.length; s++) {
      var cells = this.sheets[s].cells, cols = this.byCol[s] = { keys: [] };
      for (var name in cells) {
        var cell = cells[name];
        if (!cell || typeof cell.f !== "string") continue;
        var at = F.parseCell(name);
        if (!at) continue;
        var c = this.record(s, at.row, at.col, cell.f);
        this.records[c.k] = c;
        all.push(c);
        if (!cols[at.col]) { cols[at.col] = []; cols.keys.push(at.col); }
        cols[at.col].push(c);
      }
      cols.keys.forEach(function (col) { cols[col].sort(function (a, b) { return a.row - b.row; }); });
    }
    all.forEach(function (c) {
      self.indexRecord(c);
      c.refs.forEach(function (r) { self.formulasIn(r).forEach(function (d) { c.deps.push(d); d.users.push(c); }); });
    });
    this.all = all;
  };

  // ----- computing ---------------------------------------------------------------------------------------------
  // `list` in dependency order (only edges inside the list count); what is left is in a cycle -> #CIRC!
  W.prototype.computeInOrder = function (list) {
    var inside = {}, waiting = {}, ready = [], done = 0, self = this;
    list.forEach(function (c) { inside[c.k] = true; waiting[c.k] = 0; });
    list.forEach(function (c) { c.deps.forEach(function (d) { if (inside[d.k]) waiting[c.k]++; }); });
    list.forEach(function (c) { if (!waiting[c.k]) ready.push(c); });
    while (ready.length) {
      var c = ready.pop();
      this.computeOne(c);
      done++;
      var users = c.users;
      for (var i = 0; i < users.length; i++) { var u = users[i]; if (inside[u.k] && --waiting[u.k] === 0) ready.push(u); }
    }
    if (done < list.length) list.forEach(function (c) { if (waiting[c.k] > 0) { self.unplace(c.k); self.values[c.k] = err("#CIRC!"); } });
  };
  W.prototype.computeOne = function (c) {
    this.current = c;
    this.unplace(c.k);
    var v = c.tree ? this.evaluate(c.tree, c.sheet) : err("#NAME?");
    this.current = null;
    if (F.isArray(v)) this.place(c, v); else this.values[c.k] = v;
  };
  // an array result: its top-left in the formula's cell, the rest in the cells right and below when they are empty
  W.prototype.place = function (c, m) {
    var rows = m.rows(), cols = m.cols(), cells = this.sheets[c.sheet].cells, r, col;
    for (r = 0; r < rows; r++) {
      for (col = 0; col < cols; col++) {
        if (!r && !col) continue;
        var k = key(c.sheet, c.row + r, c.col + col), there = cells[F.cellName(c.row + r, c.col + col)];
        if ((there && (there.f || (there.v !== undefined && there.v !== ""))) || (this.spill[k] && this.spill[k] !== c.k)) {
          this.values[c.k] = err("#SPILL!");
          return;
        }
      }
    }
    this.spills[c.k] = { sheet: c.sheet, r1: c.row, c1: c.col, r2: c.row + rows - 1, c2: c.col + cols - 1 };
    for (r = 0; r < rows; r++) {
      for (col = 0; col < cols; col++) {
        var cellKey = key(c.sheet, c.row + r, c.col + col), v = m.at(r, col);
        if (typeof v === "number" && !isFinite(v)) v = err("#NUM!");
        this.values[cellKey] = v === undefined ? null : v;
        if (r || col) this.spill[cellKey] = c.k;
      }
    }
    delete this.lastRows[c.sheet];
    delete this.lastCols[c.sheet];
  };
  W.prototype.unplace = function (anchor) {
    var sp = this.spills[anchor];
    if (!sp) return;
    for (var r = sp.r1; r <= sp.r2; r++) {
      for (var c = sp.c1; c <= sp.c2; c++) {
        var k = key(sp.sheet, r, c);
        if (k !== anchor && this.spill[k] === anchor) { delete this.spill[k]; delete this.values[k]; }
      }
    }
    delete this.spills[anchor];
    delete this.lastRows[sp.sheet];
    delete this.lastCols[sp.sheet];
  };
  // the formulas reading a spilled cell, or using OFFSET / INDIRECT, computed again until the arrays settle
  W.prototype.settle = function () {
    for (var pass = 0; pass < SPILL_PASSES; pass++) {
      var spills = this.spills, seeds = [], self = this;
      var anchors = Object.keys(spills);
      if (!anchors.length && !this.all.some(function (c) { return c.dynamic; })) return;
      this.all.forEach(function (c) {
        if (c.dynamic) { seeds.push(c); return; }
        for (var i = 0; i < c.refs.length; i++) {
          var r = c.refs[i];
          for (var j = 0; j < anchors.length; j++) {
            var sp = spills[anchors[j]];
            if (anchors[j] !== c.k && sp.sheet === r.sheet && r.r1 <= sp.r2 && r.r2 >= sp.r1 && r.c1 <= sp.c2 && r.c2 >= sp.c1) { seeds.push(c); return; }
          }
        }
      });
      if (!seeds.length) return;
      var before = JSON.stringify(spills), values = seeds.map(function (c) { return self.values[c.k]; });
      this.computeInOrder(this.closure(seeds));
      var same = JSON.stringify(this.spills) === before && seeds.every(function (c, i) { return sameValue(self.values[c.k], values[i]); });
      if (same) return;
    }
  };
  function sameValue(a, b) {
    if (isErr(a) || isErr(b)) return isErr(a) && isErr(b) && a.error === b.error;
    return a === b;
  }
  // the records and every record reading them, directly or through others
  W.prototype.closure = function (seeds) {
    var seen = {}, out = [], stack = seeds.slice();
    while (stack.length) {
      var c = stack.pop();
      if (seen[c.k]) continue;
      seen[c.k] = true;
      out.push(c);
      for (var i = 0; i < c.users.length; i++) if (!seen[c.users[i].k]) stack.push(c.users[i]);
    }
    return out;
  };
  W.prototype.recalc = function () {
    this.values = {}; this.spill = {}; this.spills = {}; this.lastRows = {}; this.lastCols = {};
    this.build();
    this.computeInOrder(this.all);
    this.settle();
    return this;
  };

  // ----- after an edit -----------------------------------------------------------------------------------------
  W.prototype.update = function (sheet, changed) {
    if (!this.records || changed.length > MAX_INCREMENTAL || Object.keys(this.spills).length) return this.recalc();
    var seeds = [], cells = this.sheets[sheet].cells;
    for (var i = 0; i < changed.length; i++) {
      var row = changed[i].row, col = changed[i].col, k = key(sheet, row, col), old = this.records[k];
      if (sheet in this.lastRows && row > this.lastRows[sheet]) this.lastRows[sheet] = row;   // a deleted cell: kept (only a bound)
      if (sheet in this.lastCols && col > this.lastCols[sheet]) this.lastCols[sheet] = col;
      var cell = cells[F.cellName(row, col)], formula = cell && typeof cell.f === "string" ? cell.f : null;
      if (old && old.f === formula) { seeds.push(old); continue; }
      if (old) this.drop(old);
      if (formula !== null) {
        var c = this.add(sheet, row, col, formula);
        if (c.dynamic) return this.recalc();
        seeds.push(c);
      } else delete this.values[k];
      this.readers(sheet, row, col).forEach(function (u) { seeds.push(u); });
    }
    this.all.forEach(function (c) { if (c.volatile) seeds.push(c); });
    var list = this.closure(seeds);
    if (list.some(function (c) { return c.dynamic; })) return this.recalc();
    this.computeInOrder(list);
    if (Object.keys(this.spills).length) this.settle();
    return this;
  };
  W.prototype.add = function (sheet, row, col, formula) {
    var self = this, c = this.record(sheet, row, col, formula), cols = this.byCol[sheet] = this.byCol[sheet] || { keys: [] };
    this.records[c.k] = c;
    this.all.push(c);
    if (!cols[col]) { cols[col] = []; cols.keys.push(col); }
    cols[col].splice(lowerBound(cols[col], row), 0, c);
    this.indexRecord(c);
    c.refs.forEach(function (r) { self.formulasIn(r).forEach(function (d) { c.deps.push(d); d.users.push(c); }); });
    this.readers(sheet, row, col).forEach(function (u) { if (u.deps.indexOf(c) < 0) { u.deps.push(c); c.users.push(u); } });
    return c;
  };
  W.prototype.drop = function (c) {
    var self = this;
    delete this.records[c.k];
    this.all.splice(this.all.indexOf(c), 1);
    var list = this.byCol[c.sheet][c.col];
    list.splice(list.indexOf(c), 1);
    c.refs.forEach(function (r) {
      if (r.single) {
        var users = self.singleUsers[key(r.sheet, r.r1, r.c1)];
        if (users) users.splice(users.indexOf(c), 1);
      } else {
        var ranges = self.rangeUsers[r.sheet];
        for (var i = ranges.length - 1; i >= 0; i--) if (ranges[i].c === c) ranges.splice(i, 1);
      }
    });
    c.deps.forEach(function (d) { var at = d.users.indexOf(c); if (at >= 0) d.users.splice(at, 1); });
    c.users.forEach(function (u) { var at = u.deps.indexOf(c); if (at >= 0) u.deps.splice(at, 1); });
    this.unplace(c.k);
    delete this.values[c.k];
  };
})(typeof window !== "undefined" ? window : globalThis);
