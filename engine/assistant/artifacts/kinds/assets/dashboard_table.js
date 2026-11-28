// The dashboard kind, the data view: every data table sorts by a column (click its header; again for the other
// order) and filters its rows by the words typed in its search box (all words, any column, case-insensitive).
// Needs office.js first (labels).
(function () {
  "use strict";
  var t = window.CarlEgidOffice.t;
  function value(row, index) {
    var cell = row.cells[index], text = cell ? cell.textContent : "";
    var number = Number(text.replace(/,/g, ""));
    return text.trim() !== "" && !isNaN(number) ? number : text.toLowerCase();
  }
  document.querySelectorAll(".data-view").forEach(function (view) {
    var table = view.querySelector(".data-table"), body = table.tBodies[0], filter = view.querySelector(".data-filter");
    var counter = view.querySelector(".data-count"), rows = Array.prototype.slice.call(body.rows);
    var texts = rows.map(function (row) { return row.textContent.toLowerCase(); });
    function count() {
      var shown = rows.filter(function (row) { return !row.hidden; }).length;
      counter.textContent = t("{shown} of {total} rows", { shown: shown, total: rows.length });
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
    filter.addEventListener("input", function () {
      var words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
      rows.forEach(function (row, i) { row.hidden = !words.every(function (w) { return texts[i].indexOf(w) >= 0; }); });
      count();
    });
    count();
  });
})();
