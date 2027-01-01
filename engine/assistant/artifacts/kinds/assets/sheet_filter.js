// The spreadsheet kind, the filter view (a part of sheet.js, see CarlEgidSheetParts): Filter on the toolbar puts a
// filter over the selected range (or the block of filled cells around the selected cell); its first row is the
// header, each header cell gets a ▾ that lists the column's values to tick; the rows whose value is unticked are
// hidden (sheet.filter = {range, hide: {column: [values]}}, saved with the sheet). Filter again removes it.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Fmt = root.CarlEgidSheetFormat, UI = root.CarlEgidSheetUI, h = UI.h;
  var MAX_VALUES = 500;
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, view = ctx.view;
    function shown(row, col) {
      var v = ctx.book().cellValue(ctx.active(), row, col);
      return v === null ? "" : root.CarlEgidSheetOps.display(v, ctx.sheet().cells[F.cellName(row, col)] || {});
    }
    // the rows hidden by the filter (computed again after every change)
    function compute() {
      var f = ctx.sheet().filter, b = f && Fmt.box(f.range), out = {};
      if (b && f.hide) {
        var cols = Object.keys(f.hide).map(function (l) { var set = {}; f.hide[l].forEach(function (v) { set[v] = true; }); return [F.colIndex(l), set]; });
        for (var r = b.r1 + 1; r <= b.r2; r++) {
          for (var i = 0; i < cols.length; i++) if (cols[i][1][shown(r, cols[i][0])]) { out[r] = true; break; }
        }
      }
      ctx.filtered = out;
    }
    ctx.hooks.draw.push(compute);
    // the filled block around a cell: down to the last row with something in the block's columns
    function block(r) {
      var s = ctx.sheet(), cells = s.cells, c1 = r.c1, c2 = r.c2, top = r.r1;
      function filled(row, col) { var c = cells[F.cellName(row, col)]; return c && (c.v !== undefined || c.f); }
      while (c1 > 0 && filled(top, c1 - 1)) c1--;
      while (filled(top, c2 + 1)) c2++;
      var last = top, gap = 0;
      for (var row = top + 1; row < view.dims.rows && gap < 1; row++) {
        var any = false;
        for (var col = c1; col <= c2 && !any; col++) any = filled(row, col);
        if (any) last = row; else gap++;
      }
      return { r1: top, c1: c1, r2: last, c2: c2 };
    }
    ctx.actions.filter = function () {
      var s = ctx.sheet(), r = ctx.range();
      if (s.filter) { ctx.change(function () { delete s.filter; }, { props: true }); return; }
      var b = r.r1 === r.r2 && r.c1 === r.c2 ? block(r) : r;
      if (b.r2 <= b.r1) { ctx.say(t("Select a table with a header row")); return; }
      ctx.change(function () { s.filter = { range: ctx.label(b) }; }, { props: true });
    };
    function openFor(col, anchor) {
      var s = ctx.sheet(), f = s.filter, b = Fmt.box(f.range), letters = F.colName(col), hidden = (f.hide && f.hide[letters]) || [];
      var values = {}, list = [];
      for (var r = b.r1 + 1; r <= b.r2 && list.length < MAX_VALUES; r++) { var v = shown(r, col); if (!(v in values)) { values[v] = true; list.push(v); } }
      list.sort(function (x, y) { return F.compare(UI.value(x), UI.value(y)); });
      var box = anchor.getBoundingClientRect();
      UI.pop(box.left, box.bottom + 2, function (p) {
        var search = h("input", { type: "search", placeholder: t("Search") }), boxes = [];
        var items = h("div", {});
        list.forEach(function (v) {
          var check = h("input", { type: "checkbox", checked: hidden.indexOf(v) < 0 }), line = h("label", { "class": "opt" }, [check, v === "" ? t("(empty)") : v]);
          boxes.push([v, check, line]);
          items.appendChild(line);
        });
        search.addEventListener("input", function () {
          var q = search.value.toLowerCase();
          boxes.forEach(function (b2) { b2[2].hidden = q && b2[0].toLowerCase().indexOf(q) < 0; });
        });
        function setAll(on) { boxes.forEach(function (b2) { if (!b2[2].hidden) b2[1].checked = on; }); }
        var apply = h("button", { type: "button", "class": "btn primary", text: t("Apply"), on: { click: function () {
          var off = boxes.filter(function (b2) { return !b2[1].checked; }).map(function (b2) { return b2[0]; });
          UI.closePop();
          ctx.change(function () {
            var hide = f.hide || {};
            if (off.length) hide[letters] = off; else delete hide[letters];
            if (Object.keys(hide).length) f.hide = hide; else delete f.hide;
          }, { props: true });
          ctx.wrap.focus();
        } } });
        [search, h("div", { "class": "row" }, [h("button", { type: "button", "class": "btn", text: t("Select all"), on: { click: function () { setAll(true); } } }),
          h("button", { type: "button", "class": "btn", text: t("Clear"), on: { click: function () { setAll(false); } } })]), items,
          h("div", { "class": "row" }, [apply])].forEach(function (x) { p.appendChild(x); });
        search.focus();
      });
    }
    ctx.hooks.pointer.push(function (event) {
      var button = event.target.closest("[data-filter-col]");
      if (!button) return false;
      event.preventDefault();
      event.stopPropagation();
      if (UI.popOpen()) { UI.closePop(); return true; }
      openFor(+button.getAttribute("data-filter-col"), button);
      return true;
    });
    ctx.hooks.refresh.push(function () {
      var b = document.querySelector('[data-act="filter"]');
      if (b) { b.setAttribute("aria-pressed", ctx.sheet().filter ? "true" : "false"); b.classList.add("on-green"); }
    });
  });
})(window);
