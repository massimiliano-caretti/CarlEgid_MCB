// The slides kind, a chart's data grid in the editor's panel (assets/slides_objects_edit.js; loaded only for the
// owner or an editor): the first row names the series, the first column the categories; a cell is committed when it
// changes (one step of the undo), a block copied from a spreadsheet (tab-separated) is pasted from the cell it lands
// in; rows and series are added and deleted up to the chart's limits (slides_objects.py).
//   CarlEgidSlideChartGrid.make(item, {t, el, button, commit(data, typed), maxRows, maxSeries})   -> the grid's element
(function (root) {
  "use strict";
  function make(item, api) {
    var t = api.t, el = api.el, Draw = root.CarlEgidSlideObjects;
    var data = (item.data && item.data.length ? item.data : [["", t("Value")]]).map(function (row) { return row.slice(); });
    var width = Math.max(2, data.reduce(function (most, row) { return Math.max(most, row.length); }, 0));
    data.forEach(function (row) { while (row.length < width) row.push(""); });
    if (data.length < 2) data.push(["A"].concat(new Array(width - 1).fill("")));
    function save(typed) { api.commit(data.map(function (row) { return row.slice(); }), !!typed); }
    function seriesName(column) { return data[0][column] || t("Series {number}", { number: column }); }

    var box = el("div", "sl-grid");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", t("Chart data"));
    box.appendChild(el("span", "sl-obj-sub", t("Chart data")));
    var scroller = el("div", "sl-grid-scroll"), table = el("table", "sl-grid-table");
    scroller.appendChild(table);
    box.appendChild(scroller);

    function paste(event, row, column) {
      var text = (event.clipboardData || root.clipboardData).getData("text/plain");
      if (!/[\t\n]/.test(text)) return;
      event.preventDefault();
      text.replace(/\r/g, "").replace(/\n+$/, "").split("\n").forEach(function (line, down) {
        var r = row + down;
        if (r > api.maxRows) return;
        while (data.length <= r) data.push(new Array(width).fill(""));
        line.split("\t").forEach(function (value, across) {
          var c = column + across;
          if (c > api.maxSeries) return;
          if (c >= width) { width = c + 1; data.forEach(function (cells) { while (cells.length < width) cells.push(""); }); }
          data[r][c] = value.trim();
        });
      });
      save();
    }
    function cell(row, column, label) {
      var input = el("input");
      input.type = "text";
      input.value = data[row][column];
      input.setAttribute("data-k", "g" + row + "-" + column);
      input.setAttribute("aria-label", label);
      if (row > 0 && column > 0) {
        input.inputMode = "decimal";
        input.className = "sl-grid-number";
        if (input.value && Draw.number(input.value) === null) input.setAttribute("aria-invalid", "true");
      }
      input.addEventListener("change", function () { data[row][column] = input.value.trim(); save(true); });
      input.addEventListener("paste", function (event) { paste(event, row, column); });
      return input;
    }
    function holder(tag, content) { var made = el(tag); made.appendChild(content); return made; }

    var head = el("tr");
    head.appendChild(holder("th", cell(0, 0, t("Category"))));
    for (var c = 1; c < width; c += 1) {
      var top = el("th");
      top.appendChild(cell(0, c, t("Series {number}", { number: c })));
      var drop = api.button("×", (function (column) {
        return function () { data.forEach(function (row) { row.splice(column, 1); }); width -= 1; save(); };
      })(c), "sl-grid-drop", "drop-s" + c);
      drop.setAttribute("aria-label", t("Delete the series {name}", { name: seriesName(c) }));
      drop.title = drop.getAttribute("aria-label");
      drop.disabled = width <= 2;
      top.appendChild(drop);
      head.appendChild(top);
    }
    head.appendChild(el("th"));
    table.appendChild(head);
    data.slice(1).forEach(function (cells, at) {
      var row = at + 1, line = el("tr");
      line.appendChild(holder("th", cell(row, 0, t("Category") + " " + row)));
      for (var column = 1; column < width; column += 1) {
        line.appendChild(holder("td", cell(row, column, seriesName(column) + " · " + (cells[0] || row))));
      }
      var drop = api.button("×", function () { data.splice(row, 1); save(); }, "sl-grid-drop", "drop-r" + row);
      drop.setAttribute("aria-label", t("Delete row {number}", { number: row }));
      drop.title = drop.getAttribute("aria-label");
      drop.disabled = data.length <= 2;
      line.appendChild(holder("td", drop));
      table.appendChild(line);
    });

    var actions = el("div", "sl-obj-actions");
    var addRow = api.button(t("Add a row"), function () {
      data.push([t("Row {number}", { number: data.length })].concat(new Array(width - 1).fill("")));
      save();
    }, "", "add-row");
    var addSeries = api.button(t("Add a series"), function () {
      data.forEach(function (row, at) { row.push(at === 0 ? t("Series {number}", { number: width }) : ""); });
      width += 1;
      save();
    }, "", "add-series");
    addRow.disabled = data.length - 1 >= api.maxRows;
    addSeries.disabled = width - 1 >= api.maxSeries;
    actions.append(addRow, addSeries);
    box.appendChild(actions);
    return box;
  }
  root.CarlEgidSlideChartGrid = { make: make };
})(window);
