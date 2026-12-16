// The infographic drawn in the page from its data (kinds/infographic.py and infographic_charts.py draw the same
// thing on the engine): only the editor loads it (assets/infographic_edit.js, for the owner or an editor), to show
// the infographic again as it is typed. The data is first cleaned as infographic_text.normalize cleans it, so what
// the preview shows is what is saved and what the engine draws (the same blocks, numbers, percentages, ticks).
//   CarlEgidInfographic.clean(raw)         the data as infographic_text.normalize returns it
//   CarlEgidInfographic.draw(data, colour) the <article class="ig"> of kinds/infographic.py render_page
//   CarlEgidInfographic.number(text)       a number typed in a field ("1.234,5", "42%"), else null
// It never builds markup from text: every text goes in as text.
(function (root) {
  "use strict";
  var TYPES = ["stats", "bars", "share", "pie", "donut", "line", "pictogram", "steps", "quote", "facts", "text"];
  var PARTS = ["bars", "share", "pie", "donut"];
  var ICONS = ["person", "drop", "leaf", "house", "car", "heart", "star", "circle"];
  var ACCENTS = ["blue", "green", "orange", "violet", "pink", "teal", "red", "amber"];
  var SERIES = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)", "var(--s7)", "var(--s8)"];
  var NAMED = { blue: "var(--s1)", orange: "var(--s2)", green: "var(--s3)", amber: "var(--s4)", pink: "var(--s5)",
                teal: "var(--s6)", violet: "var(--s7)", red: "var(--s8)" };
  var MAX_ICONS = 100, MAX_BLOCKS = 40, MAX_ITEMS = 24, MAX_TEXT = 1200, MAX_SHORT = 160;
  var CELL = 30, ICON_SCALE = 1.4;
  var LINE_SIZES = { wide: [640, 280, 13, 12, 8], narrow: [340, 250, 12, 6, 5] };
  var SVG = "http://www.w3.org/2000/svg";
  var HEX = /^#[0-9a-fA-F]{3,8}$/;

  // ----- cleaning: infographic_text.py -----------------------------------------------------------------------------
  function chars(text) { return Array.from(text); }
  function text(value, limit) {
    if (value === null || value === undefined || value === "" || typeof value === "object") return "";
    return chars(String(value).split(/\s+/).filter(Boolean).join(" ")).slice(0, limit || MAX_SHORT).join("");
  }
  function number(value) {
    if (typeof value === "boolean") return null;
    if (typeof value === "number") return isFinite(value) ? value : null;
    var raw = String(value === null || value === undefined ? "" : value).replace(/[\s '’]/g, "");
    var found = /[-+]?[\d.,]*\d/.exec(raw);
    if (!found) return null;
    var digits = found[0], comma = digits.lastIndexOf(","), dot = digits.lastIndexOf(".");
    if (comma >= 0 && dot >= 0) digits = comma > dot ? digits.replace(/\./g, "").replace(",", ".") : digits.replace(/,/g, "");
    else if (comma >= 0) digits = /,\d{3}$/.test(digits) && digits.split(",").length > 2 ? digits.replace(/,/g, "") : digits.replace(",", ".");
    else if ((digits.match(/\./g) || []).length > 1) digits = digits.replace(/\./g, "");
    var out = parseFloat(digits);
    return isFinite(out) ? out : null;
  }
  // Python's round(): halves to the even neighbour
  function pyRound(x) {
    var r = Math.round(x);
    return Math.abs(x % 1) === 0.5 ? 2 * Math.round(x / 2) : r;
  }
  function accent(value) {
    var name = text(value, 20).toLowerCase();
    return ACCENTS.indexOf(name) >= 0 || HEX.test(name) ? name : "blue";
  }
  function pictogram(value, total, label, icon) {
    var lit = number(value), whole = total === null || total === undefined || total === "" ? 10 : number(total);
    if (lit === null || whole === null || whole <= 0) return null;
    whole = Math.min(MAX_ICONS, pyRound(whole));
    if (whole <= 0) return null;
    var name = text(icon, 20).toLowerCase();
    return { value: Math.min(Math.max(lit, 0), whole), total: whole, label: text(label),
             icon: ICONS.indexOf(name) >= 0 ? name : "person" };
  }
  function items(kind, given) {
    var found = [];
    (Array.isArray(given) ? given : []).forEach(function (raw) {
      if (!raw || typeof raw !== "object") return;
      var label = text(raw.label);
      if (kind === "stats") {
        var value = text(raw.value, 24);
        if (value || label) found.push({ value: value, label: label, note: text(raw.note) });
      } else if (PARTS.indexOf(kind) >= 0) {
        var part = number(raw.value);
        if (label && part !== null && part >= 0) found.push({ label: label, value: part });
      } else if (kind === "line") {
        var point = number(raw.value);
        if (label && point !== null) found.push({ label: label, value: point });
      } else if (kind === "pictogram") {
        var item = pictogram(raw.value, raw.total, label, raw.icon);
        if (item) found.push(item);
      } else if (kind === "steps") {
        var title = text(raw.title), body = text(raw.text, MAX_TEXT);
        if (title || body) found.push({ title: title, text: body });
      } else if (kind === "facts") {
        var fact = text(raw.text, MAX_TEXT);
        if (fact) found.push({ text: fact });
      }
    });
    return found.slice(0, MAX_ITEMS);
  }
  function block(raw) {
    var kind = String(raw.type || "");
    if (TYPES.indexOf(kind) < 0) return null;
    var out = { type: kind, title: text(raw.title) };
    if (kind === "quote" || kind === "text") {
      var body = text(raw.text, MAX_TEXT);
      if (!body) return null;
      out.text = body;
      out.by = text(raw.by);
      return out;
    }
    var found = items(kind, raw.items);
    if (!found.length) return null;
    out.items = found;
    out.unit = text(raw.unit, 12);
    return out;
  }
  function clean(raw) {
    raw = raw || {};
    var blocks = (Array.isArray(raw.blocks) ? raw.blocks : []).map(block).filter(Boolean).slice(0, MAX_BLOCKS);
    return { title: text(raw.title), subtitle: text(raw.subtitle, MAX_TEXT), accent: accent(raw.accent),
             source: text(raw.source, MAX_TEXT), blocks: blocks };
  }

  // ----- drawing: infographic.py and infographic_charts.py ----------------------------------------------------------
  function el(tag, cls, content) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (content !== undefined && content !== null) node.textContent = content;
    return node;
  }
  function svg(tag, attrs, content) {
    var node = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    if (content !== undefined && content !== null) node.textContent = content;
    return node;
  }
  function titled(node, words) { node.appendChild(svg("title", {}, words)); return node; }
  function group(digits) {
    var negative = digits.charAt(0) === "-", parts = (negative ? digits.slice(1) : digits).split(".");
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return (negative ? "-" : "") + parts.join(".");
  }
  function amount(value, unit) {
    unit = unit || "";
    var shown = value % 1 ? group(value.toFixed(2)).replace(/0+$/, "").replace(/\.$/, "") : group(value.toFixed(0));
    return shown + (unit === "%" || unit === "‰" ? unit : unit ? " " + unit : "");
  }
  function percent(value, total) {
    var share = total ? 100 * value / total : 0;
    return share > 0 && share < 1 ? share.toFixed(1) + "%" : pyRound(share) + "%";
  }
  function shareItems(list) {
    if (list.length <= SERIES.length) return list;
    var rest = list.slice(SERIES.length - 1).reduce(function (sum, item) { return sum + item.value; }, 0);
    return list.slice(0, SERIES.length - 1).concat([{ label: "Other", value: rest }]);
  }
  function stats(b) {
    var box = el("div", "ig-stats");
    b.items.forEach(function (item) {
      var cell = el("div", "ig-stat");
      cell.appendChild(el("strong", "", item.value));
      cell.appendChild(el("span", "", item.label));
      if (item.note) cell.appendChild(el("small", "", item.note));
      box.appendChild(cell);
    });
    return [box];
  }
  function bars(b) {
    var top = Math.max.apply(null, [0].concat(b.items.map(function (item) { return item.value; }))) || 1;
    var box = el("div", "ig-bars");
    box.setAttribute("role", "list");
    b.items.forEach(function (item, index) {
      var row = el("div", "ig-row"), track = el("span", "ig-track"), fill = el("span", "ig-fill");
      row.appendChild(el("span", "ig-label", item.label));
      fill.style.setProperty("--w", (100 * item.value / top).toFixed(2) + "%");
      fill.style.setProperty("--d", index * 70 + "ms");
      track.appendChild(fill);
      row.appendChild(track);
      row.appendChild(el("span", "ig-value", amount(item.value, b.unit)));
      box.appendChild(row);
    });
    return [box];
  }
  function share(b) {
    var list = shareItems(b.items), total = list.reduce(function (sum, item) { return sum + item.value; }, 0) || 1;
    var bar = el("div", "ig-share"), legend = el("ul", "ig-legend");
    bar.setAttribute("aria-hidden", "true");
    list.forEach(function (item, index) {
      var part = el("span");
      part.style.setProperty("--w", (100 * item.value / total).toFixed(2) + "%");
      part.style.setProperty("--c", SERIES[index % SERIES.length]);
      part.title = item.label;
      bar.appendChild(part);
      var row = el("li"), swatch = el("i");
      swatch.style.setProperty("--c", SERIES[index % SERIES.length]);
      row.appendChild(swatch);
      row.appendChild(document.createTextNode(item.label + " "));
      row.appendChild(el("b", "", pyRound(100 * item.value / total) + "%"));
      legend.appendChild(row);
    });
    return [bar, legend];
  }
  function pie(b, donut) {
    var list = shareItems(b.items), total = list.reduce(function (sum, item) { return sum + item.value; }, 0) || 1;
    var radius = donut ? 70 : 45, width = donut ? 40 : 90, gap = list.length > 1 ? 0.35 : 0, start = 0;
    var said = list.map(function (item) { return item.label + ": " + amount(item.value, b.unit) + " (" + percent(item.value, total) + ")"; }).join(", ");
    var picture = svg("svg", { "class": "ig-pie-svg", viewBox: "-100 -100 200 200", role: "img", "aria-label": said });
    titled(picture, b.title || said);
    var turn = svg("g", { transform: "rotate(-90)" });
    list.forEach(function (item, index) {
      var part = 100 * item.value / total;
      if (part > 0) {
        var slice = svg("circle", { "class": "ig-slice", r: String(radius), pathLength: "100",
                                    "stroke-dasharray": Math.max(part - gap, 0.1).toFixed(3) + " 100",
                                    "stroke-dashoffset": (-start).toFixed(3) });
        slice.style.stroke = SERIES[index];
        slice.style.strokeWidth = String(width);
        titled(slice, item.label + ": " + amount(item.value, b.unit) + " (" + percent(item.value, total) + ")");
        turn.appendChild(slice);
      }
      start += part;
    });
    picture.appendChild(turn);
    if (donut && list.length) {
      var top = list.reduce(function (best, item) { return item.value > best.value ? item : best; }, list[0]);
      var name = chars(top.label).length <= 16 ? top.label : chars(top.label).slice(0, 15).join("") + "…";
      picture.appendChild(svg("text", { "class": "ig-donut-n", y: "4", "text-anchor": "middle" }, percent(top.value, total)));
      picture.appendChild(svg("text", { "class": "ig-donut-l", y: "30", "text-anchor": "middle" }, name));
    }
    var legend = el("ul", "ig-legend ig-legend-list");
    list.forEach(function (item, index) {
      var row = el("li"), swatch = el("i");
      swatch.style.setProperty("--c", SERIES[index]);
      row.appendChild(swatch);
      row.appendChild(document.createTextNode(item.label + " "));
      row.appendChild(el("b", "", percent(item.value, total)));
      if (b.unit) { row.appendChild(document.createTextNode(" ")); row.appendChild(el("small", "", amount(item.value, b.unit))); }
      legend.appendChild(row);
    });
    var box = el("div", "ig-pie");
    box.appendChild(picture);
    box.appendChild(legend);
    return [box];
  }
  function ticks(low, high, count) {
    count = count || 4;
    if (high === low) { var h = high, l = low; high = h + (Math.abs(h) || 1); low = l - (Math.abs(l) || 1) * (l < 0 ? 1 : 0); }
    var raw = (high - low) / count, power = Math.pow(10, Math.floor(Math.log10(raw))), step = 0;
    [1, 2, 2.5, 5, 10].some(function (factor) { if (power * factor >= raw) { step = power * factor; return true; } return false; });
    var value = Math.floor(low / step) * step, out = [];
    while (value < high + step * 0.999 && out.length < 12) { out.push(Math.round(value * 1e10) / 1e10); value += step; }
    return out;
  }
  function lineSvg(b, size) {
    var spec = LINE_SIZES[size], width = spec[0], height = spec[1], font = spec[2], mostValues = spec[3], mostLabels = spec[4];
    var list = b.items, values = list.map(function (item) { return item.value; });
    var marks = ticks(Math.min(Math.min.apply(null, values), 0), Math.max(Math.max.apply(null, values), 0));
    var low = marks[0], high = marks[marks.length - 1], unit = b.unit, short = unit === "%" || unit === "‰" ? unit : "";
    var left = 12 + font * 0.62 * Math.max.apply(null, marks.map(function (tick) { return chars(amount(tick, short)).length; }));
    var right = 18, top = 26, bottom = 34, span = Math.max(list.length - 1, 1);
    function x(index) { return left + (width - left - right) * (list.length > 1 ? index / span : 0.5); }
    function y(value) { return top + (height - top - bottom) * (1 - (value - low) / ((high - low) || 1)); }
    var said = list.map(function (item) { return item.label + ": " + amount(item.value, unit); }).join(", ");
    var picture = svg("svg", { "class": "ig-line-svg ig-line-" + size, viewBox: "0 0 " + width + " " + height, role: "img",
                               "aria-label": said });
    picture.style.fontSize = font + "px";
    titled(picture, b.title || said);
    marks.forEach(function (tick) {
      picture.appendChild(svg("line", { "class": "ig-grid" + (tick === 0 ? " ig-zero" : ""), x1: left.toFixed(1),
                                        x2: String(width - right), y1: y(tick).toFixed(1), y2: y(tick).toFixed(1) }));
      picture.appendChild(svg("text", { "class": "ig-tick", x: (left - 8).toFixed(1), y: (y(tick) + font * 0.35).toFixed(1),
                                        "text-anchor": "end" }, amount(tick, short)));
    });
    var points = list.map(function (item, index) { return [x(index), y(item.value)]; });
    var path = "M" + points.map(function (p) { return p[0].toFixed(1) + " " + p[1].toFixed(1); }).join(" L");
    var base = y(Math.min(Math.max(0, low), high));
    picture.appendChild(svg("path", { "class": "ig-area", d: path + " L" + points[points.length - 1][0].toFixed(1) + " " +
                                      base.toFixed(1) + " L" + points[0][0].toFixed(1) + " " + base.toFixed(1) + " Z" }));
    picture.appendChild(svg("path", { "class": "ig-path", d: path, pathLength: "1" }));
    points.forEach(function (p, index) {
      var dot = svg("circle", { "class": "ig-dot", cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: size === "wide" ? "4.5" : "3.5" });
      dot.style.setProperty("--k", String(index));
      picture.appendChild(titled(dot, list[index].label + ": " + amount(list[index].value, unit)));
    });
    var peak = values.indexOf(Math.max.apply(null, values)), marked = [];
    if (list.length <= mostValues) list.forEach(function (item, index) { marked.push(index); });
    else marked = [0, peak, list.length - 1].filter(function (v, i, all) { return all.indexOf(v) === i; }).sort(function (a, b2) { return a - b2; });
    marked.forEach(function (index) {
      var attrs = { "class": "ig-v", y: (points[index][1] - 10).toFixed(1) };
      if (list.length > 1 && index === 0) { attrs.x = (points[0][0] + 5).toFixed(1); attrs["text-anchor"] = "start"; }
      else if (list.length > 1 && index === list.length - 1) { attrs.x = (points[index][0] - 5).toFixed(1); attrs["text-anchor"] = "end"; }
      else { attrs.x = points[index][0].toFixed(1); attrs["text-anchor"] = "middle"; }
      picture.appendChild(svg("text", attrs, amount(list[index].value, short)));
    });
    var every = Math.max(1, Math.ceil(list.length / mostLabels)), shown = [];
    for (var at = 0; at < list.length; at += every) shown.push(at);
    if (shown[shown.length - 1] !== list.length - 1) {
      if (list.length - 1 - shown[shown.length - 1] < every / 2 && shown.length > 1) shown.pop();
      shown.push(list.length - 1);
    }
    shown.forEach(function (index) {
      picture.appendChild(svg("text", { "class": "ig-x", x: x(index).toFixed(1), y: String(height - 10), "text-anchor": "middle" },
                              chars(list[index].label).slice(0, 14).join("")));
    });
    return picture;
  }
  function line(b) {
    var box = el("div", "ig-line"), unit = b.unit && b.unit !== "%" && b.unit !== "‰" ? b.unit : "";
    if (unit) box.appendChild(el("p", "ig-unit", unit));
    box.appendChild(lineSvg(b, "wide"));
    box.appendChild(lineSvg(b, "narrow"));
    return [box];
  }
  function pictograms(b, number_) {
    var box = el("div", "ig-pictos");
    b.items.forEach(function (item, index) {
      var total = Math.trunc(item.total), columns = Math.min(total, 10), lines = Math.ceil(total / columns);
      var said = amount(item.value) + "/" + amount(item.total) + (item.label ? ": " + item.label : "");
      var width = columns * CELL - 6, height = lines * CELL - 6;
      var picture = svg("svg", { "class": "ig-icons", viewBox: "0 0 " + width + " " + height, width: String(Math.round(width * ICON_SCALE)),
                                 role: "img", "aria-label": said });
      titled(picture, said);
      for (var at = 0; at < total; at++) {
        var px = String((at % columns) * CELL), py = String(Math.floor(at / columns) * CELL);
        var lit = Math.max(0, Math.min(1, item.value - at)), href = "#ig-icon-" + item.icon;
        picture.appendChild(svg("use", { "class": "ig-off", href: href, x: px, y: py, width: "24", height: "24" }));
        if (lit >= 1 || lit > 0) {
          var on = svg("use", { "class": "ig-on", href: href, x: px, y: py, width: "24", height: "24" });
          on.style.setProperty("--k", String(Math.min(at, 30)));
          if (lit < 1) {
            var clip = "ig-clip-" + number_ + "-" + index, cut = svg("clipPath", { id: clip });
            cut.appendChild(svg("rect", { width: (24 * lit).toFixed(2), height: "24" }));
            picture.appendChild(cut);
            on.setAttribute("clip-path", "url(#" + clip + ")");
          }
          picture.appendChild(on);
        }
      }
      var row = el("div", "ig-picto"), count = el("p", "ig-picto-n"), side = el("div");
      count.setAttribute("aria-hidden", "true");
      count.appendChild(el("strong", "", amount(item.value)));
      count.appendChild(el("span", "", "/" + amount(item.total)));
      side.appendChild(picture);
      if (item.label) side.appendChild(el("p", "ig-picto-label", item.label));
      row.appendChild(count);
      row.appendChild(side);
      box.appendChild(row);
    });
    return [box];
  }
  function steps(b) {
    var list = el("ol", "ig-steps" + (b.items.length <= 5 ? " ig-steps-row" : ""));
    b.items.forEach(function (item, index) {
      var row = el("li"), n = el("span", "ig-n", String(index + 1)), body = el("div");
      n.setAttribute("aria-hidden", "true");
      body.appendChild(el("b", "", item.title));
      if (item.text) body.appendChild(el("p", "", item.text));
      row.appendChild(n);
      row.appendChild(body);
      list.appendChild(row);
    });
    return [list];
  }
  function facts(b) {
    var list = el("ul", "ig-facts");
    b.items.forEach(function (item) { list.appendChild(el("li", "", item.text)); });
    return [list];
  }
  function drawBlock(b, index) {
    var section = el("section", "ig-block ig-" + b.type + "-block"), inner;
    section.style.setProperty("--i", String(index));
    if (b.title) section.appendChild(el("h2", "", b.title));
    if (b.type === "quote") {
      var figure = el("figure", "ig-quote");
      figure.appendChild(el("blockquote", "", b.text));
      if (b.by) figure.appendChild(el("figcaption", "", "— " + b.by));
      inner = [figure];
    } else if (b.type === "text") inner = [el("p", "ig-text", b.text)];
    else if (b.type === "pie" || b.type === "donut") inner = pie(b, b.type === "donut");
    else if (b.type === "line") inner = line(b);
    else if (b.type === "pictogram") inner = pictograms(b, index);
    else inner = { stats: stats, bars: bars, share: share, steps: steps, facts: facts }[b.type](b);
    inner.forEach(function (node) { section.appendChild(node); });
    return section;
  }
  // the accent's CSS colour: a theme name, else the #hex the engine checked (kinds/infographic.py accent_problems)
  function colourOf(data, checked) { return NAMED[data.accent] || checked || NAMED.blue; }
  function draw(data, colour, fallbackTitle) {
    var article = el("article", "ig"), hero = el("header", "ig-hero"), body = el("div", "ig-body");
    article.style.setProperty("--ig-accent", colour);
    hero.appendChild(el("h1", "", data.title || fallbackTitle || "Infographic"));
    if (data.subtitle) hero.appendChild(el("p", "ig-sub", data.subtitle));
    article.appendChild(hero);
    data.blocks.forEach(function (b, index) {
      var section = drawBlock(b, index + 1);
      section.setAttribute("data-b", String(index));
      body.appendChild(section);
    });
    article.appendChild(body);
    if (data.source) {
      var foot = el("footer", "ig-foot");
      foot.appendChild(el("p", "", data.source));
      article.appendChild(foot);
    }
    return article;
  }

  root.CarlEgidInfographic = { clean: clean, draw: draw, number: number, colourOf: colourOf, amount: amount,
                               TYPES: TYPES, PARTS: PARTS, ICONS: ICONS, ACCENTS: ACCENTS, NAMED: NAMED,
                               MAX_ITEMS: MAX_ITEMS, MAX_BLOCKS: MAX_BLOCKS, MAX_TEXT: MAX_TEXT, MAX_SHORT: MAX_SHORT };
})(window);
