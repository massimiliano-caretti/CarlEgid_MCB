// The dashboard kind's editor, its data grids (before assets/dashboard_edit.js, which makes one with its helpers):
// a data file as a grid of cells (written, rows and columns added, renamed and deleted, Enter and the arrows between
// rows, cells copied from a spreadsheet pasted in: tab separated, they fill the grid from the cell; a pasted first
// line into a column name names the columns). A renamed column follows into the charts and filters (rename).
//   CarlEgidDashboardGrid.make(kit) -> {newTable(model), tableCard(ed, model, tb, ti)}
//   kit: {t, el, text, clean, rename(model, tb, before, after), badColumn(tb, i), tableOf(model, path), lists(),
//         initial: {path: the file as loaded}, MAX_COLUMNS, PAGE}
(function (root) {
  "use strict";
  root.CarlEgidDashboardGrid = { make: function (kit) {
    var t = kit.t, el = kit.el, text = kit.text, clean = kit.clean, rename = kit.rename, badColumn = kit.badColumn;
    var tableOf = kit.tableOf, initial = kit.initial, MAX_COLUMNS = kit.MAX_COLUMNS, PAGE = kit.PAGE, shown = {};
    function lists() { kit.lists(); }
    function newTable(model) {
      var n = 1, path = "data.csv";
      while (tableOf(model, path) || initial[path]) { n += 1; path = "data" + n + ".csv"; }
      var columns = [t("Label"), t("Value")];
      var tb = { path: path, columns: columns, was: columns.slice(), rows: [["", ""], ["", ""], ["", ""]], json: false };
      model.tables.push(tb);
      return tb;
    }
    function freeName(tb) {
      var n = tb.columns.length + 1;
      while (tb.columns.indexOf(t("Column {n}", { n: n })) >= 0) n += 1;
      return t("Column {n}", { n: n });
    }
    function addColumn(tb, name) {
      tb.columns.push(name || freeName(tb));
      tb.was.push(tb.columns[tb.columns.length - 1]);
      tb.rows.forEach(function (row) { row.push(""); });
    }
    function paste(ed, model, tb, ti, ri, ci, data) {
      var lines = data.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n").map(function (line) { return line.split("\t"); });
      if (ri < 0) {                                       // into a column name: the first line names the columns
        lines.shift().forEach(function (name, n) {
          while (ci + n >= tb.columns.length && tb.columns.length < MAX_COLUMNS) addColumn(tb);
          if (ci + n < tb.columns.length) { rename(model, tb, tb.was[ci + n], name.trim()); tb.columns[ci + n] = name.trim(); tb.was[ci + n] = name.trim(); }
        });
        ri = 0;
      }
      lines.forEach(function (cells, r) {
        while (ri + r >= tb.rows.length) tb.rows.push(tb.columns.map(function () { return ""; }));
        cells.forEach(function (value, n) {
          while (ci + n >= tb.columns.length && tb.columns.length < MAX_COLUMNS) addColumn(tb);
          if (ci + n < tb.columns.length) tb.rows[ri + r][ci + n] = value.trim();
        });
      });
      shown[tb.path] = Math.max(shown[tb.path] || PAGE, ri + lines.length);
      ed.changed();
      ed.redraw("t" + ti + "-r" + ri + "-c" + ci);
    }
    function gridInput(ed, value, key, label, onInput, onPaste) {
      var input = el("input"); input.type = "text"; input.value = text(value);
      input.setAttribute("data-k", key);
      input.setAttribute("aria-label", label);
      input.addEventListener("input", function () { onInput(input.value, input); });
      input.addEventListener("paste", function (event) {
        var data = event.clipboardData ? event.clipboardData.getData("text/plain") : "";
        if (!/[\t\n]/.test(data.replace(/\r?\n$/, ""))) return;
        event.preventDefault();
        onPaste(data);
      });
      return input;
    }
    function tableCard(ed, model, tb, ti) {
      var node = el("section", "ce-card de-table"), key = "t" + ti, limit = shown[tb.path] || PAGE;
      node.appendChild(el("h3", "de-path", tb.path));
      var wrap = el("div", "de-grid-wrap"), table = el("table", "de-grid"), head = table.createTHead().insertRow(), body = table.createTBody();
      head.appendChild(el("th", "de-corner"));
      tb.columns.forEach(function (name, ci) {
        var th = el("th"), box = el("div", "de-colhead");
        var input = gridInput(ed, name, key + "-h" + ci, t("Column {n}", { n: ci + 1 }), function (v, node) {
          tb.columns[ci] = v;
          var bad = badColumn(tb, ci);
          node.setAttribute("aria-invalid", String(bad));
          if (!bad) { rename(model, tb, tb.was[ci], clean(v)); tb.was[ci] = clean(v); lists(); }
          ed.changed(key + "h" + ci);
        }, function (data) { paste(ed, model, tb, ti, -1, ci, data); });
        input.setAttribute("aria-invalid", String(badColumn(tb, ci)));
        box.appendChild(input);
        var drop = ed.button("✕", "ce-icon ce-danger de-drop", function () {
          var gone = tb.was[ci];
          tb.columns.splice(ci, 1);
          tb.was.splice(ci, 1);
          tb.rows.forEach(function (row) { row.splice(ci, 1); });
          model.charts.forEach(function (c) {
            if (c.data !== tb.path) return;
            if (c.x === gone) c.x = "";
            c.y = c.y.filter(function (y) { return y !== gone; });
            c.columns = c.columns.filter(function (y) { return y !== gone; });
          });
          ed.changed();
          ed.say(t("Deleted: {name}", { name: gone }));
          ed.redraw(tb.columns.length ? key + "-h" + Math.min(ci, tb.columns.length - 1) : key + "-addcol");
        }, t("Delete the column"));
        drop.disabled = tb.columns.length <= 1;
        box.appendChild(drop);
        th.appendChild(box);
        head.appendChild(th);
      });
      tb.rows.slice(0, limit).forEach(function (row, ri) {
        var line = body.insertRow(), num = el("th", "de-rownum");
        num.scope = "row";
        num.appendChild(el("span", "", String(ri + 1)));
        num.appendChild(ed.button("✕", "ce-icon ce-danger de-drop", function () {
          tb.rows.splice(ri, 1);
          ed.changed();
          ed.redraw(tb.rows.length ? key + "-r" + Math.min(ri, tb.rows.length - 1) + "-c0" : key + "-addrow");
        }, t("Delete the row") + " " + (ri + 1)));
        line.appendChild(num);
        tb.columns.forEach(function (name, ci) {
          var td = line.insertCell();
          td.appendChild(gridInput(ed, row[ci], key + "-r" + ri + "-c" + ci, (name || t("Column {n}", { n: ci + 1 })) + " · " + (ri + 1), function (v) {
            row[ci] = v;
            ed.changed(key + "r" + ri + "c" + ci);
          }, function (data) { paste(ed, model, tb, ti, ri, ci, data); }));
        });
      });
      body.addEventListener("keydown", function (event) {              // Enter / arrows: the cell above or below
        var input = event.target, k = input.getAttribute && input.getAttribute("data-k"), m = k && /-r(\d+)-c(\d+)$/.exec(k);
        if (!m || event.altKey || event.ctrlKey || event.metaKey) return;
        var ri = +m[1], ci = +m[2], to = event.key === "ArrowUp" || (event.key === "Enter" && event.shiftKey) ? ri - 1
          : event.key === "ArrowDown" || event.key === "Enter" ? ri + 1 : -2;
        if (to === -2) return;
        event.preventDefault();
        if (to < 0) return;
        if (to >= tb.rows.length) {
          if (event.key !== "Enter") return;
          tb.rows.push(tb.columns.map(function () { return ""; }));
          shown[tb.path] = Math.max(limit, tb.rows.length);
          ed.changed();
          ed.redraw(key + "-r" + to + "-c" + ci);
          return;
        }
        if (to >= limit) { shown[tb.path] = limit + PAGE; ed.redraw(key + "-r" + to + "-c" + ci); return; }
        var next = node.querySelector('[data-k="' + key + "-r" + to + "-c" + ci + '"]');
        if (next) { next.focus(); next.select(); }
      });
      wrap.appendChild(table);
      node.appendChild(wrap);
      var add = el("div", "ce-add");
      var addRow = ed.button("+ " + t("Add a row"), "", function () {
        tb.rows.push(tb.columns.map(function () { return ""; }));
        shown[tb.path] = Math.max(limit, tb.rows.length);
        ed.changed();
        ed.redraw(key + "-r" + (tb.rows.length - 1) + "-c0");
      });
      addRow.setAttribute("data-k", key + "-addrow");
      add.appendChild(addRow);
      var addCol = ed.button("+ " + t("Add a column"), "", function () { addColumn(tb); ed.changed(); ed.redraw(key + "-h" + (tb.columns.length - 1)); });
      addCol.setAttribute("data-k", key + "-addcol");
      addCol.disabled = tb.columns.length >= MAX_COLUMNS;
      add.appendChild(addCol);
      if (tb.rows.length > limit) add.appendChild(ed.button(t("Show more rows") + " (" + (tb.rows.length - limit) + ")", "", function () { shown[tb.path] = limit + PAGE * 5; ed.redraw(key + "-r" + limit + "-c0"); }));
      node.appendChild(add);
      return node;
    }

    return { newTable: newTable, tableCard: tableCard };
  } };
})(window);
