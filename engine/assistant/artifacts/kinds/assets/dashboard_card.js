// The dashboard kind, a card's own menu (after dashboard.js and image_export.js): a small button at the top right of
// every chart card opens "Download as PNG" (the chart as drawn now, its title above and its legend under it, in the
// theme on screen at twice its size) and "Download as CSV" (the data behind it: the rows the chart draws, filters and a
// cross-filter applied, grouped as the chart groups them; RFC 4180 quoting, CRLF, a UTF-8 BOM so a spreadsheet reads
// the accents; a text cell that starts like a formula gets a ' in front). Keys: Enter / Space / ArrowDown open it,
// arrows move, Escape closes it and gives the focus back to its button.
(function () {
  "use strict";
  var main = document.querySelector("main.dashboard"), board = window.CarlEgidDashboard, D = window.CarlEgidDashboardDraw;
  var Office = window.CarlEgidOffice, Pic = window.CarlEgidImage;
  if (!main || !board || !D || !Office) return;
  var t = Office.t, NS = "http://www.w3.org/2000/svg", open = null;
  var PROPS = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity",
               "fill-opacity", "font-size", "font-weight", "font-family", "text-anchor"];
  var paint = document.createElement("canvas").getContext("2d", { willReadFrequently: true });

  function specOf(card) {
    var index = +card.getAttribute("data-chart");
    return (board.charts || []).filter(function (c) { return c.index === index; })[0] || null;
  }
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

  // ----- the menu -----------------------------------------------------------------------------------------------
  function note(menu, text) {
    var said = menu.querySelector(".card-menu-note");
    if (!said) { said = document.createElement("p"); said.className = "card-menu-note"; said.setAttribute("role", "status"); menu.appendChild(said); }
    said.textContent = text;
  }
  function save(card, kind, menu) {
    if (!Office.downloadable()) { note(menu, t(Office.NO_DOWNLOAD)); return; }
    var spec = specOf(card);
    if (!spec) return;
    if (kind === "csv") { Office.download(fileName(card, "csv"), csv(spec), "text/csv;charset=utf-8"); close(true); return; }
    var drawn = picture(card);
    if (!drawn || !Pic) return;
    Pic.png(drawn.text, drawn.width, drawn.height, { scale: 2 }).then(function (blob) {
      Office.download(fileName(card, "png"), blob, "image/png");
      close(true);
    }, function () { note(menu, t("The image could not be made")); });
  }
  function close(focus) {
    if (!open) return;
    var was = open;
    open = null;
    was.menu.hidden = true;
    was.button.setAttribute("aria-expanded", "false");
    if (focus) was.button.focus();
  }
  function items(menu) { return [].slice.call(menu.querySelectorAll("[role=menuitem]")); }
  function show(card, button, menu) {
    close(false);
    open = { card: card, button: button, menu: menu };
    var said = menu.querySelector(".card-menu-note");
    if (said) said.remove();
    items(menu)[0].hidden = !card.querySelector(".chart-svg");
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    items(menu).filter(function (b) { return !b.hidden; })[0].focus();
  }
  function add(card) {
    if (card.querySelector(":scope > .card-menu-button")) return;
    var button = document.createElement("button"), menu = document.createElement("div");
    button.type = "button";
    button.className = "card-menu-button";
    button.textContent = "⋯";
    button.title = t("Download");
    button.setAttribute("aria-label", t("Download"));
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    menu.className = "card-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = true;
    [["png", "Download as PNG"], ["csv", "Download as CSV"]].forEach(function (pair) {
      var item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.setAttribute("data-save", pair[0]);
      item.textContent = t(pair[1]);
      menu.appendChild(item);
    });
    button.addEventListener("click", function () { if (open && open.menu === menu) close(true); else show(card, button, menu); });
    button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") { event.preventDefault(); show(card, button, menu); }
    });
    menu.addEventListener("click", function (event) {
      var item = event.target.closest("[data-save]");
      if (item) save(card, item.getAttribute("data-save"), menu);
    });
    menu.addEventListener("keydown", function (event) {
      var all = items(menu).filter(function (b) { return !b.hidden; }), at = all.indexOf(document.activeElement);
      var step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (step) { event.preventDefault(); all[(at + step + all.length) % all.length].focus(); }
      else if (event.key === "Home" || event.key === "End") { event.preventDefault(); all[event.key === "Home" ? 0 : all.length - 1].focus(); }
      else if (event.key === "Escape" || event.key === "Tab") { if (event.key === "Escape") event.preventDefault(); close(event.key === "Escape"); }
    });
    card.insertBefore(menu, card.firstChild);
    card.insertBefore(button, card.firstChild);
  }
  function all() { main.querySelectorAll("figure.card[data-chart]").forEach(add); }
  document.addEventListener("pointerdown", function (event) {
    if (open && !open.menu.contains(event.target) && event.target !== open.button) close(false);
  });
  document.addEventListener("carlegid-dashboard-cards", all);
  all();
  window.CarlEgidDashboardCard = Object.freeze({ csv: csv });
})();
