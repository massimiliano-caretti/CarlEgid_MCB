// The spreadsheet kind, freeze panes (a part of sheet.js, see CarlEgidSheetParts): sheet.freeze rows stay at the top
// and sheet.freezeCols columns at the left while the rest scrolls (sheet_view.js holds them with position: sticky).
//   the toolbar's Freeze menu   as Google Sheets' View > Freeze: no rows, 1 row, 2 rows, up to the selected row; no
//                               columns, 1 column, 2 columns, up to the selected column (menu items with their state:
//                               arrow keys, Home / End, Enter, Escape back to the button)
//   the two bars at the corner  drag the one under the corner down to freeze rows, the one at its right to freeze
//                               columns (they sit on the frozen edge; dragged back to the corner: unfrozen)
// The cell menu (sheet_keys.js) still freezes up to the selected cell in one step.
(function (root) {
  "use strict";
  var UI = root.CarlEgidSheetUI, h = UI.h, View = root.CarlEgidSheetView, F = root.CarlEgidFormula;
  var MAX_ROWS = 1000, MAX_COLS = 100, HEAD_H = 26;

  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, view = ctx.view, A = ctx.actions, button = document.querySelector('[data-act="freeze"]');
    var menu = h("div", { "class": "sh-pop frz-menu", role: "menu", "aria-label": t("Freeze"), hidden: true });
    document.querySelector("main.sheet").appendChild(menu);
    if (button) { button.setAttribute("aria-haspopup", "menu"); button.setAttribute("aria-expanded", "false"); }

    function set(rows, cols) {                       // rows / cols: a number, or undefined to keep it
      var s = ctx.sheet();
      rows = rows === undefined ? s.freeze || 0 : Math.max(0, Math.min(MAX_ROWS, rows));
      cols = cols === undefined ? s.freezeCols || 0 : Math.max(0, Math.min(MAX_COLS, cols));
      if (rows === (s.freeze || 0) && cols === (s.freezeCols || 0)) return;
      ctx.change(function () {
        if (rows) s.freeze = rows; else delete s.freeze;
        if (cols) s.freezeCols = cols; else delete s.freezeCols;
      }, { props: true });
    }
    ctx.freeze = set;

    // ----- the menu --------------------------------------------------------------------------------------------
    function items() {
      var s = ctx.sheet(), r = ctx.range(), rows = s.freeze || 0, cols = s.freezeCols || 0, out = [];
      out.push([t("No rows"), rows === 0, function () { set(0); }], [t("1 row"), rows === 1, function () { set(1); }],
               [t("2 rows"), rows === 2, function () { set(2); }]);
      if (r.r1 + 1 > 2) out.push([t("Up to row {row}", { row: r.r1 + 1 }), rows === r.r1 + 1, function () { set(r.r1 + 1); }]);
      out.push(null, [t("No columns"), cols === 0, function () { set(undefined, 0); }],
               [t("1 column"), cols === 1, function () { set(undefined, 1); }], [t("2 columns"), cols === 2, function () { set(undefined, 2); }]);
      if (r.c1 + 1 > 2) out.push([t("Up to column {col}", { col: F.colName(r.c1) }), cols === r.c1 + 1, function () { set(undefined, r.c1 + 1); }]);
      return out;
    }
    function close(focus) {
      menu.hidden = true;
      menu.textContent = "";
      if (button) button.setAttribute("aria-expanded", "false");
      if (focus && button) button.focus();
    }
    function open() {
      menu.textContent = "";
      items().forEach(function (item) {
        if (!item) { menu.appendChild(h("hr", { role: "separator" })); return; }
        var b = h("button", { type: "button", "class": "opt" + (item[1] ? " on" : ""), role: "menuitemradio", tabindex: "-1",
                              "aria-checked": item[1] ? "true" : "false" }, [h("span", { "class": "tick", "aria-hidden": "true" }), item[0]]);
        b.addEventListener("click", function () { close(false); item[2](); ctx.wrap.focus(); });
        menu.appendChild(b);
      });
      menu.hidden = false;
      // under the button; on a phone the button is in the "More" menu, which closes: under "More"
      var more = document.querySelector('[data-act="more"]'), inMore = button && button.closest(".sh-more");
      var anchor = [inMore ? more : button, ctx.wrap].filter(function (x) { return x && x.getBoundingClientRect().width; })[0];
      var box = anchor.getBoundingClientRect(), main = menu.parentNode.getBoundingClientRect();
      menu.style.left = Math.max(4, Math.min(box.left - main.left, main.width - menu.offsetWidth - 8)) + "px";
      menu.style.top = Math.max(4, box.bottom - main.top + 4) + "px";
      if (button) button.setAttribute("aria-expanded", "true");
      (menu.querySelector('[aria-checked="true"]') || menu.querySelector("button")).focus();
    }
    A.freeze = function () { if (menu.hidden) open(); else close(true); };
    menu.addEventListener("keydown", function (event) {
      var list = Array.prototype.slice.call(menu.querySelectorAll("button")), at = list.indexOf(document.activeElement);
      if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); close(true); }
      else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        list[(at + (event.key === "ArrowDown" ? 1 : list.length - 1)) % list.length].focus();
      } else if (event.key === "Home" || event.key === "End") { event.preventDefault(); list[event.key === "Home" ? 0 : list.length - 1].focus(); }
      event.stopPropagation();
    });
    document.addEventListener("pointerdown", function (event) {
      if (!menu.hidden && !menu.contains(event.target) && !(button && button.contains(event.target))) close(false);
    }, true);
    if (button) button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" && menu.hidden) { event.preventDefault(); open(); }
    });

    // ----- the bars at the corner ------------------------------------------------------------------------------
    var corner = view.corner, rowBar = h("div", { "class": "frz-bar rows", title: t("Drag to freeze rows"), "aria-hidden": "true" });
    var colBar = h("div", { "class": "frz-bar cols", title: t("Drag to freeze columns"), "aria-hidden": "true" });
    var guide = h("div", { "class": "frz-guide", hidden: true });
    [rowBar, colBar, guide].forEach(function (x) { corner.appendChild(x); });
    ctx.hooks.refresh.push(function () {
      rowBar.style.top = HEAD_H + view.frozenH - 3 + "px";
      colBar.style.left = View.HEAD_W + view.frozenW - 3 + "px";
      rowBar.classList.toggle("on", !!view.fr);
      colBar.classList.toggle("on", !!view.fc);
    });
    function drag(event, rows) {
      event.preventDefault();
      event.stopPropagation();
      var wrap = ctx.wrap;
      if (rows) wrap.scrollTop = 0; else wrap.scrollLeft = 0;        // the edge is dragged over the sheet's start
      var to = rows ? view.fr : view.fc;
      guide.hidden = false;
      guide.className = "frz-guide " + (rows ? "rows" : "cols");
      function place(e) {
        var b = wrap.getBoundingClientRect();
        if (rows) {
          var y = Math.max(0, e.clientY - b.top - HEAD_H), r = view.rowAt(y);
          to = Math.min(MAX_ROWS, y > view.rowTop(r) + view.rowHeight(r) / 2 ? r + 1 : r);
          guide.style.cssText = "top:" + (HEAD_H + view.rowTop(to) - 1) + "px;width:" + wrap.clientWidth + "px";
        } else {
          var x = Math.max(0, e.clientX - b.left - View.HEAD_W), c = view.colAt(x);
          to = Math.min(MAX_COLS, x > view.lefts[c] + view.width(c) / 2 ? c + 1 : c);
          guide.style.cssText = "left:" + (View.HEAD_W + view.lefts[to] - 1) + "px;height:" + wrap.clientHeight + "px";
        }
      }
      function up() {
        document.removeEventListener("pointermove", place);
        document.removeEventListener("pointerup", up);
        guide.hidden = true;
        if (rows) set(to); else set(undefined, to);
        wrap.focus();
      }
      place(event);
      document.addEventListener("pointermove", place);
      document.addEventListener("pointerup", up);
    }
    rowBar.addEventListener("pointerdown", function (event) { drag(event, true); });
    colBar.addEventListener("pointerdown", function (event) { drag(event, false); });
  });
})(window);
