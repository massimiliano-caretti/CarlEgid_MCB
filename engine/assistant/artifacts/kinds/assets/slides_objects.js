// The slides kind, a slide's charts and shapes drawn in the page (loaded with the editor's tools, kinds/slides_page.py):
// the same markup, to the character, as slides_draw.py (tested in node), and the same checks as slides_objects.py.
// Coordinates are slide units (1600 x 900); colours the theme's CSS variables; every text escaped.
//   CarlEgidSlideObjects.html(item)        a chart's <figure> or a shape's <div> (no cached html is read here)
//   CarlEgidSlideObjects.chart(kind, item) / .shape(kind, item)   a new or edited object checked (null: unknown kind)
//   CarlEgidSlideObjects.CHARTS / SHAPES / LINES / PAINTS        the kinds and the theme paints
//   CarlEgidSlideObjects.STACKING / AXES / rotation(value)       the stackable charts, those with axes, a rot checked
// Pure: runs in node for the tests.
(function (root) {
  "use strict";
  var CHARTS = ["column", "bar", "line", "pie", "donut"], SHAPES = ["rect", "rounded", "ellipse", "line", "arrow"];
  var LINES = { line: 1, arrow: 1 }, PAINTS = ["accent", "ink", "muted", "surface", "none"];
  var NAMED = { black: "#1a1714", white: "#ffffff", red: "#b91c1c", orange: "#c2410c", green: "#15803d", blue: "#1d4ed8",
                purple: "#7e22ce", grey: "#6b7280", gray: "#6b7280" };
  var MAX_ROWS = 30, MAX_SERIES = 6, MAX_CELL = 60, MAX_TEXT = 300, MAX_TITLE = 120, FONT_W = 12, PAD = 12, SERIES = 6;
  var STACKING = ["column", "bar"], AXES = ["column", "bar", "line"], MAX_AXIS_TITLE = 80, AXIS = 34;
  var PAINT_VARS = { accent: "var(--sl-accent)", ink: "var(--sl-ink)", muted: "var(--sl-ink-2)", surface: "var(--sl-surface)", none: "none" };
  var TEXT_ON = { accent: "var(--sl-on-accent)", ink: "var(--sl-bg)", muted: "var(--sl-bg)", surface: "var(--sl-ink)", none: "var(--sl-ink)" };
  var HEX = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/, NUMBER = /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$/;

  function round1(v) { return Math.floor(v * 10 + 0.5) / 10; }
  function num(v) { var r = round1(v); return Number.isInteger(r) ? String(r) : r.toFixed(1); }
  function number(text) { text = String(text).trim(); return NUMBER.test(text) ? Number(text) : null; }
  function e(text) {
    return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
  }
  function chars(text) { return Array.from(String(text)); }
  function short(text, size) { var c = chars(text); return c.length <= size ? String(text) : c.slice(0, size - 1).join("") + "…"; }
  function k(index) { return "sl-k" + (index % SERIES + 1); }
  function txt(x, y, value, anchor, css) {
    return '<text class="' + css + '" x="' + num(x) + '" y="' + num(y) + '" text-anchor="' + anchor + '">' + e(value) + "</text>";
  }
  function onColour(hex) {
    var h = hex.replace("#", "");
    if (h.length === 3) h = h.replace(/./g, function (c) { return c + c; });
    var lin = [0, 2, 4].map(function (i) { var c = parseInt(h.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); });
    var l = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    return (l + 0.05) / 0.05 > 1.05 / (l + 0.05) ? "#1a1714" : "#ffffff";
  }

  // ----- checks (slides_objects.py) ------------------------------------------------------------------------------
  function float(value, fallback) { var n = typeof value === "number" ? value : parseFloat(value); return isFinite(n) ? n : fallback; }
  function clamp(v, lo, hi) { return Math.min(Math.max(v, lo), hi); }
  function cell(value) { return value === null || value === undefined ? "" : chars(String(value).split(/\s+/).join(" ").trim()).slice(0, MAX_CELL).join(""); }
  function paint(value, fallback) {
    var text = String(value || "").trim().toLowerCase();
    if (PAINTS.indexOf(text) >= 0) return text;
    if (NAMED[text]) return NAMED[text];
    return HEX.test(text) ? text : fallback;
  }
  function box(item, line, size, at) {
    if (line) {
      var lx = round1(clamp(float(item.x, 30), 0, 100)), ly = round1(clamp(float(item.y, 50), 0, 100));
      var lw = round1(clamp(float(item.w, 40), -lx, 100 - lx)), lh = round1(clamp(float(item.h, 0), -ly, 100 - ly));
      if (!lw && !lh) lw = lx <= 90 ? 10 : -10;
      return { x: lx, y: ly, w: lw, h: lh };
    }
    size = size || [30, 20];
    var w = round1(clamp(float(item.w, size[0]), 1, 100)), h = round1(clamp(float(item.h, size[1]), 1, 100));
    return { x: round1(clamp(float(item.x, at ? at[0] : (100 - w) / 2), 0, 100 - w)),
             y: round1(clamp(float(item.y, at ? at[1] : (100 - h) / 2), 0, 100 - h)), w: w, h: h };
  }
  function rows(data) {
    var out = (Array.isArray(data) ? data : []).filter(Array.isArray).map(function (row) { return row.slice(0, 1 + MAX_SERIES).map(cell); });
    out = out.slice(0, 1).concat(out.slice(1).filter(function (row) { return row.some(function (c) { return c; }); }).slice(0, MAX_ROWS));
    var width = out.reduce(function (m, row) { return Math.max(m, row.length); }, 0);
    return out.map(function (row) { while (row.length < width) row.push(""); return row; });
  }
  function stacking(value) {
    var text = String(value !== undefined && value !== null ? value : "").trim().toLowerCase().replace(/%+$/, "");
    if (["", "no", "false", "0", "none", "off", "side"].indexOf(text) >= 0) return "";
    return ["100", "percent", "full"].indexOf(text) >= 0 ? "percent" : "normal";
  }
  function rotation(value) {
    var v = float(value, 0), turned = round1(((v % 360) + 360) % 360);
    return turned >= 360 ? 0 : turned;
  }
  function lineText(value, size) { return chars(String(value || "").split(/\s+/).join(" ").trim()).slice(0, size).join(""); }
  function chart(kind, item) {
    if (CHARTS.indexOf(kind) < 0) return null;
    var made = box(item || {}, false, [80, 64], [10, 26]);
    made = { chart: kind, x: made.x, y: made.y, w: made.w, h: made.h };
    made.title = String(item.title || "").split(/\s+/).join(" ").trim().slice(0, MAX_TITLE);
    var stack = STACKING.indexOf(kind) >= 0 ? stacking(item.stacked) : "";
    if (stack) made.stacked = stack;
    ["x_title", "y_title"].forEach(function (key) {
      var found = AXES.indexOf(kind) >= 0 ? lineText(item[key], MAX_AXIS_TITLE) : "";
      if (found) made[key] = found;
    });
    made.data = rows(item.data);
    return built(made, item);
  }
  function built(made, item) {           // comes in by a click in the presentation (slides_motion.py)
    if (item.build === "appear" || item.build === "fade" || item.build === "fly") made.build = item.build;
    return made;
  }
  function shape(kind, item) {
    if (SHAPES.indexOf(kind) < 0) return null;
    var line = !!LINES[kind], made = box(item || {}, line);
    made = { shape: kind, x: made.x, y: made.y, w: made.w, h: made.h };
    made.fill = line ? "none" : paint(item.fill, "accent");
    made.stroke = paint(item.stroke, line ? "ink" : "none");
    made.text = line ? "" : String(item.text || "").replace(/\r/g, "").slice(0, MAX_TEXT).trim();
    var turned = line ? 0 : rotation(item.rot);
    if (turned) made.rot = turned;
    return built(made, item);
  }

  // ----- the chart (slides_draw.py) -------------------------------------------------------------------------------
  function r10(v) { return Math.floor(v * 1e10 + 0.5) / 1e10; }
  function ticks(low, high) {
    if (low === high) { if (low) { low -= 1; high += 1; } else { low = 0; high = 1; } }
    var step = (high - low) / 5, power = Math.pow(10, Math.floor(Math.log10(step)));
    step = [1, 2, 2.5, 5, 10].map(function (f) { return power * f; }).filter(function (s) { return s >= step; })[0];
    var value = Math.floor(low / step) * step, out = [];
    while (value <= high + step * 1e-9) { out.push(r10(value)); value += step; }
    if (out[out.length - 1] < high) out.push(r10(value));
    return out;
  }
  function decimals(v) {
    var text = (Math.floor(v * 100 + 0.5) / 100).toFixed(2);
    if (text.indexOf(".") >= 0) text = text.replace(/0+$/, "").replace(/\.$/, "");
    return text === "-0" || text === "" ? "0" : text;
  }
  function tickText(v) {
    var a = Math.abs(v), units = [[1e9, "G"], [1e6, "M"], [1e3, "k"]];
    for (var i = 0; i < units.length; i++) if (a >= units[i][0]) return decimals(v / units[i][0]) + units[i][1];
    return decimals(v);
  }
  function legend(entries, width, height) {
    var placed = [], x = PAD, row = 0;
    entries.forEach(function (entry) {
      var label = short(entry[0], 20), size = 30 + chars(label).length * FONT_W + 18;
      if (x > PAD && x + size > width - PAD) { row += 1; x = PAD; }
      placed.push([x, row, label, entry[1]]);
      x += size;
    });
    var count = entries.length ? row + 1 : 0, parts = [];
    placed.forEach(function (p) {
      var middle = height - PAD - (count - p[1]) * 32 + 16;
      parts.push('<rect class="lg ' + k(p[3]) + '" x="' + num(p[0]) + '" y="' + num(middle - 9) + '" width="18" height="18" rx="4"/>');
      parts.push(txt(p[0] + 26, middle + 8, p[2], "start", "t"));
    });
    return [parts, count * 32];
  }
  function domain(series, zero) {
    var values = [].concat.apply([], series).filter(function (v) { return v !== null; });
    var low = values.length ? Math.min.apply(null, values) : 0, high = values.length ? Math.max.apply(null, values) : 1;
    if (zero) { low = Math.min(low, 0); high = Math.max(high, 0); }
    return ticks(low, high);
  }
  function tip(name, category, raw) { return "<title>" + e(name) + " · " + e(category) + ": " + e(raw) + "</title>"; }
  function stacks(series, percent) {          // each value's [start, end], stacked per category (slides_draw._stacks)
    var spans = series.map(function (values) { return values.map(function () { return null; }); });
    for (var at = 0; at < (series.length ? series[0].length : 0); at++) {
      var total = 0, up = 0, down = 0;
      series.forEach(function (values) { if (values[at] !== null) total += Math.abs(values[at]); });
      for (var s = 0; s < series.length; s++) {
        var v = series[s][at];
        if (v === null) continue;
        if (percent) v = total ? v / total * 100 : 0;
        if (v >= 0) { spans[s][at] = [up, up + v]; up = up + v; } else { spans[s][at] = [down + v, down]; down = down + v; }
      }
    }
    return spans;
  }
  function scale(item, series, zero) {
    if (!item.stacked) {
      return [domain(series, zero), series.map(function (values) { return values.map(function (v) { return v === null ? null : [0, v]; }); }), tickText];
    }
    var spans = stacks(series, item.stacked === "percent"), ends = spans.map(function (values) {
      return [].concat.apply([], values.filter(function (span) { return span !== null; }));
    });
    return [domain(ends, true), spans, item.stacked === "percent" ? function (v) { return tickText(v) + "%"; } : tickText];
  }
  function raw(item, body, s, at, spans) {
    var written = body[at][s + 1];
    if (item.stacked !== "percent") return written;
    var span = spans[s][at], share = span[0] >= 0 ? span[1] - span[0] : span[0] - span[1];
    return written + " (" + Math.floor(share + 0.5) + "%)";
  }
  function axisTitles(item, x0, x1, y0, y1) {
    var parts = [];
    if (item.x_title) parts.push(txt((x0 + x1) / 2, y1 + 28 + 30, item.x_title, "middle", "at"));
    if (item.y_title) {
      var x = PAD + 22, y = (y0 + y1) / 2;
      parts.push('<text class="at" x="' + num(x) + '" y="' + num(y) + '" text-anchor="middle" transform="rotate(-90 ' + num(x) + " " + num(y) + ')">' + e(item.y_title) + "</text>");
    }
    return parts;
  }
  function shapeData(item) {
    var header = item.data[0], body = item.data.slice(1), names = header.slice(1);
    return { body: body, names: names, categories: body.map(function (r) { return r[0]; }),
             series: names.map(function (_, s) { return body.map(function (r) { return number(r[s + 1]); }); }) };
  }
  function columns(kind, item, top, bottom, width) {
    var d = shapeData(item), scaled = scale(item, d.series, kind === "column"), marks = scaled[0], spans = scaled[1], label = scaled[2];
    var low = marks[0], high = marks[marks.length - 1];
    var x0 = PAD + (item.y_title ? AXIS : 0) + Math.max.apply(null, marks.map(function (m) { return label(m).length; })) * FONT_W + 14;
    var x1 = width - PAD, y0 = top + 8, y1 = Math.max(bottom - 34 - (item.x_title ? AXIS : 0), y0 + 20), parts = [];
    function y(v) { return y1 - (v - low) / ((high - low) || 1) * (y1 - y0); }
    marks.forEach(function (m) {
      parts.push('<line class="g" x1="' + num(x0) + '" x2="' + num(x1) + '" y1="' + num(y(m)) + '" y2="' + num(y(m)) + '"/>');
      parts.push(txt(x0 - 8, y(m) + 7, label(m), "end", "t"));
    });
    parts = parts.concat(axisTitles(item, x0, x1, y0, y1));
    var count = d.categories.length, band = (x1 - x0) / Math.max(count, 1);
    var every = count ? Math.ceil(count / Math.max(1, Math.floor((x1 - x0) / 90))) : 1;
    d.categories.forEach(function (name, at) { if (at % every === 0) parts.push(txt(x0 + band * (at + 0.5), y1 + 28, short(name, 12), "middle", "t")); });
    var base = low <= 0 && 0 <= high ? y(0) : y1, many = d.series.length, stacked = !!item.stacked;
    d.series.forEach(function (values, s) {
      if (kind === "column") {
        var each = band * 0.76 / (stacked ? 1 : Math.max(many, 1));
        values.forEach(function (v, at) {
          if (v === null) return;
          var left = x0 + band * at + band * 0.12 + (stacked ? 0 : s * each);
          var start = stacked ? y(spans[s][at][0]) : base, end = stacked ? y(spans[s][at][1]) : y(v);
          parts.push('<rect class="b ' + k(s) + '" x="' + num(left) + '" y="' + num(Math.min(start, end)) + '" width="' +
            num(Math.max(1, each - (many > 1 && !stacked ? 2 : 0))) + '" height="' + num(Math.abs(end - start)) + '">' +
            tip(d.names[s], d.categories[at], raw(item, d.body, s, at, spans)) + "</rect>");
        });
        return;
      }
      var points = [];
      values.forEach(function (v, at) { if (v !== null) points.push([x0 + band * (at + 0.5), y(v), at]); });
      if (points.length > 1) parts.push('<polyline class="ln ' + k(s) + '" points="' + points.map(function (p) { return num(p[0]) + "," + num(p[1]); }).join(" ") + '"/>');
      points.forEach(function (p) {
        parts.push('<circle class="dt ' + k(s) + '" cx="' + num(p[0]) + '" cy="' + num(p[1]) + '" r="6">' + tip(d.names[s], d.categories[p[2]], d.body[p[2]][s + 1]) + "</circle>");
      });
    });
    parts.push('<line class="ax" x1="' + num(x0) + '" x2="' + num(x1) + '" y1="' + num(base) + '" y2="' + num(base) + '"/>');
    return parts;
  }
  function bars(item, top, bottom, width) {
    var d = shapeData(item), scaled = scale(item, d.series, true), marks = scaled[0], spans = scaled[1], label = scaled[2];
    var low = marks[0], high = marks[marks.length - 1];
    var longest = d.categories.length ? Math.max.apply(null, d.categories.map(function (c) { return chars(short(c, 16)).length; })) : 1;
    var x0 = PAD + (item.y_title ? AXIS : 0) + Math.min(width * 0.35, longest * FONT_W + 16), x1 = width - PAD - 8, y0 = top + 4;
    var y1 = Math.max(bottom - 34 - (item.x_title ? AXIS : 0), y0 + 20), parts = [];
    function x(v) { return x0 + (v - low) / ((high - low) || 1) * (x1 - x0); }
    marks.forEach(function (m) {
      parts.push('<line class="g" x1="' + num(x(m)) + '" x2="' + num(x(m)) + '" y1="' + num(y0) + '" y2="' + num(y1) + '"/>');
      parts.push(txt(x(m), y1 + 28, label(m), "middle", "t"));
    });
    parts = parts.concat(axisTitles(item, x0, x1, y0, y1));
    var band = (y1 - y0) / Math.max(d.categories.length, 1);
    d.categories.forEach(function (name, at) { parts.push(txt(x0 - 10, y0 + band * (at + 0.5) + 8, short(name, 16), "end", "t")); });
    var base = low <= 0 && 0 <= high ? x(0) : x0, many = d.series.length, stacked = !!item.stacked;
    var each = band * 0.76 / (stacked ? 1 : Math.max(many, 1));
    d.series.forEach(function (values, s) {
      values.forEach(function (v, at) {
        if (v === null) return;
        var start = stacked ? x(spans[s][at][0]) : base, end = stacked ? x(spans[s][at][1]) : x(v);
        parts.push('<rect class="b ' + k(s) + '" x="' + num(Math.min(start, end)) + '" y="' + num(y0 + band * at + band * 0.12 + (stacked ? 0 : s * each)) + '" width="' +
          num(Math.abs(end - start)) + '" height="' + num(Math.max(1, each - (many > 1 && !stacked ? 2 : 0))) + '">' + tip(d.names[s], d.categories[at], raw(item, d.body, s, at, spans)) + "</rect>");
      });
    });
    parts.push('<line class="ax" x1="' + num(base) + '" x2="' + num(base) + '" y1="' + num(y0) + '" y2="' + num(y1) + '"/>');
    return parts;
  }
  function pie(item, top, bottom, width) {
    var body = item.data.slice(1), slices = [], total = 0;
    body.forEach(function (row, at) { var v = row.length > 1 ? number(row[1]) : null; if (v !== null && v > 0) slices.push([at, v]); });
    slices.forEach(function (s) { total += s[1]; });
    var cx = width / 2, cy = (top + bottom) / 2, radius = Math.max(8, Math.min(width - 2 * PAD, bottom - top) / 2 - 4);
    var inner = item.chart === "donut" ? radius * 0.58 : 0, parts = [], angle = -Math.PI / 2;
    function at(r, a) { return num(cx + r * Math.cos(a)) + "," + num(cy + r * Math.sin(a)); }
    for (var i = 0; i < slices.length; i++) {
      var index = slices[i][0], v = slices[i][1];
      var title = "<title>" + e(body[index][0]) + ": " + e(body[index][1]) + " (" + Math.floor(v / total * 100 + 0.5) + "%)</title>";
      if (slices.length === 1) {
        var ring = "M" + num(cx - radius) + "," + num(cy) + "a" + num(radius) + "," + num(radius) + " 0 1 0 " + num(2 * radius) + ",0" +
          "a" + num(radius) + "," + num(radius) + " 0 1 0 " + num(-2 * radius) + ",0Z";
        if (inner) ring += "M" + num(cx - inner) + "," + num(cy) + "a" + num(inner) + "," + num(inner) + " 0 1 0 " + num(2 * inner) + ",0" +
          "a" + num(inner) + "," + num(inner) + " 0 1 0 " + num(-2 * inner) + ",0Z";
        parts.push('<path class="pc ' + k(index) + '" fill-rule="evenodd" d="' + ring + '">' + title + "</path>");
        break;
      }
      var sweep = v / total * 2 * Math.PI, start = angle, large = sweep > Math.PI ? 1 : 0;
      angle = angle + sweep;
      var path = inner
        ? "M" + at(radius, start) + "A" + num(radius) + "," + num(radius) + " 0 " + large + " 1 " + at(radius, angle) +
          "L" + at(inner, angle) + "A" + num(inner) + "," + num(inner) + " 0 " + large + " 0 " + at(inner, start) + "Z"
        : "M" + num(cx) + "," + num(cy) + "L" + at(radius, start) + "A" + num(radius) + "," + num(radius) + " 0 " + large + " 1 " + at(radius, angle) + "Z";
      parts.push('<path class="pc ' + k(index) + '" d="' + path + '">' + title + "</path>");
    }
    return parts;
  }
  function summary(item) {
    var header = item.data.length ? item.data[0] : [], body = item.data.slice(1);
    var said = body.map(function (row) {
      return row[0] + ": " + header.slice(1).map(function (name, s) { return (name + " " + row[s + 1]).trim(); }).join(", ");
    }).join("; ");
    return [item.title, said].filter(Boolean).join(". ");
  }
  function chartSvg(item) {
    var width = num(item.w * 16), height = num(item.h * 9), wide = +width, high = +height, parts = [], top = PAD;
    if (item.title) { parts.push(txt(wide / 2, PAD + 24, item.title, "middle", "ct")); top = PAD + 40; }
    var data = item.data, isPie = item.chart === "pie" || item.chart === "donut", body = data.slice(1), entries = [];
    if (isPie) body.forEach(function (row, at) { if (row.length > 1 && (number(row[1]) || 0) > 0) entries.push([row[0], at]); });
    else if (data.length && data[0].length > 2) entries = data[0].slice(1).map(function (name, at) { return [name, at]; });
    var made = legend(entries, wide, high), bottom = high - PAD - made[1];
    if (data.length && data[0].length > 1 && body.length) {
      var drawn = isPie ? pie(item, top, bottom, wide) : item.chart === "bar" ? bars(item, top, bottom, wide) : columns(item.chart, item, top, bottom, wide);
      parts = parts.concat(drawn, made[0]);
    }
    return '<svg viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="' + e(summary(item)) + '">' + parts.join("") + "</svg>";
  }

  // ----- shapes ---------------------------------------------------------------------------------------------------
  function place(item) { return "left:" + num(item.x) + "%;top:" + num(item.y) + "%;width:" + num(item.w) + "%;height:" + num(item.h) + "%"; }
  function paintVar(value) { return PAINT_VARS[value] || value; }
  function shapeHtml(item) {
    var kind = item.shape, stroke = paintVar(item.stroke);
    if (LINES[kind]) {
      var x1 = item.x * 16, y1 = item.y * 9, x2 = (item.x + item.w) * 16, y2 = (item.y + item.h) * 9;
      var dx = x2 - x1, dy = y2 - y1, length = Math.sqrt(dx * dx + dy * dy), head = "", ex = x2, ey = y2;
      if (kind === "arrow" && length > 0) {
        var ux = dx / length, uy = dy / length, size = Math.min(26, length / 2), half;
        ex = x2 - ux * size; ey = y2 - uy * size; half = size * 0.5;
        head = '<polygon points="' + num(x2) + "," + num(y2) + " " + num(ex - uy * half) + "," + num(ey + ux * half) + " " +
          num(ex + uy * half) + "," + num(ey - ux * half) + '"/>';
      }
      return '<div class="sl-obj sl-line" data-obj="' + kind + '" style="--s:' + stroke + '"><svg viewBox="0 0 1600 900" aria-hidden="true"><line x1="' +
        num(x1) + '" y1="' + num(y1) + '" x2="' + num(ex) + '" y2="' + num(ey) + '"/>' + head + "</svg></div>";
    }
    var width = +num(item.w * 16), height = +num(item.h * 9), fill = item.fill, ink = TEXT_ON[fill] || onColour(fill), drawn;
    var turned = item.rot ? ";transform:rotate(" + num(item.rot) + "deg)" : "";
    if (kind === "ellipse") {
      drawn = '<ellipse cx="' + num(width / 2) + '" cy="' + num(height / 2) + '" rx="' + num(Math.max(0, width / 2 - 2)) + '" ry="' + num(Math.max(0, height / 2 - 2)) + '"/>';
    } else {
      drawn = '<rect x="2" y="2" width="' + num(Math.max(0, width - 4)) + '" height="' + num(Math.max(0, height - 4)) + '"' +
        (kind === "rounded" ? ' rx="' + num(Math.min(width, height) * 0.18) + '"' : "") + "/>";
    }
    var words = item.text ? '<span class="sl-shape-text">' + e(item.text) + "</span>" : "";
    return '<div class="sl-obj sl-shape" data-obj="' + kind + '" style="' + place(item) + ";--f:" + paintVar(fill) + ";--s:" + stroke + ";--t:" + ink + turned +
      '"><svg viewBox="0 0 ' + num(width) + " " + num(height) + '" preserveAspectRatio="none" aria-hidden="true">' + drawn + "</svg>" + words + "</div>";
  }
  function html(item) {
    if (item.chart) return '<figure class="sl-obj sl-chart" data-obj="' + item.chart + '" style="' + place(item) + '">' + chartSvg(item) + "</figure>";
    return shapeHtml(item);
  }

  var api = { html: html, chart: chart, shape: shape, number: number, num: num, rotation: rotation, CHARTS: CHARTS, SHAPES: SHAPES,
              LINES: LINES, PAINTS: PAINTS, NAMED: NAMED, MAX_ROWS: MAX_ROWS, MAX_SERIES: MAX_SERIES, STACKING: STACKING, AXES: AXES };
  root.CarlEgidSlideObjects = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
