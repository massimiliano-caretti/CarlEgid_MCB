// The spreadsheet kind, charts (a part of sheet.js, see CarlEgidSheetParts): a range drawn as a bar, line, pie, area
// or scatter chart in CarlEgid's own inline SVG (the dashboard kind's style: series colours --s1..--s8 in order,
// rounded bar ends, a 2px surface gap between fills, a recessive grid, one y axis), floating over the sheet at a
// cell: drag to move, the corner to resize, double-click (or the toolbar) to change it, Delete removes the selected
// one. sheet.charts = [{type, range, title, at, w, h, stacked}]; the first row of the range names the series, the
// first column holds the categories (the x values of a scatter). CarlEgidSheetChart.svg(chart, book, sheet) draws one.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Fmt = root.CarlEgidSheetFormat, UI = root.CarlEgidSheetUI, h = UI.h;
  var SERIES = 8, PAD = { l: 48, r: 14, t: 14, b: 34 };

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
  // {labels, series: [{name, values}]} of a chart's range
  function table(chart, book, index) {
    var b = Fmt.box(chart.range);
    if (!b) return null;
    var at = function (r, c) { var v = book.cellValue(index, r, c); return F.isErr(v) ? null : v; };
    var header = false;
    for (var c = b.c1 + 1; c <= b.c2; c++) if (typeof at(b.r1, c) === "string") header = true;
    var first = header ? b.r1 + 1 : b.r1, labels = [], series = [];
    for (var r = first; r <= Math.min(b.r2, first + 500); r++) labels.push(at(r, b.c1));
    var only = Array.isArray(chart.series) && chart.series.length ? chart.series : null;   // [] / none: every column
    for (c = b.c1 + 1; c <= b.c2 && series.length < 24; c++) {
      if (only && only.indexOf(F.colName(c)) < 0) continue;
      var values = [];
      for (r = first; r <= Math.min(b.r2, first + 500); r++) { var v = at(r, c); values.push(typeof v === "number" ? v : null); }
      series.push({ name: header ? F.toText(at(b.r1, c)) : "Series " + (c - b.c1), values: values });
    }
    if (b.c1 === b.c2) series.push({ name: "", values: labels.map(function (v) { return typeof v === "number" ? v : null; }) });
    return { labels: labels.map(function (v) { return v === null ? "" : F.toText(v); }), raw: labels, series: series };
  }
  function legend(names, w, y) {
    var x = PAD.l, out = "";
    names.forEach(function (name, i) {
      if (x > w - 60) return;
      out += '<rect x="' + x + '" y="' + (y - 9) + '" width="10" height="10" rx="3" style="fill:var(--s' + (i % SERIES + 1) + ')"/>'
        + '<text x="' + (x + 14) + '" y="' + y + '" font-size="11">' + esc(short(name, 18)) + "</text>";
      x += 24 + Math.min(18, String(name).length) * 6.5;
    });
    return out;
  }
  function barPath(x0, width, y0, y1) {
    var rad = Math.min(4, width / 2, Math.abs(y1 - y0)), up = y1 < y0, edge = up ? y1 + rad : y1 - rad, sw = up ? 1 : 0;
    return "M" + x0.toFixed(1) + "," + y0.toFixed(1) + "V" + edge.toFixed(1) + "A" + rad + "," + rad + " 0 0 " + sw + " " + (x0 + rad).toFixed(1) + "," + y1.toFixed(1)
      + "H" + (x0 + width - rad).toFixed(1) + "A" + rad + "," + rad + " 0 0 " + sw + " " + (x0 + width).toFixed(1) + "," + edge.toFixed(1) + "V" + y0.toFixed(1) + "Z";
  }
  function svg(chart, book, index, w, h) {
    w = w || chart.w || 480; h = h || chart.h || 300;
    var d = table(chart, book, index), out = [], top = PAD.t + (chart.title ? 22 : 0);
    if (chart.title) out.push('<text class="ttl" x="' + (w / 2) + '" y="20" text-anchor="middle" font-size="13">' + esc(short(chart.title, 60)) + "</text>");
    if (!d || !d.series.length || !d.labels.length) return wrapSvg(w, h, out.join(""));
    var many = d.series.length > 1, bottom = h - PAD.b - (many || chart.type === "pie" ? 18 : 0);
    if (chart.type === "pie") return wrapSvg(w, h, out.join("") + pie(d, w, top, bottom, h));
    var stacked = chart.stacked && (chart.type === "bar" || chart.type === "area"), all = [];
    if (stacked) d.labels.forEach(function (_, i) {
      var pos = 0, neg = 0;
      d.series.forEach(function (s) { var v = s.values[i] || 0; if (v >= 0) pos += v; else neg += v; });
      all.push(pos, neg);
    });
    else d.series.forEach(function (s) { s.values.forEach(function (v) { if (v !== null) all.push(v); }); });
    var xs = chart.type === "scatter" ? d.raw.map(function (v) { return typeof v === "number" ? v : null; }) : null;
    var lo = Math.min.apply(null, all.concat(chart.type === "bar" || chart.type === "area" ? [0] : [])), hi = Math.max.apply(null, all.concat(chart.type === "bar" ? [0] : []));
    if (!all.length) { lo = 0; hi = 1; }
    var tk = ticks(lo, hi), y = function (v) { return bottom - (v - tk[0]) / ((tk[tk.length - 1] - tk[0]) || 1) * (bottom - top); };
    var plot = w - PAD.l - PAD.r, n = d.labels.length, x;
    tk.forEach(function (v) {
      out.push('<line x1="' + PAD.l + '" x2="' + (w - PAD.r) + '" y1="' + y(v).toFixed(1) + '" y2="' + y(v).toFixed(1) + '" style="stroke:var(--grid);stroke-width:1"/>'
        + '<text x="' + (PAD.l - 6) + '" y="' + (y(v) + 4).toFixed(1) + '" text-anchor="end" font-size="10.5">' + esc(fmt(v)) + "</text>");
    });
    if (xs) {
      var xv = xs.filter(function (v) { return v !== null; }), xt = ticks(Math.min.apply(null, xv.length ? xv : [0]), Math.max.apply(null, xv.length ? xv : [1]));
      x = function (v) { return PAD.l + (v - xt[0]) / ((xt[xt.length - 1] - xt[0]) || 1) * plot; };
      xt.forEach(function (v) { out.push('<text x="' + x(v).toFixed(1) + '" y="' + (bottom + 16) + '" text-anchor="middle" font-size="10.5">' + esc(fmt(v)) + "</text>"); });
    } else {
      var band = plot / Math.max(n, 1), every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(plot / 70))));
      x = chart.type === "bar" ? function (i) { return PAD.l + band * (i + 0.5); } : function (i) { return PAD.l + (n > 1 ? plot * i / (n - 1) : plot / 2); };
      d.labels.forEach(function (label, i) {
        if (i % every) return;
        out.push('<text x="' + x(i).toFixed(1) + '" y="' + (bottom + 16) + '" text-anchor="middle" font-size="10.5"><title>' + esc(label) + "</title>" + esc(short(label, 12)) + "</text>");
      });
    }
    var base = y(tk[0] <= 0 && tk[tk.length - 1] >= 0 ? 0 : tk[0]), stack = d.labels.map(function () { return [0, 0]; });
    d.series.forEach(function (s, si) {
      var color = "var(--s" + (si % SERIES + 1) + ")";
      if (chart.type === "bar") {
        var inner = (plot / Math.max(n, 1)) * 0.78, width = stacked ? inner : Math.max(inner / d.series.length - 2, 1);
        s.values.forEach(function (v, i) {
          if (v === null) return;
          var left = x(i) - inner / 2 + (stacked ? 0 : si * (width + 2)), from = 0, to = v;
          if (stacked) { var k = v >= 0 ? 0 : 1; from = stack[i][k]; to = from + v; stack[i][k] = to; }
          out.push('<path d="' + barPath(left, width, y(from), y(to)) + '" style="fill:' + color + ';stroke:var(--surface);stroke-width:' + (stacked ? 1.5 : 0) + '"><title>'
            + esc(s.name + " · " + d.labels[i] + ": " + fmt(v)) + "</title></path>");
        });
        return;
      }
      var pts = [];
      s.values.forEach(function (v, i) {
        if (v === null || (xs && xs[i] === null)) return;
        var level = v;
        if (stacked) { level = stack[i][0] + v; stack[i][1] = stack[i][0]; stack[i][0] = level; }
        pts.push([xs ? x(xs[i]) : x(i), y(level), i, v, stacked ? y(stack[i][1]) : base]);
      });
      if (!pts.length) return;
      var line = "M" + pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join("L");
      if (chart.type === "area") {
        var back = pts.slice().reverse().map(function (p) { return p[0].toFixed(1) + "," + p[4].toFixed(1); }).join("L");
        out.push('<path d="' + line + "L" + back + 'Z" style="fill:' + color + ';opacity:.22"/>');
      }
      if (chart.type !== "scatter") out.push('<path d="' + line + '" style="fill:none;stroke:' + color + ';stroke-width:2;stroke-linejoin:round"/>');
      pts.forEach(function (p) {
        out.push('<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="' + (chart.type === "scatter" ? 4 : 3) + '" style="fill:' + color + '"><title>'
          + esc(s.name + " · " + (xs ? fmt(xs[p[2]]) : d.labels[p[2]]) + ": " + fmt(p[3])) + "</title></circle>");
      });
    });
    out.push('<line x1="' + PAD.l + '" x2="' + (w - PAD.r) + '" y1="' + base.toFixed(1) + '" y2="' + base.toFixed(1) + '" style="stroke:var(--muted);stroke-width:1"/>');
    if (many) out.push(legend(d.series.map(function (s) { return s.name; }), w, h - 8));
    return wrapSvg(w, h, out.join(""));
  }
  function pie(d, w, top, bottom, h) {
    var values = d.series[0].values, items = [];
    values.forEach(function (v, i) { if (v !== null && v > 0) items.push([d.labels[i], v]); });
    if (items.length > SERIES) { var rest = items.slice(SERIES - 1).reduce(function (s, x) { return s + x[1]; }, 0); items = items.slice(0, SERIES - 1).concat([["Other", rest]]); }
    var total = items.reduce(function (s, x) { return s + x[1]; }, 0), out = "";
    if (!total) return "";
    var cx = w / 2, cy = (top + bottom) / 2, rad = Math.max(10, Math.min(w / 2 - 20, (bottom - top) / 2)), angle = -Math.PI / 2;
    items.forEach(function (item, i) {
      var a = item[1] / total * Math.PI * 2, end = angle + a, large = a > Math.PI ? 1 : 0;
      var p = items.length === 1 ? "M" + (cx - rad) + "," + cy + "a" + rad + "," + rad + " 0 1 0 " + 2 * rad + ",0a" + rad + "," + rad + " 0 1 0 " + -2 * rad + ",0Z"
        : "M" + cx + "," + cy + "L" + (cx + rad * Math.cos(angle)).toFixed(1) + "," + (cy + rad * Math.sin(angle)).toFixed(1)
          + "A" + rad + "," + rad + " 0 " + large + " 1 " + (cx + rad * Math.cos(end)).toFixed(1) + "," + (cy + rad * Math.sin(end)).toFixed(1) + "Z";
      out += '<path d="' + p + '" style="fill:var(--s' + (i % SERIES + 1) + ');stroke:var(--surface);stroke-width:2"><title>' + esc(item[0] + ": " + fmt(item[1]) + " (" + Math.round(item[1] / total * 100) + "%)") + "</title></path>";
      angle = end;
    });
    return out + legend(items.map(function (x) { return x[0]; }), w, h - 8);
  }
  function wrapSvg(w, h, body) {
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + w + " " + h + '" role="img">' + body + "</svg>";
  }
  root.CarlEgidSheetChart = { svg: svg, table: table };

  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, view = ctx.view, layer = view.charts, dirty = true, chosen = -1;
    var TYPES = [["bar", t("Bar")], ["line", t("Line")], ["pie", t("Pie")], ["area", t("Area")], ["scatter", t("Scatter")]];
    ctx.hooks.draw.push(function () { dirty = true; });
    ctx.hooks.refresh.push(function () { if (dirty) { dirty = false; render(); } });
    function render() {
      layer.textContent = "";
      (ctx.sheet().charts || []).forEach(function (chart, i) {
        var at = F.parseCell(chart.at || "A1") || { row: 0, col: 0 }, pos = view.anchor(at.row, at.col);
        var box = h("div", { "class": "sh-chart" + (i === chosen ? " on" : ""), "data-chart": String(i), tabindex: "-1",
                             style: "left:" + pos.x + "px;top:" + pos.y + "px;width:" + chart.w + "px;height:" + chart.h + "px" });
        box.innerHTML = svg(chart, ctx.book(), ctx.active(), chart.w, chart.h) + '<span class="rs"></span>';
        layer.appendChild(box);
      });
    }
    function drag(event, i, resize) {
      var chart = ctx.sheet().charts[i], box = layer.children[i], x0 = event.clientX, y0 = event.clientY;
      var left = box.offsetLeft, top = box.offsetTop, w = chart.w, hh = chart.h, moved = false;
      function move(e) {
        var dx = e.clientX - x0, dy = e.clientY - y0;
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (resize) { box.style.width = Math.max(160, w + dx) + "px"; box.style.height = Math.max(120, hh + dy) + "px"; }
        else { box.style.left = Math.max(0, left + dx) + "px"; box.style.top = Math.max(0, top + dy) + "px"; }
      }
      function up() {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        if (!moved) return;
        ctx.change(function () {
          if (resize) { chart.w = Math.min(2000, Math.round(box.offsetWidth)); chart.h = Math.min(1400, Math.round(box.offsetHeight)); }
          else { var cell = view.cellFromLayer(box.offsetLeft, box.offsetTop); chart.at = F.cellName(cell.row, cell.col); }
        }, { props: true });
      }
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
    }
    layer.addEventListener("pointerdown", function (event) {
      var box = event.target.closest(".sh-chart");
      if (!box) return;
      event.preventDefault();
      event.stopPropagation();
      chosen = +box.getAttribute("data-chart");
      layer.querySelectorAll(".sh-chart").forEach(function (b) { b.classList.toggle("on", b === box); });
      ctx.wrap.focus();
      drag(event, chosen, event.target.classList.contains("rs"));
    });
    layer.addEventListener("dblclick", function (event) {
      var box = event.target.closest(".sh-chart");
      if (box) { event.stopPropagation(); panel(+box.getAttribute("data-chart")); }
    });
    ctx.wrap.addEventListener("pointerdown", function (event) { if (!event.target.closest(".sh-chart") && chosen >= 0) { chosen = -1; dirty = true; } }, true);
    ctx.hooks.key.push(function (event) {
      if (chosen < 0 || (event.key !== "Delete" && event.key !== "Backspace")) return false;
      var i = chosen;
      chosen = -1;
      ctx.change(function () { var s = ctx.sheet(); s.charts.splice(i, 1); if (!s.charts.length) delete s.charts; }, { props: true });
      return true;
    });
    function panel(index) {
      var s = ctx.sheet(), old = index >= 0 ? s.charts[index] : null, r = ctx.range();
      UI.panel(old ? t("Chart") : t("Insert chart"), t, function (p) {
        var type = UI.select(TYPES, old ? old.type : "bar"), title = h("input", { value: old && old.title || "" });
        var where = h("input", { value: old ? old.range : ctx.label(r), spellcheck: "false" }), stacked = h("input", { type: "checkbox", checked: !!(old && old.stacked) });
        var msg = h("div", { "class": "note-msg" });
        var save = h("button", { type: "button", "class": "primary", text: old ? t("Update") : t("Insert"), on: { click: function () {
          var b = Fmt.box(where.value.trim().toUpperCase());
          if (!b || (b.r1 === b.r2 && b.c1 === b.c2)) { msg.textContent = t("Select at least two cells"); return; }
          var chart = { type: type.value, range: ctx.label(b), w: old ? old.w : 480, h: old ? old.h : 300,
                        at: old ? old.at : F.cellName(b.r1, b.c2 + 2) };
          if (title.value.trim()) chart.title = title.value.trim().slice(0, 200);
          if (stacked.checked && (chart.type === "bar" || chart.type === "area")) chart.stacked = true;
          ctx.change(function () { s.charts = s.charts || []; if (old) s.charts[index] = chart; else s.charts.push(chart); }, { props: true });
          UI.closePanel();
        } } });
        var remove = old ? h("button", { type: "button", text: t("Delete chart"), on: { click: function () {
          ctx.change(function () { s.charts.splice(index, 1); if (!s.charts.length) delete s.charts; }, { props: true });
          UI.closePanel();
        } } }) : null;
        [UI.field(t("Kind"), type), UI.field(t("Data range"), where), UI.field(t("Title"), title),
         h("label", { "class": "line" }, [stacked, t("Stacked")]), h("div", { "class": "line" }, [save, remove]), msg]
          .forEach(function (x) { p.appendChild(x); });
      });
    }
    ctx.actions.chart = function () { panel(-1); };
  });
})(window);
