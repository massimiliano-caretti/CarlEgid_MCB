// The spreadsheet kind, sorting (a part of sheet.js, see CarlEgidSheetParts). Sort A to Z / Z to A sort the selected
// range, or with one cell selected the table around it (Excel's current region: up to the first blank row and
// column), by the selected cell's column; a header row (frozen, bold, or text over values) and a totals row under the
// data (a formula over the rows above it) stay where they are. "Sort range" opens a small dialog: the column, the
// order, "Data has a header row" and a second key. Formulas keep pointing at the same logical cells
// (CarlEgidSheetOps.sortRange).
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, UI = root.CarlEgidSheetUI, h = UI.h;
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, A = ctx.actions;

    // what a sort works on: {table, header, data} (data: the rows that move)
    function target(header) {
      var s = ctx.sheet(), r = ctx.range(), book = ctx.book(), index = ctx.active(), size;
      if (r.r1 !== r.r2 || r.c1 !== r.c2) size = Ops.used(s);          // a whole scan: only for a selected range
      var table = !size ? Ops.region(s, r.r1, r.c1)
        : { r1: r.r1, c1: r.c1, r2: Math.min(r.r2, Math.max(size.rows - 1, r.r1)), c2: Math.min(r.c2, Math.max(size.cols - 1, r.c1)) };
      if (header === undefined) header = Ops.hasHeader(s, book, index, table);
      var first = table.r1 + (header ? 1 : 0);
      return { table: table, header: header, data: { r1: first, c1: table.c1, r2: Ops.dataEnd(s, table, first), c2: table.c2 } };
    }
    function run(plan, keys) {
      var d = plan.data;
      if (d.r2 <= d.r1) { ctx.say(t("Nothing to sort")); return; }
      ctx.change(function () { Ops.sortRange(ctx.sheet(), ctx.book(), ctx.active(), d, keys); });
      ctx.say(t("Sorted {range}", { range: ctx.label(d) }));
    }
    function quick(desc) {
      var plan = target(), col = Math.max(plan.table.c1, Math.min(plan.table.c2, ctx.range().c1));
      run(plan, [{ col: col, desc: desc }]);
    }
    A["sort-asc"] = function () { quick(false); };
    A["sort-desc"] = function () { quick(true); };

    // ----- the dialog --------------------------------------------------------------------------------------------
    A["sort-range"] = function () {
      var plan = target();
      UI.panel(t("Sort range"), t, function (p) {
        var where = h("div", { "class": "sort-where" }), headed = h("input", { type: "checkbox", checked: plan.header });
        var by = h("select", { "aria-label": t("Sort by") }), then = h("select", { "aria-label": t("Then by") });
        var order = UI.select([["asc", t("A to Z")], ["desc", t("Z to A")]], "asc"), order2 = UI.select([["asc", t("A to Z")], ["desc", t("Z to A")]], "asc");
        order.setAttribute("aria-label", t("Sort order"));
        order2.setAttribute("aria-label", t("Sort order"));
        function columns() {
          var book = ctx.book(), active = ctx.range().c1, keep = [by.value, then.value];
          where.textContent = ctx.label(plan.data);
          [by, then].forEach(function (select, i) {
            select.textContent = "";
            if (i) select.appendChild(h("option", { value: "", text: t("(none)") }));
            for (var c = plan.table.c1; c <= plan.table.c2; c++) {
              var head = plan.header ? book.cellValue(ctx.active(), plan.table.r1, c) : null;
              var name = head !== null && head !== "" ? F.toText(head) : t("Column {name}", { name: F.colName(c) });
              select.appendChild(h("option", { value: String(c), text: name }));
            }
            select.value = keep[i] !== "" && keep[i] !== undefined && select.querySelector('option[value="' + keep[i] + '"]') ? keep[i] : (i ? "" : String(Math.max(plan.table.c1, Math.min(plan.table.c2, active))));
          });
        }
        headed.addEventListener("change", function () { plan = target(headed.checked); columns(); });
        var go = h("button", { type: "button", "class": "primary", text: t("Sort"), on: { click: function () {
          var keys = [{ col: +by.value, desc: order.value === "desc" }];
          if (then.value !== "") keys.push({ col: +then.value, desc: order2.value === "desc" });
          UI.closePanel();
          run(plan, keys);
          ctx.wrap.focus();
        } } });
        [where, h("label", { "class": "line" }, [headed, " " + t("Data has a header row")]),
         UI.field(t("Sort by"), h("div", { "class": "line" }, [by, order])),
         UI.field(t("Then by"), h("div", { "class": "line" }, [then, order2])), h("div", { "class": "line" }, [go])]
          .forEach(function (x) { p.appendChild(x); });
        columns();
        by.focus();
      });
    };
  });
})(window);
