// The dashboard kind, the data view: every data table sorts by a column (click its header; again for the other
// order), filters its rows by the words typed in its search box (all words, any column, case-insensitive) and by the
// dashboard's filters (dashboard.js: a date range, categories), and writes its numbers in the page's language with the
// column's decimals and the unit its chart gives (the number itself kept in data-v for sorting).
// Needs office.js, dashboard_draw.js and dashboard.js first. CarlEgidDashboardTable.bind(section) for a data view
// drawn again (the editor).
(function () {
  "use strict";
  var t = window.CarlEgidOffice.t, D = window.CarlEgidDashboardDraw, board = window.CarlEgidDashboard || null;
  function value(row, index) {
    var cell = row.cells[index], text = cell ? (cell.hasAttribute("data-v") ? cell.getAttribute("data-v") : cell.textContent) : "";
    var number = Number(text.replace(/,/g, ""));
    return text.trim() !== "" && !isNaN(number) ? number : text.toLowerCase();
  }
  function unitsOf(path) {
    var out = {};
    ((board && board.charts) || []).forEach(function (spec) {
      if (String(spec.data || "") !== path) return;
      var found = D.units(spec);
      Object.keys(found).forEach(function (c) { if (!out[c]) out[c] = found[c]; });
    });
    return out;
  }
  function bind(view) {
    var table = view.querySelector(".data-table"), body = table.tBodies[0], filter = view.querySelector(".data-filter");
    var counter = view.querySelector(".data-count"), rows = Array.prototype.slice.call(body.rows);
    var names = Array.prototype.map.call(table.tHead.rows[0].cells, function (th) { return th.textContent; });
    var units = unitsOf(view.getAttribute("data-path") || "");
    names.forEach(function (name, index) {
      if (!table.tHead.rows[0].cells[index].classList.contains("num")) return;
      var write = D.column(name, rows.map(function (row) { return row.cells[index] ? row.cells[index].textContent : ""; }), units[name]);
      rows.forEach(function (row) {
        var cell = row.cells[index];
        if (!cell || !cell.textContent.trim()) return;
        cell.setAttribute("data-v", cell.textContent);
        cell.textContent = write(cell.textContent);
      });
    });
    var records = rows.map(function (row) {
      var record = {};
      names.forEach(function (name, index) {
        var cell = row.cells[index];
        if (!cell) return;
        var raw = cell.hasAttribute("data-v") ? cell.getAttribute("data-v") : cell.textContent;
        record[name] = cell.classList.contains("num") && D.num(raw) !== null ? D.num(raw) : raw;
      });
      return record;
    });
    var texts = rows.map(function (row) { return row.textContent.toLowerCase(); });
    filter.placeholder = t("Filter rows") + "…";
    function count() {
      var shown = rows.filter(function (row) { return !row.hidden; }).length;
      counter.textContent = t("{shown} of {total} rows", { shown: shown, total: rows.length });
    }
    function apply() {
      var words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
      rows.forEach(function (row, i) {
        row.hidden = !words.every(function (w) { return texts[i].indexOf(w) >= 0; }) || !!(board && !board.keep(records[i]));
      });
      count();
    }
    table.tHead.addEventListener("click", function (event) {
      var th = event.target.closest("th");
      if (!th) return;
      var index = th.cellIndex, down = th.getAttribute("aria-sort") === "ascending";
      table.tHead.querySelectorAll("th").forEach(function (other) { other.removeAttribute("aria-sort"); });
      th.setAttribute("aria-sort", down ? "descending" : "ascending");
      var order = rows.slice().sort(function (a, b) {
        var x = value(a, index), y = value(b, index);
        if (typeof x !== typeof y) return (typeof x === "number" ? -1 : 1) * (down ? -1 : 1);
        return (x < y ? -1 : x > y ? 1 : 0) * (down ? -1 : 1);
      });
      order.forEach(function (row) { body.appendChild(row); });
    });
    filter.addEventListener("input", apply);
    document.addEventListener("carlegid-dashboard-filter", apply);
    apply();
  }
  document.querySelectorAll(".data-view").forEach(bind);
  window.CarlEgidDashboardTable = Object.freeze({ bind: bind });
})();
