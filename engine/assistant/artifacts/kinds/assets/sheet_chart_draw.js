// The spreadsheet kind, drawing a chart (sheet_chart.js places, moves and edits them): a range drawn as columns
// (type "bar"), horizontal bars ("barh"), a line, a pie, an area or a scatter in CarlEgid's own inline SVG (the
// dashboard kind's style: series colours --s1..--s8 in order, rounded bar ends, a 2px surface gap between fills, a
// recessive grid, one value axis), every colour a theme variable so it follows the light and dark themes.
// The first row of the range names the series (when it holds text), the first column holds the categories (the x
// values of a scatter); chart.series ["C", ...] draws those columns only.
//   CarlEgidSheetChart.svg(chart, book, index, w, h)   the SVG text
//   CarlEgidSheetChart.table(chart, book, index)       {labels, raw, series: [{name, col, values}], named, header}
//   CarlEgidSheetChart.autoTitle(chart, book, index, and)   "North and South", "South · Month"... from the headers
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Fmt = root.CarlEgidSheetFormat;
  var SERIES = 8, PAD = { l: 48, r: 14, t: 14, b: 34 }, MINI = { l: 6, r: 6, t: 6, b: 6 }, CHAR = 6.1, MAX_POINTS = 500;

  function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
  function short(s, n) { s = String(s); return s.length > n ? s.slice(0, n - 1) + "…" : s; }
  function fmt(v) {
    var a = Math.abs(v);
    if (a >= 1e9) return +(v / 1e9).toPrecision(3) + "G";
    if (a >= 1e6) return +(v / 1e6).toPrecision(3) + "M";
    if (a >= 1e3) return +(v / 1e3).toPrecision(3) + "k";
    return String(+v.toPrecision(4));
  }
  function ticks(lo, hi) {
    if (lo === hi) { if (lo) { lo -= 1; hi += 1; } else { lo = 0; hi = 1; } }
    var step = (hi - lo) / 5, p = Math.pow(10, Math.floor(Math.log10(step)));
    step = [1, 2, 2.5, 5, 10].map(function (f) { return f * p; }).filter(function (s) { return s >= step; })[0];
    var out = [], v = Math.floor(lo / step) * step;
    while (v <= hi + step * 1e-9) { out.push(+v.toFixed(10)); v += step; }
    if (out[out.length - 1] < hi) out.push(+(v).toFixed(10));
    return out;
  }
  function color(i) { return "var(--s" + (i % SERIES + 1) + ")"; }
  // {labels, raw, series: [{name, col, values}], named, header} of a chart's range
  function table(chart, book, index) {
    var b = Fmt.box(chart.range);
    if (!b) return null;
    var at = function (r, c) { var v = book.cellValue(index, r, c); return F.isErr(v) ? null : v; };
    var header = false;
    for (var c = b.c1 + 1; c <= b.c2; c++) if (typeof at(b.r1, c) === "string") header = true;
    if (b.c1 === b.c2 && typeof at(b.r1, b.c1) === "string") header = true;
    var first = header ? b.r1 + 1 : b.r1, last = Math.min(b.r2, first + MAX_POINTS), labels = [], series = [];
    for (var r = first; r <= last; r++) labels.push(at(r, b.c1));
    var only = Array.isArray(chart.series) && chart.series.length ? chart.series : null;   // [] / none: every column
    for (c = b.c1 + 1; c <= b.c2 && series.length < 24; c++) {
      if (only && only.indexOf(F.colName(c)) < 0) continue;
      var values = [];
      for (r = first; r <= last; r++) { var v = at(r, c); values.push(typeof v === "number" ? v : null); }
      series.push({ name: header ? F.toText(at(b.r1, c)) : F.colName(c), col: F.colName(c), values: values });
    }
    if (b.c1 === b.c2) series.push({ name: header ? F.toText(at(b.r1, b.c1)) : "", col: F.colName(b.c1),
                                     values: labels.map(function (v) { return typeof v === "number" ? v : null; }) });
    return { labels: labels.map(function (v, i) { return v === null ? "" : b.c1 === b.c2 ? String(i + 1) : F.toText(v); }),
             raw: labels, series: series, named: header, header: header ? F.toText(at(b.r1, b.c1)) : "" };
  }
  // a title from the headers, as Google Sheets writes one: "North and South", "North, South and West", "Sales · Month"
  // (one series over named categories; a pie: the series only); "" without headers. and: the word, translated
  function autoTitle(chart, book, index, and) {
    var d = table(chart, book, index);
    if (!d || !d.series.length || !d.named) return "";
    var names = d.series.map(function (s) { return s.name; }).filter(Boolean), joiner = " " + (and || "and") + " ";
    if (!names.length) return "";
    if (names.length === 1) return d.header && chart.type !== "pie" ? names[0] + " · " + d.header : names[0];
    return names.length > 3 ? names.slice(0, 3).join(", ") + "…" : names.slice(0, -1).join(", ") + joiner + names[names.length - 1];
  }
  // the legend's entries placed left to right, a new line when the next one would not fit (3 lines at most)
  function legendLayout(names, w) {
    var x = PAD.l, row = 0, items = [];
    names.forEach(function (name, i) {
      var text = short(name, 18), width = 24 + text.length * 6.5;
      if (x + width > w - 6 && x > PAD.l) { row++; x = PAD.l; }
      if (row < 3) items.push([text, x, row, i]);
      x += width;
    });
    return { items: items, rows: items.length ? items[items.length - 1][2] + 1 : 0 };
  }
  function legend(layout, h) {
    var out = '<g class="lg">';
    layout.items.forEach(function (item) {
      var y = h - 8 - (layout.rows - 1 - item[2]) * 16;
      out += '<rect x="' + item[1] + '" y="' + (y - 9) + '" width="10" height="10" rx="3" style="fill:' + color(item[3]) + '"/>'
        + '<text x="' + (item[1] + 14) + '" y="' + y + '" font-size="11">' + esc(item[0]) + "</text>";
    });
    return out + "</g>";
  }
  // a pie's slices: [label, value] of the positive values, the ninth and later folded into "Other"
  function slices(d) {
    var items = [];
    d.series[0].values.forEach(function (v, i) { if (v !== null && v > 0) items.push([d.labels[i], v]); });
    if (items.length > SERIES) { var rest = items.slice(SERIES - 1).reduce(function (s, x) { return s + x[1]; }, 0); items = items.slice(0, SERIES - 1).concat([["Other", rest]]); }
    return items;
  }
  // a bar from the base (b0) to the value (b1) along its axis, its value end rounded; across: [from, size]
  function barPath(horizontal, from, size, b0, b1) {
    var rad = Math.min(4, size / 2, Math.abs(b1 - b0)), grow = b1 > b0 ? 1 : -1, edge = b1 - grow * rad;
    var f = function (v) { return v.toFixed(1); };
    if (horizontal) {
      var sw = grow > 0 ? 1 : 0;
      return "M" + f(b0) + "," + f(from) + "H" + f(edge) + "A" + rad + "," + rad + " 0 0 " + sw + " " + f(b1) + "," + f(from + rad)
        + "V" + f(from + size - rad) + "A" + rad + "," + rad + " 0 0 " + sw + " " + f(edge) + "," + f(from + size) + "H" + f(b0) + "Z";
    }
    var up = grow < 0 ? 1 : 0;
    return "M" + f(from) + "," + f(b0) + "V" + f(edge) + "A" + rad + "," + rad + " 0 0 " + up + " " + f(from + rad) + "," + f(b1)
      + "H" + f(from + size - rad) + "A" + rad + "," + rad + " 0 0 " + up + " " + f(from + size) + "," + f(edge) + "V" + f(b0) + "Z";
  }
  // every k-th label, k as small as lets the labels' text fit in its room
  function every(labels, room, cap) {
    var widest = labels.reduce(function (m, s) { return Math.max(m, Math.min(cap, String(s).length)); }, 1) * CHAR + 8;
    return Math.max(1, Math.ceil(widest / Math.max(room, 1)));
  }
  // mini: a thumbnail (the chart type picker): no title, labels or legend, small margins
  function svg(chart, book, index, w, h, mini) {
    w = w || chart.w || 480; h = h || chart.h || 300;
    var P = mini ? MINI : PAD, d = table(chart, book, index), out = [], top = P.t + (chart.title && !mini ? 22 : 0);
    if (chart.title && !mini) out.push('<text class="ttl" x="' + (w / 2) + '" y="20" text-anchor="middle" font-size="13">' + esc(short(chart.title, 60)) + "</text>");
    if (!d || !d.series.length || !d.labels.length) return wrapSvg(w, h, out.join(""));
    var type = chart.type, many = d.series.length > 1, pieces = type === "pie" ? slices(d) : null, names = [];
    if (pieces) {                                    // each slice's share in the legend (the theme's ink, not on a slice)
      var sum = pieces.reduce(function (a, x) { return a + x[1]; }, 0);
      names = pieces.map(function (x) { return x[0] + " " + Math.round(x[1] / (sum || 1) * 100) + "%"; });
    } else if (many) names = d.series.map(function (s) { return s.name; });
    var lg = legendLayout(mini ? [] : names, w), bottom = h - P.b - (lg.rows ? lg.rows * 16 + 2 : 0);
    if (pieces) return wrapSvg(w, h, out.join("") + pie(pieces, w, top, bottom) + legend(lg, h), mini);
    var bars = type === "bar" || type === "barh", horizontal = type === "barh";
    var stacked = chart.stacked && (bars || type === "area"), all = [];
    if (stacked) d.labels.forEach(function (_, i) {
      var pos = 0, neg = 0;
      d.series.forEach(function (s) { var v = s.values[i] || 0; if (v >= 0) pos += v; else neg += v; });
      all.push(pos, neg);
    });
    else d.series.forEach(function (s) { s.values.forEach(function (v) { if (v !== null) all.push(v); }); });
    var lo = Math.min.apply(null, all.concat(bars || type === "area" ? [0] : [])), hi = Math.max.apply(null, all.concat(bars ? [0] : []));
    if (!all.length) { lo = 0; hi = 1; }
    var tk = ticks(lo, hi), n = d.labels.length, span = (tk[tk.length - 1] - tk[0]) || 1;
    var widest = d.labels.reduce(function (m, s) { return Math.max(m, Math.min(16, String(s).length)); }, 1);
    var left = mini ? P.l : horizontal ? Math.round(Math.min(w * 0.32, Math.max(PAD.l, widest * CHAR + 14))) : PAD.l;
    var plot = w - left - P.r;
    // the value axis: y (up) for columns, lines and areas, x (right) for horizontal bars
    var val = horizontal ? function (v) { return left + (v - tk[0]) / span * plot; } : function (v) { return bottom - (v - tk[0]) / span * (bottom - top); };
    var base = val(tk[0] <= 0 && tk[tk.length - 1] >= 0 ? 0 : tk[0]), x, xs = null;
    tk.forEach(function (v) {
      var p = val(v).toFixed(1);
      out.push(horizontal
        ? '<line x1="' + p + '" x2="' + p + '" y1="' + top + '" y2="' + bottom + '" style="stroke:var(--grid);stroke-width:1"/>'
          + '<text x="' + p + '" y="' + (bottom + 16) + '" text-anchor="middle" font-size="10.5">' + esc(fmt(v)) + "</text>"
        : '<line x1="' + left + '" x2="' + (w - P.r) + '" y1="' + p + '" y2="' + p + '" style="stroke:var(--grid);stroke-width:1"/>'
          + '<text x="' + (left - 6) + '" y="' + (+p + 4).toFixed(1) + '" text-anchor="end" font-size="10.5">' + esc(fmt(v)) + "</text>");
    });
    if (type === "scatter") {
      xs = d.raw.map(function (v) { return typeof v === "number" ? v : null; });
      if (!xs.some(function (v) { return v !== null; })) xs = d.raw.map(function (_, i) { return i + 1; });   // text: 1, 2, 3...
      var xv = xs.filter(function (v) { return v !== null; }), xt = ticks(Math.min.apply(null, xv.length ? xv : [0]), Math.max.apply(null, xv.length ? xv : [1]));
      x = function (v) { return left + (v - xt[0]) / ((xt[xt.length - 1] - xt[0]) || 1) * plot; };
      xt.forEach(function (v) { out.push('<text x="' + x(v).toFixed(1) + '" y="' + (bottom + 16) + '" text-anchor="middle" font-size="10.5">' + esc(fmt(v)) + "</text>"); });
    } else if (horizontal) {
      var bandH = (bottom - top) / Math.max(n, 1), skipH = Math.max(1, Math.ceil(13 / bandH));
      x = function (i) { return top + bandH * (i + 0.5); };
      d.labels.forEach(function (label, i) {
        if (i % skipH) return;
        out.push('<text x="' + (left - 6) + '" y="' + (x(i) + 4).toFixed(1) + '" text-anchor="end" font-size="10.5"><title>' + esc(label) + "</title>" + esc(short(label, 16)) + "</text>");
      });
    } else {
      var band = plot / Math.max(n, 1), step = bars ? every(d.labels, band, 14) : every(d.labels, n > 1 ? plot / (n - 1) : plot, 14);
      x = bars ? function (i) { return left + band * (i + 0.5); } : function (i) { return left + (n > 1 ? plot * i / (n - 1) : plot / 2); };
      d.labels.forEach(function (label, i) {
        if (i % step) return;
        out.push('<text x="' + x(i).toFixed(1) + '" y="' + (bottom + 16) + '" text-anchor="middle" font-size="10.5"><title>' + esc(label) + "</title>" + esc(short(label, 14)) + "</text>");
      });
    }
    var stack = d.labels.map(function () { return [0, 0]; });
    d.series.forEach(function (s, si) {
      var paint = color(si);
      if (bars) {
        var room = (horizontal ? bottom - top : plot) / Math.max(n, 1), inner = room * 0.78;
        var gap = mini ? 0.5 : 2, size = stacked ? inner : Math.max(inner / d.series.length - gap, 1);
        s.values.forEach(function (v, i) {
          if (v === null) return;
          var from = 0, to = v, start = x(i) - inner / 2 + (stacked ? 0 : si * (size + gap));
          if (stacked) { var k = v >= 0 ? 0 : 1; from = stack[i][k]; to = from + v; stack[i][k] = to; }
          out.push('<path d="' + barPath(horizontal, start, size, val(from), val(to)) + '" style="fill:' + paint + ";stroke:var(--surface);stroke-width:"
            + (stacked ? 1.5 : 0) + '"><title>' + esc(s.name + " · " + d.labels[i] + ": " + fmt(v)) + "</title></path>");
        });
        return;
      }
      var pts = [];
      s.values.forEach(function (v, i) {
        if (v === null || (xs && xs[i] === null)) return;
        var level = v;
        if (stacked) { level = stack[i][0] + v; stack[i][1] = stack[i][0]; stack[i][0] = level; }
        pts.push([xs ? x(xs[i]) : x(i), val(level), i, v, stacked ? val(stack[i][1]) : base]);
      });
      if (!pts.length) return;
      var line = "M" + pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join("L");
      if (type === "area") {
        var back = pts.slice().reverse().map(function (p) { return p[0].toFixed(1) + "," + p[4].toFixed(1); }).join("L");
        out.push('<path d="' + line + "L" + back + 'Z" style="fill:' + paint + ';opacity:.22"/>');
      }
      if (type !== "scatter") out.push('<path d="' + line + '" style="fill:none;stroke:' + paint + ';stroke-width:2;stroke-linejoin:round"/>');
      pts.forEach(function (p) {
        out.push('<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="' + (type === "scatter" ? 4 : 3) + '" style="fill:' + paint + '"><title>'
          + esc(s.name + " · " + (xs ? fmt(xs[p[2]]) : d.labels[p[2]]) + ": " + fmt(p[3])) + "</title></circle>");
      });
    });
    var b = base.toFixed(1);
    out.push(horizontal ? '<line x1="' + b + '" x2="' + b + '" y1="' + top + '" y2="' + bottom + '" style="stroke:var(--muted);stroke-width:1"/>'
      : '<line x1="' + left + '" x2="' + (w - P.r) + '" y1="' + b + '" y2="' + b + '" style="stroke:var(--muted);stroke-width:1"/>');
    out.push(legend(lg, h));
    return wrapSvg(w, h, out.join(""), mini);
  }
  function pie(items, w, top, bottom) {
    var total = items.reduce(function (s, x) { return s + x[1]; }, 0), out = "";
    if (!total) return "";
    var cx = w / 2, cy = (top + bottom) / 2, rad = Math.max(10, Math.min(w / 2 - 8, (bottom - top) / 2)), angle = -Math.PI / 2;
    items.forEach(function (item, i) {
      var a = item[1] / total * Math.PI * 2, end = angle + a, large = a > Math.PI ? 1 : 0;
      var p = items.length === 1 ? "M" + (cx - rad) + "," + cy + "a" + rad + "," + rad + " 0 1 0 " + 2 * rad + ",0a" + rad + "," + rad + " 0 1 0 " + -2 * rad + ",0Z"
        : "M" + cx + "," + cy + "L" + (cx + rad * Math.cos(angle)).toFixed(1) + "," + (cy + rad * Math.sin(angle)).toFixed(1)
          + "A" + rad + "," + rad + " 0 " + large + " 1 " + (cx + rad * Math.cos(end)).toFixed(1) + "," + (cy + rad * Math.sin(end)).toFixed(1) + "Z";
      out += '<path d="' + p + '" style="fill:' + color(i) + ';stroke:var(--surface);stroke-width:2"><title>' + esc(item[0] + ": " + fmt(item[1]) + " (" + Math.round(item[1] / total * 100) + "%)") + "</title></path>";
      angle = end;
    });
    return out;
  }
  function wrapSvg(w, h, body, mini) {
    if (mini) body = body.replace(/<text[\s\S]*?<\/text>|<g class="lg">[\s\S]*?<\/g>|<title>[\s\S]*?<\/title>/g, "");
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + w + " " + h + '" role="img" aria-hidden="true">' + body + "</svg>";
  }
  root.CarlEgidSheetChart = { svg: svg, table: table, autoTitle: autoTitle };
})(window);
