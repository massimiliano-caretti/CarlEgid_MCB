// The dashboard kind, its chart component in the page: the same marks as the engine's dashboard_svg.py (bar,
// stacked bar, line, area, scatter with a trend line, pie, KPI tile, table), drawn at the width the card really has
// so the labels keep their size on any window. Every text goes in as textContent (the data are untrusted).
//   CarlEgidDashboardDraw.draw(body, spec, rows, width)   fills a chart's .chart-body (a mark of a category carries
//                                                         it in data-x: a click filters the other charts by it)
//   CarlEgidDashboardDraw.aggregate(rows, spec)           {rows, ys}: rows grouped by x with "agg" (dashboard_data.py)
//   CarlEgidDashboardDraw.num(value)                      a finite number or null
//   CarlEgidDashboardDraw.column(name, values, unit)      the writer of a table column's numbers: the page's language
//                                                         (thousands separators), the column's decimals, its unit
(function (root) {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var H = 320, L = 56, R = 16, T = 16, B = 44, SERIES = 8, TABLE_ROWS = 200;
  var AGGREGATES = ["sum", "avg", "count", "min", "max", "last"];
  var t = root.CarlEgidOffice ? root.CarlEgidOffice.t : function (text) { return text; };

  function num(v) {
    if (typeof v === "number") return isFinite(v) ? v : null;
    if (typeof v !== "string" || !v.trim()) return null;
    var n = Number(v.trim().replace("−", "-").replace(/_/g, ""));
    return isFinite(n) ? n : null;
  }
  function list(v) { return v == null || v === "" ? [] : Array.isArray(v) ? v.map(String) : [String(v)]; }
  function fmt(v) {
    var a = Math.abs(v), units = [[1e9, "G"], [1e6, "M"], [1e3, "k"]];
    for (var i = 0; i < units.length; i++) if (a >= units[i][0]) return +(v / units[i][0]).toPrecision(3) + units[i][1];
    return String(+v.toPrecision(4));
  }
  function cell(v) {
    if (v == null) return "";
    if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(+v.toPrecision(12));
    return typeof v === "object" ? JSON.stringify(v) : String(v);
  }
  function ticks(lo, hi) {
    if (lo === hi) { if (lo) { lo -= 1; hi += 1; } else { lo = 0; hi = 1; } }
    var step = (hi - lo) / 5, p = Math.pow(10, Math.floor(Math.log10(step)));
    step = [1, 2, 2.5, 5, 10].map(function (f) { return p * f; }).filter(function (s) { return s >= step; })[0];
    var out = [], v = Math.floor(lo / step) * step;
    while (v <= hi + step * 1e-9) { out.push(+v.toFixed(10)); v += step; }
    if (out[out.length - 1] < hi) out.push(+v.toFixed(10));
    return out;
  }
  function scale(lo, hi, a, b) { var s = (hi - lo) || 1; return function (v) { return a + (v - lo) / s * (b - a); }; }
  function el(name, attrs, title) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    if (title) { var tip = document.createElementNS(NS, "title"); tip.textContent = title; node.appendChild(tip); }
    return node;
  }
  function text(x, y, value, anchor, css) {
    var node = el("text", { x: x, y: y, "text-anchor": anchor || "middle", "class": css || "tick" });
    node.textContent = value;
    return node;
  }
  function css(s) { return "series-" + (s % SERIES + 1); }
  // a mark that filters the other charts by its category when clicked (dashboard.js): its x value in data-x
  function pick(node, value) { if (value !== undefined && value !== null && value !== false && value !== "") node.setAttribute("data-x", String(value)); return node; }
  // the axis titles ("x_title" / "y_title", or "x_label" / "y_label"; dashboard_svg.py axis_titles): the viewBox grows
  function axisTitles(svg, spec, W) {
    function one(a, b) { var v = typeof spec[a] === "string" && spec[a].trim() ? spec[a] : typeof spec[b] === "string" ? spec[b] : "";
      return v.split(/\s+/).join(" ").trim().slice(0, 80); }
    var xt = one("x_title", "x_label"), yt = one("y_title", "y_label"), room = 20, middle = T + (H - T - B) / 2;
    if (xt) svg.appendChild(text(L + (W - L - R) / 2, H + 12, xt, "middle", "axis-title"));
    if (yt) { var title = text(14 - room, middle, yt, "middle", "axis-title"); title.setAttribute("transform", "rotate(-90 " + (14 - room) + " " + middle + ")"); svg.appendChild(title); }
    svg.setAttribute("viewBox", (yt ? -room : 0) + " 0 " + (W + (yt ? room : 0)) + " " + (H + (xt ? room : 0)));
  }
  function domain(series, zero) {
    var all = [].concat.apply([], series).filter(function (v) { return v !== null; });
    var lo = all.length ? Math.min.apply(null, all) : 0, hi = all.length ? Math.max.apply(null, all) : 1;
    return zero ? [Math.min(lo, 0), Math.max(hi, 0)] : [lo, hi];
  }
  function reduce(values, how) {
    if (how === "count") return values.length;
    if (!values.length) return null;
    if (how === "avg") return values.reduce(function (a, b) { return a + b; }, 0) / values.length;
    if (how === "min") return Math.min.apply(null, values);
    if (how === "max") return Math.max.apply(null, values);
    if (how === "last") return values[values.length - 1];
    return values.reduce(function (a, b) { return a + b; }, 0);
  }
  function fold(shaped, kind) {           // more than SERIES value columns: 7 and "Other" (dashboard_data.fold_series)
    var ys = shaped.ys;
    if (ys.length <= SERIES || ["bar", "line", "area"].indexOf(kind) < 0) return shaped;
    var kept = ys.slice(0, SERIES - 1), rest = ys.slice(SERIES - 1);
    var other = kept.indexOf("Other") < 0 ? "Other" : "Other (" + rest.length + ")";
    return { ys: kept.concat([other]), rows: shaped.rows.map(function (r) {
      var made = {}, values = rest.map(function (c) { return num(r[c]); }).filter(function (v) { return v !== null; });
      Object.keys(r).forEach(function (k) { if (rest.indexOf(k) < 0) made[k] = r[k]; });
      made[other] = values.length ? values.reduce(function (a, b) { return a + b; }, 0) : null;
      return made;
    }) };
  }
  function aggregate(rows, spec) {
    return fold(grouped(rows, spec), spec.type);
  }
  function grouped(rows, spec) {
    var how = spec.agg, ys = list(spec.y);
    if (AGGREGATES.indexOf(how) < 0 || ["table", "scatter", "kpi"].indexOf(spec.type) >= 0) return { rows: rows, ys: ys };
    var x = spec.x ? String(spec.x) : "", groups = {}, order = [];
    ys = ys.length ? ys : ["count"];
    rows.forEach(function (r) {
      var key = x ? cell(r[x]) : "";
      if (!groups[key]) { groups[key] = []; order.push(key); }
      groups[key].push(r);
    });
    return { ys: ys, rows: order.map(function (key) {
      var made = {};
      if (x) made[x] = key;
      ys.forEach(function (c) {
        var values = groups[key].map(function (r) { return how === "count" ? 0 : num(r[c]); }).filter(function (v) { return v !== null; });
        made[c] = reduce(values, how);
      });
      return made;
    }) };
  }
  function yAxis(svg, tk, y, W) {
    tk.forEach(function (v) {
      svg.appendChild(el("line", { "class": "gridline", x1: L, x2: W - R, y1: y(v), y2: y(v) }));
      svg.appendChild(text(L - 6, y(v) + 4, fmt(v), "end"));
    });
  }
  function barPath(x0, w, y0, y1) {
    var r = Math.min(4, w / 2, Math.abs(y1 - y0)), up = y1 < y0, e = up ? y1 + r : y1 - r, s = up ? 1 : 0;
    return "M" + x0 + "," + y0 + "V" + e + "A" + r + "," + r + " 0 0 " + s + " " + (x0 + r) + "," + y1 +
      "H" + (x0 + w - r) + "A" + r + "," + r + " 0 0 " + s + " " + (x0 + w) + "," + e + "V" + y0 + "Z";
  }
  function stacks(series) {
    var n = series.reduce(function (m, v) { return Math.max(m, v.length); }, 0), up = [], down = [];
    for (var i = 0; i < n; i++) { up.push(0); down.push(0); }
    return series.map(function (values) {
      return values.map(function (v, i) {
        if (v === null) return null;
        var base = v >= 0 ? up : down, span = [base[i], base[i] + v];
        base[i] += v;
        return span;
      });
    });
  }
  function barOrLine(svg, spec, rows, ys, W) {
    var xc = spec.x ? String(spec.x) : "", kind = spec.type;
    var labels = rows.map(function (r, i) { return xc ? cell(r[xc]) : String(i + 1); });
    var series = ys.map(function (c) { return rows.map(function (r) { return num(r[c]); }); });
    var st = kind === "bar" && spec.stacked ? stacks(series) : null;
    var extent = st ? st.map(function (spans) { return [].concat.apply([], spans.filter(Boolean)); }) : series;
    var d = domain(extent, kind === "bar" || kind === "area"), tk = ticks(d[0], d[1]), y = scale(tk[0], tk[tk.length - 1], H - B, T);
    var plot = W - L - R, n = Math.max(labels.length, 1), band = plot / n;
    var x = kind === "bar" ? function (i) { return L + band * (i + 0.5); }
      : function (i) { return L + (n > 1 ? plot * i / (n - 1) : plot / 2); };
    yAxis(svg, tk, y, W);
    var every = Math.max(1, Math.ceil(labels.length / Math.max(4, Math.floor(plot / 64))));
    labels.forEach(function (lab, i) {
      if (i % every === 0) svg.appendChild(text(x(i), H - B + 18, lab.length > 14 ? lab.slice(0, 13) + "…" : lab));
    });
    var base = tk[0] <= 0 && 0 <= tk[tk.length - 1] ? y(0) : H - B;
    series.forEach(function (vals, s) {
      if (kind === "bar") {
        var inner = band * 0.8, w = st ? inner : Math.max(inner / ys.length - 2, 1);
        vals.forEach(function (v, i) {
          if (v === null) return;
          var left = x(i) - inner / 2 + (st ? 0 : s * (w + 2)), span = st ? st[s][i] : [0, v];
          svg.appendChild(pick(el("path", { "class": "bar " + css(s), d: barPath(left, w, st ? y(span[0]) : base, y(span[1])) },
            ys[s] + " · " + labels[i] + ": " + fmt(v)), xc && labels[i]));
        });
        return;
      }
      var pts = [];
      vals.forEach(function (v, i) { if (v !== null) pts.push([x(i), y(v), i, v]); });
      if (pts.length) {
        var line = "M" + pts.map(function (p) { return p[0] + "," + p[1]; }).join("L");
        if (kind === "area") svg.appendChild(el("path", { "class": "area " + css(s), d: line + "L" + pts[pts.length - 1][0] + "," + base + "L" + pts[0][0] + "," + base + "Z" }));
        svg.appendChild(el("path", { "class": "line " + css(s), d: line }));
      }
      pts.forEach(function (p) {
        svg.appendChild(pick(el("circle", { "class": "dot " + css(s), cx: p[0], cy: p[1], r: 4 }, ys[s] + " · " + labels[p[2]] + ": " + fmt(p[3])),
          xc && labels[p[2]]));
      });
    });
    svg.appendChild(el("line", { "class": "axis", x1: L, x2: W - R, y1: base, y2: base }));
    return ys;
  }
  function trendLine(xs, vs) {
    var pts = [];
    xs.forEach(function (a, i) { if (a !== null && vs[i] !== null) pts.push([a, vs[i]]); });
    if (pts.length < 2) return null;
    var mx = 0, my = 0;
    pts.forEach(function (p) { mx += p[0]; my += p[1]; });
    mx /= pts.length; my /= pts.length;
    var sxx = 0, sxy = 0;
    pts.forEach(function (p) { sxx += (p[0] - mx) * (p[0] - mx); sxy += (p[0] - mx) * (p[1] - my); });
    return sxx ? [sxy / sxx, my - sxy / sxx * mx] : null;
  }
  function scatter(svg, spec, rows, ys, W) {
    var xc = String(spec.x || "");
    var xs = rows.map(function (r) { return num(r[xc]); });
    var series = ys.map(function (c) { return rows.map(function (r) { return num(r[c]); }); });
    var dx = domain([xs], false), dy = domain(series, false), tx = ticks(dx[0], dx[1]), ty = ticks(dy[0], dy[1]);
    var x = scale(tx[0], tx[tx.length - 1], L, W - R), y = scale(ty[0], ty[ty.length - 1], H - B, T);
    var lo = ty[0], hi = ty[ty.length - 1];
    yAxis(svg, ty, y, W);
    tx.forEach(function (v) { svg.appendChild(text(x(v), H - B + 18, fmt(v))); });
    var many = ys.length > SERIES;            // past the 7th series: slot 8, one legend entry "Other"
    function slot(s) { return css(many ? Math.min(s, SERIES - 1) : s); }
    series.forEach(function (vals, s) {
      vals.forEach(function (v, i) {
        if (v === null || xs[i] === null) return;
        svg.appendChild(pick(el("circle", { "class": "dot " + slot(s), cx: x(xs[i]), cy: y(v), r: 4 }, ys[s] + ": " + xc + " " + fmt(xs[i]) + ", " + fmt(v)),
          xc && cell(rows[i][xc])));
      });
      var line = spec.trend ? trendLine(xs, vals) : null, a = tx[0], b = tx[tx.length - 1];
      if (line && line[0]) {                    // the part of the line inside the plot
        a = Math.max(a, Math.min((lo - line[1]) / line[0], (hi - line[1]) / line[0]));
        b = Math.min(b, Math.max((lo - line[1]) / line[0], (hi - line[1]) / line[0]));
      }
      if (line && a <= b && (line[0] || (line[1] >= lo && line[1] <= hi))) {
        svg.appendChild(el("line", { "class": "trend " + slot(s), x1: x(a), y1: y(line[0] * a + line[1]),
          x2: x(b), y2: y(line[0] * b + line[1]) }, ys[s] + ": trend"));
      }
    });
    return many ? ys.slice(0, SERIES - 1).concat([t("Other")]) : ys;
  }
  function pie(svg, spec, rows, ys, W) {
    var lc = String(spec.x || ""), vc = ys[0] || "";
    var sl = rows.map(function (r) { return [cell(r[lc]), num(r[vc]) || 0, lc]; })
      .filter(function (p) { return p[1] > 0; }).sort(function (a, b) { return b[1] - a[1]; });
    if (sl.length > SERIES) {
      var rest = sl.slice(SERIES - 1).reduce(function (s, p) { return s + p[1]; }, 0);
      sl = sl.slice(0, SERIES - 1).concat([[t("Other"), rest, ""]]);
    }
    var total = sl.reduce(function (s, p) { return s + p[1]; }, 0) || 1, cx = W / 2, cy = H / 2, rad = H / 2 - 16, a = -Math.PI / 2;
    sl.forEach(function (p, s) {
      var tip = p[0] + ": " + fmt(p[1]) + " (" + Math.round(p[1] / total * 100) + "%)";
      if (sl.length === 1) { svg.appendChild(pick(el("circle", { "class": "slice series-1", cx: cx, cy: cy, r: rad }, tip), p[2] && p[0])); return; }
      var sweep = p[1] / total * 2 * Math.PI, x0 = cx + rad * Math.cos(a), y0 = cy + rad * Math.sin(a);
      a += sweep;
      svg.appendChild(pick(el("path", { "class": "slice " + css(s), d: "M" + cx + "," + cy + "L" + x0 + "," + y0 + "A" + rad + "," + rad +
        " 0 " + (sweep > Math.PI ? 1 : 0) + " 1 " + (cx + rad * Math.cos(a)) + "," + (cy + rad * Math.sin(a)) + "Z" }, tip), p[2] && p[0]));
    });
    return sl.map(function (p) { return p[0] + " (" + fmt(p[1]) + ")"; });
  }
  var LANG = (document.documentElement.getAttribute("data-lang") || navigator.language || "en");
  var PLAIN = /(^|[^a-z])(id|code|codice|zip|cap|year|years|anno|anni|jahr|année|annee|año|ano|år|rok|jaar|год|年)([^a-z]|$)/i;
  function column(name, values, unit) {
    var numbers = values.map(num).filter(function (v) { return v !== null; });
    var decimals = Math.min(4, numbers.reduce(function (most, v) {
      var text = String(v), dot = text.indexOf(".");
      return /e/i.test(text) ? most : Math.max(most, dot < 0 ? 0 : text.length - dot - 1);
    }, 0));
    if (decimals && /^[€$£¥₹₽₩]$|^[A-Z]{3}$/.test(unit || "")) decimals = 2;   // money: cents, as written by hand
    var whole = numbers.every(function (v) { return Number.isInteger(v); });
    var grouping = !(PLAIN.test(String(name)) && whole);              // years, ids and codes stay as written
    var format;
    try { format = new Intl.NumberFormat(LANG, { minimumFractionDigits: decimals, maximumFractionDigits: decimals, useGrouping: grouping }); }
    catch (error) { format = { format: function (v) { return String(v); } }; }
    var suffix = unit ? (unit === "%" ? "%" : "\u00a0" + unit) : "";
    return function (value) { var n = num(value); return n === null ? cell(value) : format.format(n) + suffix; };
  }
  function units(spec) {                                                 // {column: unit} of a chart's series
    var out = {};
    if (spec && spec.unit) list(spec.y).forEach(function (c) { out[c] = String(spec.unit); });
    return out;
  }
  function table(rows, columns, unitOf) {
    var cols = columns && columns.length ? columns : rows.reduce(function (acc, r) {
      Object.keys(r).forEach(function (k) { if (acc.indexOf(k) < 0) acc.push(k); }); return acc; }, []);
    var shown = rows.slice(0, TABLE_ROWS), writers = {};
    cols.forEach(function (c) {
      var values = shown.map(function (r) { return r[c]; });
      if (values.some(function (v) { return typeof v === "number"; })) writers[c] = column(c, values, (unitOf || {})[c]);
    });
    var wrap = document.createElement("div"), tb = document.createElement("table"), head = tb.createTHead().insertRow();
    wrap.className = "table-wrap";
    cols.forEach(function (c) { var th = document.createElement("th"); th.textContent = c; head.appendChild(th); });
    var body = tb.createTBody();
    shown.forEach(function (r) {
      var tr = body.insertRow();
      cols.forEach(function (c) {
        var td = tr.insertCell(), number = typeof r[c] === "number";
        td.textContent = number && writers[c] ? writers[c](r[c]) : cell(r[c]);
        if (number) td.className = "num";
      });
    });
    cols.forEach(function (c, i) { if (writers[c]) head.cells[i].className = "num"; });
    wrap.appendChild(tb);
    return wrap;
  }
  function kpi(body, spec, rows) {
    var ys = list(spec.y), how = AGGREGATES.indexOf(spec.agg) >= 0 ? spec.agg : ys.length ? "sum" : "count";
    var values = how === "count" ? [] : rows.map(function (r) { return num(r[ys[0]]); }).filter(function (v) { return v !== null; });
    var value = how === "count" ? rows.length : reduce(values, how);
    var previous = how === "last" && values.length >= 2 ? values[values.length - 2] : null;
    var p = document.createElement("p");
    p.className = "kpi-value";
    p.textContent = value === null ? "–" : fmt(value);
    if (spec.unit) { var u = document.createElement("span"); u.className = "kpi-unit"; u.textContent = String(spec.unit); p.appendChild(u); }
    body.appendChild(p);
    if (value !== null && previous !== null && previous !== value) {
      var delta = document.createElement("span"), up = value > previous;
      var arrow = document.createElement("span");          // the arrow carries the colour, the text stays ink
      delta.className = "kpi-delta " + (up ? "up" : "down");
      arrow.className = "kpi-arrow";
      arrow.textContent = up ? "▲" : "▼";
      delta.appendChild(arrow);
      delta.appendChild(document.createTextNode(" "));
      delta.append(fmt(Math.abs(value - previous)) +
        (previous ? " (" + (value > previous ? "+" : "") + Math.round((value - previous) / Math.abs(previous) * 100) + "%)" : ""));
      body.appendChild(delta);
    }
  }
  function legend(names) {
    var ul = document.createElement("ul");
    ul.className = "legend";
    names.forEach(function (name, i) {
      var li = document.createElement("li"), sw = document.createElement("span");
      sw.className = "swatch " + css(i);
      li.appendChild(sw);
      li.appendChild(document.createTextNode(name));
      ul.appendChild(li);
    });
    return ul;
  }
  function draw(body, spec, rows, width) {
    body.textContent = "";                                   // dashboard.js keeps the Data panel open across draws
    if (spec.type === "table") { body.appendChild(table(rows, list(spec.columns), units(spec))); return; }
    if (spec.type === "kpi") { kpi(body, spec, rows); return; }
    var W = Math.max(280, Math.round(width || 640)), shaped = aggregate(rows, spec);
    var svg = el("svg", { "class": "chart-svg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": spec.title || spec.type,
                          tabindex: "0" });                    // the arrows then go from mark to mark (dashboard_view.js)
    var draw = spec.type === "pie" ? pie : spec.type === "scatter" ? scatter : barOrLine;
    var names = draw(svg, spec, shaped.rows, shaped.ys, W);
    if (!shaped.rows.length) svg.appendChild(text(W / 2, H / 2, t("No data yet"), "middle", "empty"));
    if (spec.type !== "pie") axisTitles(svg, spec, W);
    body.appendChild(svg);
    if (names.length >= 2 || spec.type === "pie") body.appendChild(legend(names));
    var details = document.createElement("details"), summary = document.createElement("summary");
    details.className = "chart-data";
    summary.textContent = t("Data");
    details.appendChild(summary);
    details.appendChild(table(shaped.rows, [String(spec.x || "")].concat(shaped.ys).filter(Boolean), units(spec)));
    body.appendChild(details);
  }
  root.CarlEgidDashboardDraw = Object.freeze({ draw: draw, aggregate: aggregate, num: num, cell: cell, column: column,
                                                units: units });
})(window);
