// The spreadsheet kind, the grid view: only the cells in sight are in the DOM (rows AND columns), so a sheet of
// 100,000 cells scrolls like a small one. CarlEgidSheetView(wrap, options) -> view; no state of its own besides
// what it draws (sheet.js owns the data).
//
// Layout: a canvas as large as the sheet scrolls in the wrap; three bands from the top (the column headers, the
// frozen rows, the body) and three columns in each (the row headers, the frozen columns, the rest), the frozen ones
// held by position: sticky (the browser keeps them in place while scrolling, no script per frame). Each of these
// regions draws the cells of its rows x columns in sight as absolutely placed boxes (one innerHTML per region),
// with grid lines, merged blocks, styles, conditional formats (sheet_format.js), check boxes, notes, the filter
// buttons and the selection. Hidden rows / columns have size 0; a row with wrapped text grows to fit it.
//   options: sheet(), book(), index(), selection(), rules() (compiled conditional formats), filtered() (the rows
//            the filter hides: {row: true}), checkbox(r, c) / listCell(r, c) (validation), onResize(col, width)
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Fmt = root.CarlEgidSheetFormat;
  var ROW_H = 26, HEAD_W = 46, HEAD_H = 26, DEFAULT_W = 104, MIN_W = 28, OVER_ROWS = 12, OVER_COLS = 4;
  var EXTRA_ROWS = 40, EXTRA_COLS = 6, MIN_ROWS = 60, MIN_COLS = 26, LINE_H = 17;
  var BORDER = { t: "inset 0 1.5px 0 0 var(--sh-border)", b: "inset 0 -1.5px 0 0 var(--sh-border)",
                 l: "inset 1.5px 0 0 0 var(--sh-border)", r: "inset -1.5px 0 0 0 var(--sh-border)" };

  function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
  // a fill takes the dark ink when that reads better on it than the light one (WCAG contrast, not a guess)
  function channel(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
  var INKS = {};
  function light(hex) {
    if (hex in INKS) return INKS[hex];
    var n = parseInt(String(hex).slice(1), 16);
    if (isNaN(n)) return true;
    var lum = 0.2126 * channel(n >> 16 & 255) + 0.7152 * channel(n >> 8 & 255) + 0.0722 * channel(n & 255);
    return (INKS[hex] = (lum + 0.05) / 0.0687 >= 0.9308 / (lum + 0.05));     // luminance #28251f 0.0187, #f4f1ea 0.8808
  }
  function el(tag, cls, parent) { var e = document.createElement(tag); e.className = cls; if (parent) parent.appendChild(e); return e; }
  function region(parent, cls) {
    var r = el("div", "rg " + cls, parent);
    r.layer = el("div", "ly", r);
    r.over = el("div", "ov", r);
    return r;
  }

  function View(wrap, options) {
    this.wrap = wrap;
    this.options = options;
    wrap.textContent = "";
    var c = this.canvas = el("div", "sheet-canvas", wrap);
    var head = this.headBand = el("div", "band head", c), top = this.topBand = el("div", "band top", c), body = this.bodyBand = el("div", "band body", c);
    this.corner = el("div", "corner", head);
    this.r = { hf: region(head, "frz-c"), hm: region(head, "main-c"), tr: region(top, "rh frz-c0"), tf: region(top, "frz-c"),
               tm: region(top, "main-c"), br: region(body, "rh frz-c0"), bf: region(body, "frz-c"), bm: region(body, "main-c") };
    this.charts = el("div", "chart-layer", this.r.bm);
    this.handle = el("div", "fill-handle");
    this.handle.title = root.CarlEgidOffice.t("Drag to fill down");
    this.guide = el("div", "col-guide", c);
    this.guide.hidden = true;
    this.fill = null;
    this.drawn = null;
    var self = this, pending = false;
    wrap.addEventListener("scroll", function () {
      if (pending) return;
      pending = true;
      requestAnimationFrame(function () { pending = false; self.drawWindow(false); });
    });
    this.measure = document.createElement("canvas").getContext("2d");
  }
  View.ROW_H = ROW_H;
  View.HEAD_W = HEAD_W;

  // ----- geometry ----------------------------------------------------------------------------------------------
  View.prototype.layout = function () {
    var sheet = this.options.sheet(), used = root.CarlEgidSheetOps.used(sheet);
    var spill = 0, book = this.options.book(), index = this.options.index();
    Object.keys(book.spills || {}).forEach(function (k) { var s = book.spills[k]; if (s.sheet === index && s.r2 + 1 > spill) spill = s.r2 + 1; });
    var rows = Math.max(MIN_ROWS, Math.max(used.rows, spill) + EXTRA_ROWS), cols = Math.max(MIN_COLS, used.cols + EXTRA_COLS);
    (sheet.charts || []).forEach(function (ch) { var p = F.parseCell(ch.at || "A1"); if (p) { rows = Math.max(rows, p.row + 20); cols = Math.max(cols, p.col + 8); } });
    this.dims = { rows: rows, cols: cols };
    var hiddenCols = {}, widths = sheet.colWidths || {};
    (sheet.hiddenCols || []).forEach(function (l) { hiddenCols[F.colIndex(l)] = true; });
    var lefts = this.lefts = new Float64Array(cols + 1);
    for (var c = 0; c < cols; c++) lefts[c + 1] = lefts[c] + (hiddenCols[c] ? 0 : widths[F.colName(c)] || DEFAULT_W);
    var merges = this.merges = {}, covered = this.covered = {};
    (sheet.merges || []).forEach(function (text) {
      var b = Fmt.box(text);
      if (!b) return;
      merges[b.r1 + ":" + b.c1] = b;
      for (var r = b.r1; r <= b.r2; r++) for (var cc = b.c1; cc <= b.c2; cc++) if (r !== b.r1 || cc !== b.c1) covered[r + ":" + cc] = b;
    });
    this.hiddenCols = hiddenCols;
    var heights = {}, filtered = this.options.filtered ? this.options.filtered() : {};
    this.autoHeights(sheet, heights);
    Object.keys(sheet.rowHeights || {}).forEach(function (n) { heights[+n - 1] = sheet.rowHeights[n]; });
    (sheet.hiddenRows || []).forEach(function (n) { heights[n - 1] = 0; });
    Object.keys(filtered).forEach(function (r) { heights[r] = 0; });
    var special = Object.keys(heights).map(Number).filter(function (r) { return r < rows && heights[r] !== ROW_H; }).sort(function (a, b) { return a - b; });
    var prefix = new Float64Array(special.length + 1);
    special.forEach(function (r, i) { prefix[i + 1] = prefix[i] + heights[r] - ROW_H; });
    this.special = special; this.prefix = prefix; this.heights = heights;
    this.fr = Math.min(sheet.freeze || 0, rows - 1);
    this.fc = Math.min(sheet.freezeCols || 0, cols - 1);
    this.frozenH = this.rowTop(this.fr);
    this.frozenW = lefts[this.fc];
    this.totalH = this.rowTop(rows);
    this.totalW = lefts[cols];
  };
  // rows whose wrapped text needs more than one line
  View.prototype.autoHeights = function (sheet, heights) {
    var ctx = this.measure, widths = sheet.colWidths || {};
    ctx.font = "13px system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
    for (var name in sheet.cells) {
      var cell = sheet.cells[name];
      if (!cell.wrap || cell.v === undefined || typeof cell.v !== "string") continue;
      var p = F.parseCell(name), m = this.merges[p.row + ":" + p.col], lines = 1, line = 0;
      var width = (m ? this.lefts[m.c2 + 1] - this.lefts[p.col] : this.lefts[p.col + 1] - this.lefts[p.col] || widths[F.colName(p.col)] || DEFAULT_W) - 12;
      String(cell.v).split(/\n/).forEach(function (para, i) {
        if (i) { lines++; line = 0; }
        para.split(/(\s+)/).forEach(function (word) {
          var w = ctx.measureText(word).width;
          if (line + w > width && line > 0 && word.trim()) { lines++; line = w; } else line += w;
        });
      });
      var h = Math.min(400, Math.max(ROW_H, lines * LINE_H + 9));
      if (h > (heights[p.row] || ROW_H)) heights[p.row] = h;
    }
  };
  function upper(list, row) { var lo = 0, hi = list.length; while (lo < hi) { var m = (lo + hi) >> 1; if (list[m] < row) lo = m + 1; else hi = m; } return lo; }
  View.prototype.rowTop = function (r) { return r * ROW_H + this.prefix[upper(this.special, r)]; };
  View.prototype.rowHeight = function (r) { return r in this.heights ? this.heights[r] : ROW_H; };
  View.prototype.rowAt = function (y) {                // the row at sheet y (binary search over rowTop)
    var lo = 0, hi = this.dims.rows - 1;
    while (lo < hi) { var m = (lo + hi + 1) >> 1; if (this.rowTop(m) <= y) lo = m; else hi = m - 1; }
    while (lo < this.dims.rows - 1 && this.rowHeight(lo) === 0) lo++;
    return lo;
  };
  View.prototype.colAt = function (x) {
    var lefts = this.lefts, lo = 0, hi = this.dims.cols - 1;
    while (lo < hi) { var m = (lo + hi + 1) >> 1; if (lefts[m] <= x) lo = m; else hi = m - 1; }
    while (lo < this.dims.cols - 1 && this.hiddenCols[lo]) lo++;
    return lo;
  };
  View.prototype.width = function (c) { return this.lefts[c + 1] - this.lefts[c]; };

  // ----- drawing -----------------------------------------------------------------------------------------------
  View.prototype.draw = function () {
    this.layout();
    var W = this.totalW, H = this.totalH, fw = this.frozenW, fh = this.frozenH, r = this.r;
    this.canvas.style.width = HEAD_W + W + "px";
    this.canvas.style.height = HEAD_H + H + "px";
    this.headBand.style.width = this.topBand.style.width = this.bodyBand.style.width = HEAD_W + W + "px";
    this.topBand.style.height = fh + "px";
    this.topBand.hidden = !fh;
    this.bodyBand.style.height = H - fh + "px";
    this.corner.style.cssText = "width:" + HEAD_W + "px";
    [r.hf, r.tf, r.bf].forEach(function (x) { x.style.width = fw + "px"; x.hidden = !fw; });
    [r.hm, r.tm, r.bm].forEach(function (x) { x.style.width = W - fw + "px"; });
    [r.tr, r.br].forEach(function (x) { x.style.width = HEAD_W + "px"; });
    r.tr.style.height = r.tf.style.height = r.tm.style.height = fh + "px";
    r.br.style.height = r.bf.style.height = r.bm.style.height = H - fh + "px";
    r.hf.style.left = HEAD_W + "px";
    this.drawn = null;
    this.drawWindow(true);
  };
  // the rows / columns in sight (with some more around them); redrawn when the scroll leaves them, or with force
  View.prototype.drawWindow = function (force) {
    if (!this.dims) return;
    var w = this.wrap, sx = w.scrollLeft, sy = w.scrollTop, cw = w.clientWidth || 1200, ch = w.clientHeight || 800;
    var c0 = Math.max(this.fc, this.colAt(sx + this.frozenW)), c1 = this.colAt(sx + cw - HEAD_W);
    var r0 = Math.max(this.fr, this.rowAt(sy + this.frozenH)), r1 = this.rowAt(sy + ch - HEAD_H);
    var d = this.drawn;
    if (!force && d && c0 >= d.c0 && c1 <= d.c1 && r0 >= d.r0 && r1 <= d.r1) return;
    d = this.drawn = { r0: Math.max(this.fr, r0 - OVER_ROWS), r1: Math.min(this.dims.rows - 1, r1 + OVER_ROWS),
                       c0: Math.max(this.fc, c0 - OVER_COLS), c1: Math.min(this.dims.cols - 1, c1 + OVER_COLS) };
    this.styles = this.options.rules ? this.options.rules() : null;
    var fr = this.fr, fc = this.fc, r = this.r;
    this.cells(r.bm, d.r0, d.r1, d.c0, d.c1, false, false);
    if (fc) this.cells(r.bf, d.r0, d.r1, 0, fc - 1, false, true);
    if (fr) this.cells(r.tm, 0, fr - 1, d.c0, d.c1, true, false);
    if (fr && fc) this.cells(r.tf, 0, fr - 1, 0, fc - 1, true, true);
    this.heads();
    this.mark();
  };
  View.prototype.heads = function () {
    var d = this.drawn, s = this.selBox(), fr = this.fr, fc = this.fc;
    this.colHeads(this.r.hm, d.c0, d.c1, false, s);
    if (fc) this.colHeads(this.r.hf, 0, fc - 1, true, s);
    this.rowHeads(this.r.br, d.r0, d.r1, false, s);
    if (fr) this.rowHeads(this.r.tr, 0, fr - 1, true, s);
  };
  View.prototype.colHeads = function (rg, c0, c1, frozen, s) {
    var html = "", base = frozen ? 0 : this.frozenW, hidden = this.hiddenCols;
    for (var c = c0; c <= c1; c++) {
      var w = this.width(c), x = this.lefts[c] - base;
      if (hidden[c - 1] && w) html += '<i class="hid-mark v" data-unhide-col="' + (c - 1) + '" style="left:' + (x - 3) + 'px"></i>';
      if (!w) continue;
      html += '<div class="ch' + (s && c >= s.c1 && c <= s.c2 ? " on" : "") + '" data-c="' + c + '" style="left:' + x + "px;width:" + w + 'px">'
        + F.colName(c) + '<span class="col-grip" data-grip="' + c + '"></span></div>';
    }
    rg.layer.innerHTML = html;
  };
  View.prototype.rowHeads = function (rg, r0, r1, frozen, s) {
    var html = "", base = frozen ? 0 : this.frozenH;
    for (var r = r0; r <= r1; r++) {
      var h = this.rowHeight(r), y = this.rowTop(r) - base;
      if (r > 0 && this.rowHeight(r - 1) === 0 && h && !this.options.filtered()[r - 1]) html += '<i class="hid-mark h" data-unhide-row="' + (r - 1) + '" style="top:' + (y - 3) + 'px"></i>';
      if (!h) continue;
      html += '<div class="rh-c' + (s && r >= s.r1 && r <= s.r2 ? " on" : "") + '" data-r="' + r + '" style="top:' + y + "px;height:" + h + 'px">' + (r + 1) + "</div>";
    }
    rg.layer.innerHTML = html;
  };
  // the cells of rows r0..r1 x columns c0..c1 into a region (frozenRows / frozenCols: which origin it has)
  View.prototype.cells = function (rg, r0, r1, c0, c1, frozenRows, frozenCols) {
    var sheet = this.options.sheet(), book = this.options.book(), index = this.options.index(), styles = this.styles;
    var bx = frozenCols ? 0 : this.frozenW, by = frozenRows ? 0 : this.frozenH, html = [], lefts = this.lefts, o = this.options;
    var fb = sheet.filter && Fmt.box(sheet.filter.range);
    var yTop = this.rowTop(r0) - by, yEnd = this.rowTop(r1 + 1) - by, xLeft = lefts[c0] - bx, xEnd = lefts[c1 + 1] - bx;
    for (var c = c0; c <= c1; c++) if (this.width(c)) html.push('<i class="vl" style="left:' + (lefts[c + 1] - bx - 1) + "px;top:" + yTop + "px;height:" + (yEnd - yTop) + 'px"></i>');
    for (var r = r0; r <= r1; r++) {
      var h = this.rowHeight(r);
      if (!h) continue;
      var y = this.rowTop(r) - by;
      html.push('<i class="hl" style="top:' + (y + h - 1) + "px;left:" + xLeft + "px;width:" + (xEnd - xLeft) + 'px"></i>');
      for (c = c0; c <= c1; c++) {
        var w = this.width(c), key = r + ":" + c;
        if (!w || this.covered[key]) continue;
        var cell = sheet.cells[F.cellName(r, c)], merge = this.merges[key], value;
        if (cell) value = cell.f ? book.cellValue(index, r, c) : (cell.v === undefined ? null : cell.v);
        else {
          value = book.cellValue(index, r, c);
          if (value === null) { if (!o.checkbox || !o.checkbox(r, c)) continue; }
          var owner = book.spill[F.Workbook.key(index, r, c)];     // a spilled value takes its formula's format
          if (owner) { var ap = owner.split(":"), anchor = sheet.cells[F.cellName(+ap[1], +ap[2])]; if (anchor) cell = { fmt: anchor.fmt, dec: anchor.dec }; }
        }
        var cw = w, chh = h;
        if (merge) { cw = lefts[merge.c2 + 1] - lefts[c]; chh = this.rowTop(merge.r2 + 1) - this.rowTop(r); }
        if (fb && r === fb.r1 && c >= fb.c1 && c <= fb.c2) cell = Object.assign({ fh: true }, cell || {});
        html.push(this.cellHtml(lefts[c] - bx, y, cw, chh, cell || {}, value, styles ? styles.style(r, c, value) : null, o.checkbox && o.checkbox(r, c), !sheet.cells[F.cellName(r, c)]));
      }
    }
    // merged blocks starting above / left of the drawn window
    var self = this;
    Object.keys(this.merges).forEach(function (k) {
      var b = self.merges[k];
      if ((b.r1 >= r0 && b.c1 >= c0) || b.r2 < r0 || b.r1 > r1 || b.c2 < c0 || b.c1 > c1) return;
      var cell = sheet.cells[F.cellName(b.r1, b.c1)] || {}, value = cell.f ? book.cellValue(index, b.r1, b.c1) : (cell.v === undefined ? null : cell.v);
      html.push(self.cellHtml(lefts[b.c1] - bx, self.rowTop(b.r1) - by, lefts[b.c2 + 1] - lefts[b.c1], self.rowTop(b.r2 + 1) - self.rowTop(b.r1), cell, value, null, false, false));
    });
    var filter = this.filterHeads(sheet, r0, r1, c0, c1, bx, by);
    rg.layer.innerHTML = html.join("") + filter;
  };
  View.prototype.cellHtml = function (x, y, w, h, cell, value, cf, checkbox, spilled) {
    var cls = "c", style = "left:" + x + "px;top:" + y + "px;width:" + (w - 1) + "px;height:" + (h - 1) + "px", text;
    if (F.isErr(value)) cls += " err";
    else if (typeof value === "number" || typeof value === "boolean") cls += " num";
    if (cell.b || (cf && cf.b)) cls += " b";
    if (cell.i) cls += " i";
    if (cell.u) cls += " u";
    if (cell.wrap) cls += " wrap";
    if (cell.note) cls += " note";
    if (cell.fh) cls += " fhead";
    if (spilled) cls += " spill";
    if (cell.align) style += ";text-align:" + cell.align + (cell.align === "center" ? ";justify-content:center" : "");
    var color = cf && cf.color || cell.c, fill = cf && cf.fill || cell.bg;
    if (fill && !color) color = light(fill) ? "#28251f" : "#f4f1ea";       // readable on its fill in both themes
    if (color) style += ";color:" + color;
    if (fill) style += ";background:" + fill;
    if (cell.bd) style += ";box-shadow:" + cell.bd.split("").map(function (s) { return BORDER[s]; }).join(",");
    if (checkbox) {
      var on = value === true || (typeof value === "string" && /^(true|vero)$/i.test(value));
      return '<div class="' + cls + ' chk-cell" style="' + style + '"><span class="chk' + (on ? " on" : "") + '"></span></div>';
    }
    text = esc(Fmt.display(value, cell));
    var bar = cf && cf.bar ? '<i class="bar" style="width:' + Math.round(cf.bar[0] * 100) + "%;background:" + cf.bar[1] + '"></i>' : "";
    var title = cell.f ? ' title="' + esc(cell.f) + '"' : "";
    return '<div class="' + cls + '" style="' + style + '"' + title + ">" + bar + "<span>" + text + "</span></div>";
  };
  // the ▾ buttons of the filter's header row
  View.prototype.filterHeads = function (sheet, r0, r1, c0, c1, bx, by) {
    var f = sheet.filter, b = f && Fmt.box(f.range);
    if (!b || b.r1 < r0 || b.r1 > r1) return "";
    var html = "", y = this.rowTop(b.r1) - by, h = this.rowHeight(b.r1);
    for (var c = Math.max(b.c1, c0); c <= Math.min(b.c2, c1); c++) {
      if (!this.width(c)) continue;
      var on = f.hide && f.hide[F.colName(c)] && f.hide[F.colName(c)].length;
      html += '<button type="button" class="flt' + (on ? " on" : "") + '" data-filter-col="' + c + '" style="left:'
        + (this.lefts[c + 1] - bx - 22) + "px;top:" + (y + (h - 20) / 2) + 'px" aria-label="Filter" tabindex="-1"></button>';
    }
    return html;
  };

  // ----- where things are --------------------------------------------------------------------------------------
  View.prototype.headHeight = function () { return HEAD_H; };
  // (left, top, width, height) of a block of cells in the canvas' coordinates as seen now (frozen ones follow the scroll)
  View.prototype.rect = function (r1, c1, r2, c2) {
    var w = this.wrap, left = HEAD_W + this.lefts[c1] + (c1 < this.fc ? w.scrollLeft : 0);
    var top = HEAD_H + this.rowTop(r1) + (r1 < this.fr ? w.scrollTop : 0);
    var m = this.merges[r2 + ":" + c2];
    if (m) { r2 = m.r2; c2 = m.c2; }
    return { left: left, top: top, width: this.lefts[c2 + 1] - this.lefts[c1], height: this.rowTop(r2 + 1) - this.rowTop(r1) };
  };
  View.prototype.cellAt = function (clientX, clientY) {
    var b = this.wrap.getBoundingClientRect(), vx = clientX - b.left, vy = clientY - b.top;
    var x = vx - HEAD_W < this.frozenW ? vx - HEAD_W : this.wrap.scrollLeft + vx - HEAD_W;
    var y = vy - HEAD_H < this.frozenH ? vy - HEAD_H : this.wrap.scrollTop + vy - HEAD_H;
    var row = this.rowAt(Math.max(0, y)), col = this.colAt(Math.max(0, x)), cover = this.covered[row + ":" + col];
    if (cover) { row = cover.r1; col = cover.c1; }
    return { row: row, col: col, rowHead: vx < HEAD_W, colHead: vy < HEAD_H };
  };
  View.prototype.reveal = function (r, c) {
    var w = this.wrap;
    if (c >= this.fc) {
      var left = this.lefts[c], right = this.lefts[c + 1], viewW = w.clientWidth - HEAD_W;
      if (left - this.frozenW < w.scrollLeft) w.scrollLeft = left - this.frozenW;
      else if (right > w.scrollLeft + viewW) w.scrollLeft = right - viewW;
    }
    if (r >= this.fr) {
      var top = this.rowTop(r), bottom = this.rowTop(r + 1), viewH = w.clientHeight - HEAD_H;
      if (top - this.frozenH < w.scrollTop) w.scrollTop = top - this.frozenH;
      else if (bottom > w.scrollTop + viewH) w.scrollTop = bottom - viewH;
    }
  };

  // ----- selection, fill and resizing --------------------------------------------------------------------------
  View.prototype.selBox = function () {
    var s = this.options.selection();
    if (!s) return null;
    return { r1: Math.min(s.r1, s.r2), r2: Math.max(s.r1, s.r2), c1: Math.min(s.c1, s.c2), c2: Math.max(s.c1, s.c2) };
  };
  // a box over rows r1..r2 x cols c1..c2 in each region it touches (cls: "sel-box" or "fill-box")
  View.prototype.boxes = function (b, cls) {
    var self = this, regions = [[this.r.tf, true, true], [this.r.tm, true, false], [this.r.bf, false, true], [this.r.bm, false, false]];
    regions.forEach(function (item) {
      var rg = item[0], fr = item[1], fc = item[2], old = rg.over.querySelector("." + cls);
      if (old) old.remove();
      if (!b) return;
      var rLo = fr ? 0 : self.fr, rHi = fr ? self.fr - 1 : self.dims.rows - 1, cLo = fc ? 0 : self.fc, cHi = fc ? self.fc - 1 : self.dims.cols - 1;
      var a1 = Math.max(b.r1, rLo), a2 = Math.min(b.r2, rHi), d1 = Math.max(b.c1, cLo), d2 = Math.min(b.c2, cHi);
      if (a1 > a2 || d1 > d2) return;
      var bx = fc ? 0 : self.frozenW, by = fr ? 0 : self.frozenH, x = self.lefts[d1] - bx, y = self.rowTop(a1) - by;
      var e = el("div", cls, rg.over);
      e.style.cssText = "left:" + (x - 1) + "px;top:" + (y - 1) + "px;width:" + (self.lefts[d2 + 1] - self.lefts[d1] + 1) + "px;height:" + (self.rowTop(a2 + 1) - self.rowTop(a1) + 1) + "px";
      if (cls === "sel-box" && a2 === b.r2 && d2 === b.c2) {
        rg.over.appendChild(self.handle);
        self.handle.style.left = (self.lefts[d2 + 1] - bx - 4) + "px";
        self.handle.style.top = (self.rowTop(a2 + 1) - by - 4) + "px";
      }
    });
  };
  View.prototype.mark = function () {
    var b = this.selBox();
    if (!b || !this.dims) return;
    var m = this.merges[b.r1 + ":" + b.c1];
    if (m && b.r2 <= m.r2 && b.c2 <= m.c2) b = { r1: m.r1, c1: m.c1, r2: m.r2, c2: m.c2 };
    this.boxes(b, "sel-box");
    this.r.hm.layer.querySelectorAll(".ch").forEach(function (th) { var c = +th.getAttribute("data-c"); th.classList.toggle("on", c >= b.c1 && c <= b.c2); });
    this.r.hf.layer.querySelectorAll(".ch").forEach(function (th) { var c = +th.getAttribute("data-c"); th.classList.toggle("on", c >= b.c1 && c <= b.c2); });
    [this.r.br, this.r.tr].forEach(function (rg) {
      rg.layer.querySelectorAll(".rh-c").forEach(function (th) { var r = +th.getAttribute("data-r"); th.classList.toggle("on", r >= b.r1 && r <= b.r2); });
    });
  };
  View.prototype.drawRows = function () { this.drawWindow(true); };
  View.prototype.showFill = function (r1, c1, r2, c2) { this.boxes(r1 === null ? null : { r1: r1, c1: c1, r2: r2, c2: c2 }, "fill-box"); };
  View.prototype.startResize = function (col, clientX) {
    var self = this, start = clientX, width = this.width(col) || DEFAULT_W, guide = this.guide;
    guide.hidden = false;
    var x0 = HEAD_W + this.lefts[col] + (col < this.fc ? this.wrap.scrollLeft : 0);
    guide.style.cssText = "left:" + (x0 + width) + "px;top:" + this.wrap.scrollTop + "px;height:" + this.wrap.clientHeight + "px";
    function move(event) {
      self.pendingWidth = Math.max(MIN_W, Math.min(1200, width + event.clientX - start));
      guide.style.left = x0 + self.pendingWidth + "px";
    }
    function up() {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      guide.hidden = true;
      if (self.pendingWidth) self.options.onResize(col, Math.round(self.pendingWidth));
      self.pendingWidth = 0;
    }
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", up);
  };
  // where a chart anchored at a cell sits in the chart layer (the body's scrolling region)
  View.prototype.anchor = function (r, c) { return { x: Math.max(0, this.lefts[c] - this.frozenW), y: Math.max(0, this.rowTop(r) - this.frozenH) }; };
  View.prototype.cellFromLayer = function (x, y) { return { row: this.rowAt(y + this.frozenH), col: this.colAt(x + this.frozenW) }; };

  root.CarlEgidSheetView = View;
})(window);
