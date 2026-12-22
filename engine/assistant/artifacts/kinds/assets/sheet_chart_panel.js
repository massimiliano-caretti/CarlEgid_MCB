// The spreadsheet kind, the chart panel (loaded on its first use with the other tools: sheet_tools.js; the charts
// themselves are sheet_chart.js and sheet_chart_draw.js): Insert chart (the selection, or one cell: the table around
// it) or a chart's editor: the data range, a type picker of thumbnails drawn from the data itself (a radio group:
// arrow keys, Home / End), the series (the range's columns by their headers), a title written from the headers until
// one is typed, stacked, a preview, and the sheet's charts listed (reachable from here by keyboard).
(function (root) {
  "use strict";
  (root.CarlEgidSheetLate = root.CarlEgidSheetLate || []).push(function (ctx, t) {
    var F = root.CarlEgidFormula, Fmt = root.CarlEgidSheetFormat, Ops = root.CarlEgidSheetOps, UI = root.CarlEgidSheetUI, h = UI.h;
    var Draw = root.CarlEgidSheetChart, C = ctx.charting, layer = C.layer, choose = C.choose, remove = C.remove, name = C.name, charts = C.charts;
    var TYPES = [["bar", t("Column chart")], ["barh", t("Bar chart")], ["line", t("Line chart")], ["pie", t("Pie chart")],
                 ["area", t("Area chart")], ["scatter", t("Scatter chart")]];
    // the range a new chart takes: the selection (cut to the used cells), or the table around a single cell
    function startRange() {
      var r = ctx.range(), s = ctx.sheet();
      if (r.r1 === r.r2 && r.c1 === r.c2) return Ops.region(s, r.r1, r.c1);
      var used = Ops.used(s);
      return { r1: r.r1, c1: r.c1, r2: Math.max(r.r1, Math.min(r.r2, used.rows - 1)), c2: Math.max(r.c1, Math.min(r.c2, used.cols - 1)) };
    }
    function panel(index) {
      var s = ctx.sheet(), old = index >= 0 ? s.charts[index] : null, book = ctx.book(), sheetIndex = ctx.active();
      var draft = old ? JSON.parse(JSON.stringify(old)) : { type: "bar", range: ctx.label(startRange()), w: 480, h: 300 };
      var autoTitle = !old || !old.title || old.title === Draw.autoTitle(old, book, sheetIndex, t("and"));
      UI.panel(old ? t("Chart") : t("Insert chart"), t, function (p) {
        p.classList.add("sh-chart-panel");
        var where = h("input", { value: draft.range, spellcheck: "false" }), title = h("input", {});
        var stacked = h("input", { type: "checkbox", checked: !!draft.stacked }), msg = h("div", { "class": "note-msg", "aria-live": "polite" });
        var picker = h("div", { "class": "ch-types", role: "radiogroup", "aria-label": t("Kind") }), seriesBox = h("div", { "class": "ch-series" });
        var preview = h("div", { "class": "ch-preview", "aria-hidden": "true" }), stackLine = h("label", { "class": "line" }, [stacked, t("Stacked")]);
        function valid() { var b = Fmt.box(where.value.trim().toUpperCase()); return b && !(b.r1 === b.r2 && b.c1 === b.c2) ? b : null; }
        function types() {
          picker.textContent = "";
          TYPES.forEach(function (item) {
            var on = item[0] === draft.type, sample = Object.assign({}, draft, { type: item[0], title: "" });
            var b = h("button", { type: "button", role: "radio", "aria-checked": on ? "true" : "false", tabindex: on ? "0" : "-1",
                                  "data-type": item[0], "class": "ch-type" + (on ? " on" : ""), title: item[1] });
            b.innerHTML = Draw.svg(sample, book, sheetIndex, 84, 56, true);
            b.appendChild(h("span", { text: item[1] }));
            b.addEventListener("click", function () { pick(item[0]); });
            picker.appendChild(b);
          });
        }
        function pick(type) {
          draft.type = type;
          update();
          var b = picker.querySelector('[data-type="' + type + '"]');
          if (b) b.focus();
        }
        picker.addEventListener("keydown", function (event) {
          var at = TYPES.map(function (x) { return x[0]; }).indexOf(draft.type), step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
          if (step === undefined && event.key !== "Home" && event.key !== "End") return;
          event.preventDefault();
          at = event.key === "Home" ? 0 : event.key === "End" ? TYPES.length - 1 : (at + step + TYPES.length) % TYPES.length;
          pick(TYPES[at][0]);
        });
        function columns() {                         // the series to choose from: the range's columns after the first
          seriesBox.textContent = "";
          var b = valid();
          if (!b || b.c2 <= b.c1) return;
          var d = Draw.table({ type: draft.type, range: draft.range }, book, sheetIndex), list = d ? d.series : [];
          if (list.length < 2) return;
          var chosenCols = Array.isArray(draft.series) && draft.series.length ? draft.series : null;
          seriesBox.appendChild(h("span", { "class": "f", text: t("Series") }));
          list.forEach(function (series, k) {
            var box = h("input", { type: "checkbox", value: series.col, checked: !chosenCols || chosenCols.indexOf(series.col) >= 0 });
            box.addEventListener("change", function () {
              var picked = Array.prototype.slice.call(seriesBox.querySelectorAll("input:checked")).map(function (x) { return x.value; });
              if (!picked.length) { box.checked = true; return; }
              if (picked.length === list.length) delete draft.series; else draft.series = picked;
              update(true);
            });
            seriesBox.appendChild(h("label", { "class": "line" }, [box, h("i", { "class": "swatch-i", style: "background:var(--s" + (k % 8 + 1) + ")" }), series.name || series.col]));
          });
        }
        function update(keepColumns) {
          var b = valid();
          msg.textContent = b ? "" : t("Select at least two cells");
          if (b) draft.range = ctx.label(b);
          if (autoTitle) { title.value = Draw.autoTitle(draft, book, sheetIndex, t("and")); }
          draft.title = title.value.trim().slice(0, 200);
          if (!draft.title) delete draft.title;
          draft.stacked = stacked.checked && (draft.type === "bar" || draft.type === "barh" || draft.type === "area");
          if (!draft.stacked) delete draft.stacked;
          stackLine.hidden = !(draft.type === "bar" || draft.type === "barh" || draft.type === "area");
          types();
          if (!keepColumns) columns();
          var width = Math.max(200, (p.clientWidth || 320) - 30);
          preview.innerHTML = b ? Draw.svg(draft, book, sheetIndex, width, Math.round(width * 0.62)) : "";
        }
        title.value = draft.title || "";
        where.addEventListener("input", function () { update(); });
        title.addEventListener("input", function () { autoTitle = !title.value.trim(); update(true); });
        stacked.addEventListener("change", function () { update(true); });
        var save = h("button", { type: "button", "class": "primary", text: old ? t("Update") : t("Insert"), on: { click: function () {
          var b = valid();
          if (!b) { msg.textContent = t("Select at least two cells"); return; }
          var made = JSON.parse(JSON.stringify(draft));
          made.at = old ? old.at : made.at || F.cellName(b.r1, b.c2 + 2);
          ctx.change(function () { s.charts = s.charts || []; if (old) s.charts[index] = made; else s.charts.push(made); }, { props: true });
          UI.closePanel();
          C.placed(old ? index : s.charts.length - 1);
        } } });
        var del = old ? h("button", { type: "button", text: t("Delete chart"), on: { click: function () { UI.closePanel(); remove(index); } } }) : null;
        [UI.field(t("Data range"), where), h("span", { "class": "f", text: t("Kind") }), picker, seriesBox, UI.field(t("Title"), title),
         stackLine, preview, msg, h("div", { "class": "line ch-actions" }, [save, del])].forEach(function (x) { p.appendChild(x); });
        if (!old && charts().length) {               // the sheet's charts, reachable from here by keyboard
          var list = h("ul", { "class": "list" });
          charts().forEach(function (chart, i) {
            list.appendChild(h("li", {}, [h("button", { type: "button", "class": "ch-go", text: name(chart, i), on: { click: function () {
              UI.closePanel();
              choose(i);
              layer.children[i].focus();
            } } }), h("button", { type: "button", text: t("Edit"), "aria-label": t("Edit") + " · " + name(chart, i), on: { click: function () { panel(i); } } })]));
          });
          p.appendChild(h("span", { "class": "f", text: t("Charts on this sheet") }));
          p.appendChild(list);
        }
        update();
      });
    }
    C.panel = panel;
    ctx.actions.chart = function () { panel(-1); };
  });
})(window);
