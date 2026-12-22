// The spreadsheet kind, charts in the sheet (a part of sheet.js, see CarlEgidSheetParts; sheet_chart_draw.js draws
// them): sheet.charts = [{type, range, series, title, at, w, h, stacked}], each a box floating over the grid at its
// cell, redrawn whenever a cell changes, kept in sheet.json (so a save, the .xlsx and the .pdf have it).
//   mouse      drag to move (it lands on a cell), the corner to resize, double-click to edit, Delete removes it
//   keyboard   each chart is a stop of the Tab order (after the grid; Shift+Tab from the sheet tabs reaches it);
//              arrow keys move it by a cell, Shift+arrow keys resize it, Enter edits it, Delete removes it, Escape
//              goes back to the grid; the Insert chart panel lists the sheet's charts too
//   the panel  Insert chart (the selection, or one cell: the table around it): the data range, a type picker of
//              thumbnails drawn from the data itself (a radio group: arrow keys), the series (the range's columns by
//              their headers), a title written from the headers until one is typed, stacked, and a preview
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, UI = root.CarlEgidSheetUI, h = UI.h;
  var Draw = root.CarlEgidSheetChart, STEP = 20, MIN_W = 160, MIN_H = 120, MAX_W = 2000, MAX_H = 1400;

  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, view = ctx.view, layer = view.charts, dirty = true, chosen = -1, refocus = -1;
    var hint = h("span", { id: "sh-chart-keys", "class": "visually-hidden",
                           text: t("Arrow keys move the chart, Shift+arrow keys resize it, Enter edits it, Delete removes it") });
    document.querySelector("main.sheet").appendChild(hint);
    ctx.hooks.draw.push(function () { dirty = true; });
    ctx.hooks.refresh.push(function () { if (dirty) { dirty = false; render(); } });
    function charts() { return ctx.sheet().charts || []; }
    function name(chart, i) { return chart.title || t("Chart") + " " + (i + 1); }
    function render() {
      layer.textContent = "";
      charts().forEach(function (chart, i) {
        var at = F.parseCell(chart.at || "A1") || { row: 0, col: 0 }, pos = view.anchor(at.row, at.col);
        var box = h("div", { "class": "sh-chart" + (i === chosen ? " on" : ""), "data-chart": String(i), tabindex: "0", role: "img",
                             "aria-label": name(chart, i), "aria-describedby": "sh-chart-keys",
                             style: "left:" + pos.x + "px;top:" + pos.y + "px;width:" + chart.w + "px;height:" + chart.h + "px" });
        box.innerHTML = Draw.svg(chart, ctx.book(), ctx.active(), chart.w, chart.h) + '<span class="rs" aria-hidden="true"></span>';
        layer.appendChild(box);
      });
      if (refocus >= 0 && layer.children[refocus]) layer.children[refocus].focus({ preventScroll: true });
      refocus = -1;
    }
    function choose(i) {
      chosen = i;
      layer.querySelectorAll(".sh-chart").forEach(function (b) { b.classList.toggle("on", +b.getAttribute("data-chart") === i); });
    }
    function edit(i, mutate) {                      // a change of chart i, its box focused again once redrawn
      refocus = i;
      ctx.change(function () { mutate(ctx.sheet().charts[i]); }, { props: true });
    }
    function remove(i) {
      chosen = -1;
      ctx.change(function () { var s = ctx.sheet(); s.charts.splice(i, 1); if (!s.charts.length) delete s.charts; }, { props: true });
      ctx.wrap.focus();
    }
    function drag(event, i, resize) {
      var chart = charts()[i], box = layer.children[i], x0 = event.clientX, y0 = event.clientY;
      var left = box.offsetLeft, top = box.offsetTop, w = chart.w, hh = chart.h, moved = false;
      function move(e) {
        var dx = e.clientX - x0, dy = e.clientY - y0;
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (resize) { box.style.width = Math.max(MIN_W, w + dx) + "px"; box.style.height = Math.max(MIN_H, hh + dy) + "px"; }
        else { box.style.left = Math.max(0, left + dx) + "px"; box.style.top = Math.max(0, top + dy) + "px"; }
      }
      function up() {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        if (!moved) return;
        edit(i, function (c) {
          if (resize) { c.w = Math.min(MAX_W, Math.round(box.offsetWidth)); c.h = Math.min(MAX_H, Math.round(box.offsetHeight)); }
          else { var cell = view.cellFromLayer(box.offsetLeft, box.offsetTop); c.at = F.cellName(cell.row, cell.col); }
        });
      }
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
    }
    layer.addEventListener("pointerdown", function (event) {
      var box = event.target.closest(".sh-chart");
      if (!box) return;
      event.preventDefault();
      event.stopPropagation();
      choose(+box.getAttribute("data-chart"));
      box.focus({ preventScroll: true });
      drag(event, chosen, event.target.classList.contains("rs"));
    });
    layer.addEventListener("dblclick", function (event) {
      var box = event.target.closest(".sh-chart");
      if (box) { event.stopPropagation(); panel(+box.getAttribute("data-chart")); }
    });
    layer.addEventListener("focusin", function (event) { var box = event.target.closest(".sh-chart"); if (box) choose(+box.getAttribute("data-chart")); });
    layer.addEventListener("focusout", function (event) {
      if (!event.relatedTarget || !event.relatedTarget.closest || !event.relatedTarget.closest(".sh-chart")) choose(-1);
    });
    // the keys of a focused chart (its own keydown: the grid's handler only takes keys aimed at the grid itself)
    layer.addEventListener("keydown", function (event) {
      var box = event.target.closest(".sh-chart");
      if (!box) return;
      var i = +box.getAttribute("data-chart"), key = event.key, d = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[key];
      if (d && event.shiftKey) {
        edit(i, function (c) { c.w = Math.max(MIN_W, Math.min(MAX_W, c.w + d[0] * STEP)); c.h = Math.max(MIN_H, Math.min(MAX_H, c.h + d[1] * STEP)); });
      } else if (d) {
        edit(i, function (c) {
          var at = F.parseCell(c.at || "A1") || { row: 0, col: 0 };
          c.at = F.cellName(Math.max(0, Math.min(99999, at.row + d[1])), Math.max(0, Math.min(701, at.col + d[0])));
        });
      } else if (key === "Enter" || key === "F2") panel(i);
      else if (key === "Delete" || key === "Backspace") remove(i);
      else if (key === "Escape") { choose(-1); ctx.wrap.focus(); }
      else return;
      event.preventDefault();
      event.stopPropagation();
    });
    ctx.wrap.addEventListener("pointerdown", function (event) { if (!event.target.closest(".sh-chart") && chosen >= 0) { chosen = -1; dirty = true; } }, true);

    // the panel (sheet_chart_panel.js, with the tools loaded on their first use: sheet_tools.js)
    function panel(index) { ctx.tools().then(function () { ctx.charting.panel(index); }, function () {}); }
    layer.addEventListener("focusin", function () { ctx.tools().catch(function () {}); }, { once: true });
    ctx.charting = { choose: choose, remove: remove, name: name, charts: charts, layer: layer,
                     placed: function (i) { refocus = i; dirty = true; ctx.refresh(); } };
  });
})(window);
