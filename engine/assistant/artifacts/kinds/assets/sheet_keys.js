// The spreadsheet kind, the keys of a spreadsheet and the cell menu (a part of sheet.js, see CarlEgidSheetParts).
//   Ctrl+Arrow           to the edge of the data (the last filled cell before a blank, or the next filled one)
//   Ctrl+Shift+Arrow     the selection grown the same way
//   Ctrl+Home / Ctrl+End A1 / the last used cell
//   Ctrl+D / Ctrl+R      fill down / right: the selection's first row (column) copied over the rest, formulas moved
//                        (one cell selected: the cell above / left)
//   Shift+Space          the selection's whole rows; Ctrl+Space its whole columns
//   right click, the menu key or Shift+F10   the cell menu: cut, copy, paste, insert / delete rows and columns, sort,
//                        freeze up to the cell (unfreeze when frozen), clear; arrow keys move in it, Escape closes it
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, h = root.CarlEgidSheetUI.h;
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, view = ctx.view, A = ctx.actions;
    var ARROWS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    function filled(row, col) { return Ops.filled(ctx.sheet().cells[F.cellName(row, col)]); }
    // where Ctrl+Arrow lands from (row, col) going (dr, dc)
    function edge(row, col, dr, dc) {
      var rows = view.dims.rows, cols = view.dims.cols, size = Ops.used(ctx.sheet());
      var limitR = dr > 0 ? Math.max(rows - 1, 0) : 0, limitC = dc > 0 ? Math.max(cols - 1, 0) : 0;
      var inside = function (r, c) { return r >= 0 && c >= 0 && r < rows && c < cols; };
      var r = row + dr, c = col + dc;
      if (!inside(r, c)) return [row, col];
      if (filled(row, col) && filled(r, c)) {                 // along the block to its last filled cell
        while (inside(r + dr, c + dc) && filled(r + dr, c + dc)) { r += dr; c += dc; }
        return [r, c];
      }
      var endR = dr > 0 ? Math.min(limitR, size.rows) : limitR, endC = dc > 0 ? Math.min(limitC, size.cols) : limitC;
      while (inside(r, c) && !filled(r, c)) {                // over the blanks to the next filled cell (or the end)
        if ((dr && r === endR) || (dc && c === endC)) return dr ? [limitR, c] : [r, limitC];
        r += dr; c += dc;
      }
      return inside(r, c) ? [r, c] : [row, col];
    }
    function fill(down) {
      var r = ctx.range(), list = [];
      if (down && r.r1 === r.r2) { if (!r.r1) return; r.r1 -= 1; }
      if (!down && r.c1 === r.c2) { if (!r.c1) return; r.c1 -= 1; }
      for (var row = down ? r.r1 + 1 : r.r1; row <= r.r2; row++) for (var col = down ? r.c1 : r.c1 + 1; col <= r.c2; col++) list.push([row, col]);
      if (!list.length || list.length > 100000) return;
      ctx.change(function () {
        var cells = ctx.sheet().cells;
        list.forEach(function (at) {
          var from = down ? [r.r1, at[1]] : [at[0], r.c1], source = cells[F.cellName(from[0], from[1])], name = F.cellName(at[0], at[1]);
          if (source) cells[name] = Ops.copyCell(source, at[0] - from[0], at[1] - from[1]); else delete cells[name];
        });
      }, { cells: list.map(function (at) { return F.cellName(at[0], at[1]); }), keepView: false });
    }
    ctx.hooks.key.push(function (event) {
      var ctrl = event.ctrlKey || event.metaKey, key = event.key, sel = ctx.selection();
      if (menu.hidden === false) return false;
      if (ctrl && ARROWS[key]) {
        var d = ARROWS[key], from = event.shiftKey ? [sel.r2, sel.c2] : [sel.r1, sel.c1], to = edge(from[0], from[1], d[0], d[1]);
        if (event.shiftKey) ctx.select(sel.r1, sel.c1, to[0], to[1]); else ctx.select(to[0], to[1]);
        return true;
      }
      if (ctrl && key === "End") { var size = Ops.used(ctx.sheet()); ctx.select(Math.max(size.rows - 1, 0), Math.max(size.cols - 1, 0)); return true; }
      if (ctrl && key === "Home") { ctx.select(0, 0); return true; }
      if (ctrl && !event.shiftKey && !event.altKey && (key === "d" || key === "D")) { fill(true); return true; }
      if (ctrl && !event.shiftKey && !event.altKey && (key === "r" || key === "R")) { fill(false); return true; }
      if (key === " " && event.shiftKey && !ctrl) { var r = ctx.range(); ctx.select(r.r1, 0, r.r2, view.dims.cols - 1, false); return true; }
      if (key === " " && ctrl && !event.shiftKey) { var c = ctx.range(); ctx.select(0, c.c1, view.dims.rows - 1, c.c2, false); return true; }
      if (key === "ContextMenu" || (key === "F10" && event.shiftKey)) {
        var box = view.rect(sel.r1, sel.c1, sel.r1, sel.c1), bounds = ctx.wrap.getBoundingClientRect();
        openMenu(bounds.left + box.left - ctx.wrap.scrollLeft + 8, bounds.top + box.top - ctx.wrap.scrollTop + box.height);
        return true;
      }
      return false;
    });

    // ----- the cell menu ---------------------------------------------------------------------------------------
    var menu = h("div", { "class": "sh-pop sh-menu", role: "menu", "aria-label": t("Cell actions"), hidden: true });
    document.querySelector("main.sheet").appendChild(menu);
    function closeMenu(focus) { menu.hidden = true; menu.textContent = ""; if (focus) ctx.wrap.focus(); }
    // through the page's own copy / cut handlers (sheet.js); the cells are cleared only once the copy is made
    function clipboardWrite(cut) {
      ctx.wrap.focus();
      var done = false;
      try { done = document.execCommand(cut ? "cut" : "copy"); } catch (e) { done = false; }
      if (done) return;
      var text = ctx.copyText(), api = root.navigator.clipboard;
      if (!api || !api.writeText) { if (!cut) return; ctx.say(t("Press Ctrl+X to cut")); return; }
      api.writeText(text).then(function () { if (cut) ctx.clearRange(); }, function () { if (cut) ctx.say(t("Press Ctrl+X to cut")); });
    }
    function pasteNow() {
      var own = ctx.copied(), reading = root.navigator.clipboard && root.navigator.clipboard.readText ? root.navigator.clipboard.readText() : Promise.reject(new Error("none"));
      reading.then(function (text) { ctx.paste(text || own || ""); }, function () {
        if (own) ctx.paste(own); else ctx.say(t("Press Ctrl+V to paste"));
      });
    }
    var ITEMS = [
      ["Cut", function () { clipboardWrite(true); }], ["Copy", function () { clipboardWrite(false); }], ["Paste", pasteNow], null,
      ["Insert row", function () { A["row-insert"](); }], ["Insert column", function () { A["col-insert"](); }],
      ["Delete rows", function () { A["row-delete"](); }], ["Delete columns", function () { A["col-delete"](); }], null,
      ["Sort A to Z", function () { A["sort-asc"](); }], ["Sort Z to A", function () { A["sort-desc"](); }], null,
      ["Freeze up to the selection", function () { freezeAt(false); }], null,
      ["Clear contents", function () { ctx.clearRange(); }]
    ];
    // the rows above and the columns left of the cell stay in sight (Excel's Freeze Panes); frozen: Unfreeze panes
    function frozen() { var s = ctx.sheet(); return !!(s.freeze || s.freezeCols); }
    function freezeAt(off) {
      var s = ctx.sheet(), r = ctx.range();
      ctx.change(function () {
        delete s.freeze; delete s.freezeCols;
        if (off) return;
        if (r.r1) s.freeze = Math.min(r.r1, 1000);
        if (r.c1) s.freezeCols = Math.min(r.c1, 100);
      }, { props: true });
    }
    function openMenu(x, y) {
      menu.textContent = "";
      ITEMS.map(function (item) {
        return item && item[0] === "Freeze up to the selection" && frozen() ? ["Unfreeze panes", function () { freezeAt(true); }] : item;
      }).forEach(function (item) {
        if (!item) { menu.appendChild(h("hr", { role: "separator" })); return; }
        menu.appendChild(h("button", { type: "button", "class": "opt", role: "menuitem", tabindex: "-1", text: t(item[0]), on: { click: function () {
          closeMenu(true);
          item[1]();
        } } }));
      });
      menu.hidden = false;
      var b = menu.parentNode.getBoundingClientRect();
      menu.style.left = Math.max(4, Math.min(x - b.left, b.width - menu.offsetWidth - 8)) + "px";
      menu.style.top = Math.max(4, Math.min(y - b.top, b.height - menu.offsetHeight - 8)) + "px";
      menu.querySelector("button").focus();
    }
    menu.addEventListener("keydown", function (event) {
      var items = Array.prototype.slice.call(menu.querySelectorAll("button")), at = items.indexOf(document.activeElement);
      if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); closeMenu(true); }
      else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      } else if (event.key === "Home" || event.key === "End") { event.preventDefault(); items[event.key === "Home" ? 0 : items.length - 1].focus(); }
      event.stopPropagation();
    });
    document.addEventListener("pointerdown", function (event) { if (!menu.hidden && !menu.contains(event.target)) closeMenu(false); }, true);
    ctx.hooks.pointer.push(function (event) {
      if (event.button !== 2) return false;
      var at = view.cellAt(event.clientX, event.clientY), r = ctx.range();
      if (at.rowHead || at.colHead) return false;
      if (at.row < r.r1 || at.row > r.r2 || at.col < r.c1 || at.col > r.c2) ctx.select(at.row, at.col, at.row, at.col, false);
      ctx.wrap.focus();
      return true;
    });
    ctx.wrap.addEventListener("contextmenu", function (event) {
      if (event.target.closest(".cell-editor")) return;
      event.preventDefault();
      openMenu(event.clientX, event.clientY);
    });
  });
})(window);
