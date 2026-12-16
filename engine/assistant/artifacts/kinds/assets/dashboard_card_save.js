// The dashboard kind, what a card's Download menu saves (assets/dashboard_card.js loads it on the first use, with
// assets/image_export.js, from _build/dashboard-save.<sha>.js; the html export carries it inline): the chart as a PNG
// (the chart as drawn now, its title above and its legend under it, in the theme on screen, every computed colour
// written on a copy) and the data behind it as CSV (the rows the chart draws, filters and a cross-filter applied,
// grouped as the chart groups them; RFC 4180 quoting, CRLF, a UTF-8 BOM so a spreadsheet reads the accents; a text
// cell that starts like a formula gets a ' in front).
//   CarlEgidDashboardCard.picture(card) -> {text, width, height, title} | null    .csv(spec) -> text
//   CarlEgidDashboardCard.fileName(card, extension)
(function () {
  "use strict";
  var main = document.querySelector("main.dashboard"), board = window.CarlEgidDashboard, D = window.CarlEgidDashboardDraw;
  var Pic = window.CarlEgidImage;
  if (!main || !board || !D) return;
  var NS = "http://www.w3.org/2000/svg";
  var PROPS = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity",
               "fill-opacity", "font-size", "font-weight", "font-family", "text-anchor"];
  var paint = document.createElement("canvas").getContext("2d", { willReadFrequently: true });

  function rgb(value) {                                   // any CSS colour as rgb(), through one pixel
    if (!value || value === "none") return value;
    paint.clearRect(0, 0, 1, 1);
    paint.fillStyle = "#000";
    paint.fillStyle = value;
    paint.fillRect(0, 0, 1, 1);
    var px = paint.getImageData(0, 0, 1, 1).data;
    return px[3] === 255 ? "rgb(" + px[0] + "," + px[1] + "," + px[2] + ")" : "rgba(" + px[0] + "," + px[1] + "," + px[2] + "," + (px[3] / 255).toFixed(3) + ")";
  }
  function svgText(x, y, value, size, colour, weight) {
    var node = document.createElementNS(NS, "text");
    [["x", x], ["y", y], ["font-size", size], ["fill", colour], ["font-family", getComputedStyle(main).fontFamily],
     ["font-weight", weight || "400"]].forEach(function (pair) { node.setAttribute(pair[0], String(pair[1])); });
    node.textContent = value;
    return node;
  }
  // the chart as an image: every mark's computed colours written on a copy (no CSS variable reaches an image)
  function picture(card) {
    var svg = card.querySelector(".chart-svg");
    if (!svg) return null;
    var copy = svg.cloneNode(true), from = [svg].concat([].slice.call(svg.querySelectorAll("*")));
    var to = [copy].concat([].slice.call(copy.querySelectorAll("*")));
    from.forEach(function (node, i) {
      var style = getComputedStyle(node), target = to[i];
      PROPS.forEach(function (name) {
        var value = style.getPropertyValue(name);
        if (value) target.setAttribute(name, name === "fill" || name === "stroke" ? rgb(value) : value);
      });
      ["class", "style", "tabindex", "data-tip", "role"].forEach(function (name) { target.removeAttribute(name); });
    });
    var box = (svg.getAttribute("viewBox") || "0 0 640 320").split(/\s+/).map(Number), cs = getComputedStyle(card);
    var ink = rgb(cs.color), muted = rgb(getComputedStyle(main).getPropertyValue("--muted") || cs.color);
    var caption = card.querySelector("figcaption"), title = caption ? caption.textContent.trim() : "";
    var legend = [].map.call(card.querySelectorAll(".chart-body .legend li"), function (li) {
      return { name: li.textContent.trim(), colour: rgb(getComputedStyle(li.querySelector(".swatch")).backgroundColor) };
    });
    var head = title ? 34 : 8, rows = [], row = [], used = 0, width = box[2];
    legend.forEach(function (item) {                       // the legend in rows under the chart
      var w = 22 + Math.min(item.name.length, 40) * 7.5 + 16;
      if (row.length && used + w > width - 16) { rows.push(row); row = []; used = 0; }
      row.push({ item: item, x: used }); used += w;
    });
    if (row.length) rows.push(row);
    var foot = rows.length * 22 + (rows.length ? 10 : 0), x0 = box[0] - 12, height = box[3] + head + foot;
    copy.setAttribute("xmlns", NS);
    copy.setAttribute("viewBox", [x0, box[1] - head, width + 24, height].join(" "));
    copy.setAttribute("width", String(width + 24));
    copy.setAttribute("height", String(height));
    var back = document.createElementNS(NS, "rect");
    [["x", x0], ["y", box[1] - head], ["width", width + 24], ["height", height], ["fill", rgb(cs.backgroundColor)]]
      .forEach(function (pair) { back.setAttribute(pair[0], String(pair[1])); });
    copy.insertBefore(back, copy.firstChild);
    if (title) copy.appendChild(svgText(x0 + 12, box[1] - head + 22, title, 16, ink, "600"));
    rows.forEach(function (items, r) {
      var y = box[1] + box[3] + 10 + r * 22;
      items.forEach(function (entry) {
        var sw = document.createElementNS(NS, "rect");
        [["x", x0 + 12 + entry.x], ["y", y + 3], ["width", 12], ["height", 12], ["rx", 3], ["fill", entry.item.colour]]
          .forEach(function (pair) { sw.setAttribute(pair[0], String(pair[1])); });
        copy.appendChild(sw);
        copy.appendChild(svgText(x0 + 12 + entry.x + 18, y + 14, entry.item.name, 13, muted));
      });
    });
    return { text: new XMLSerializer().serializeToString(copy), width: width + 24, height: height, title: title };
  }

  // ----- the data behind a chart as CSV ---------------------------------------------------------------------------
  function field(value) {
    var text = D.cell(value);
    if (typeof value !== "number" && /^[=+\-@\t\r]/.test(text) && D.num(text) === null) text = "'" + text;
    return /[",\r\n]|^\s|\s$/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
  }
  function csv(spec) {
    var rows = board.shown(spec), columns;
    if (spec.type === "table" || spec.type === "kpi") {
      var wanted = spec.type === "table" ? [].concat(spec.columns || []) : [].concat(spec.x || [], spec.y || []);
      columns = wanted.length ? wanted.map(String) : rows.reduce(function (all, r) {
        Object.keys(r).forEach(function (k) { if (all.indexOf(k) < 0) all.push(k); }); return all; }, []);
    } else {
      var shaped = D.aggregate(rows, spec);
      rows = shaped.rows;
      columns = [String(spec.x || "")].concat(shaped.ys).filter(Boolean);
    }
    var lines = [columns.map(field).join(",")].concat(rows.map(function (r) {
      return columns.map(function (c) { return field(r[c]); }).join(",");
    }));
    return "﻿" + lines.join("\r\n") + "\r\n";
  }
  function fileName(card, extension) {
    var caption = card.querySelector("figcaption"), title = caption ? caption.textContent : "";
    return Pic ? Pic.name(title || "chart", extension) : (title || "chart").replace(/[^\w\-]+/g, "_") + "." + extension;
  }
  window.CarlEgidDashboardCard = Object.freeze({ picture: picture, csv: csv, fileName: fileName });
})();
