// The notebook kind (CodiCEBook), work on whole cells, as in Jupyter's command mode (a cell selected, none edited):
//   C / X / V      copy, cut, paste the selected cells below (Shift+V above); the copies keep their outputs, with new ids
//   Shift+M        merge the selected cells (one selected: with the one below); the code's stored outputs go
//   Ctrl+Shift+-   split the cell being edited at the cursor (a "-" in the cell's ⋯ menu on a touch screen)
//   Z              undo the last of these (and of find's Replace all); each also says it with an Undo button
//   O / Shift+O    hide or show the selected cells' output / code: written as Jupyter's metadata.jupyter.outputs_hidden
//                  and source_hidden for who edits (saved, so Jupyter shows it the same), on screen only for a reader
//   L              line numbers in every code cell (kept in this browser)
//   H              every key in a list (also the "All keys" button under the notebook)
// The ⋯ button of each cell opens the same actions as a menu, for a touch screen. Undo puts back the cells' exact text,
// so an undone change leaves the cells as they were, byte for byte. window.CodiCEBookCells {undoable(label), undo()}
// is what notebook_find.js uses for its Replace all.
(function (root) {
  "use strict";
  var nb = root.CodiCEBook, R = root.CodiCEBookRender, kit = root.CarlEgidKit;
  if (!nb || !R || !kit) return;
  var M = nb.model, t = kit.t, page = document.querySelector(".nb");
  var clip = [], undos = [], menu = null, help = null, LINES = "codicebook-line-numbers";

  // ----- undo ---------------------------------------------------------------------------------------------------
  function undoable() {
    undos.push({ cells: M.cells.slice(), states: M.cells.map(function (cell) {
      return { cell: cell, raw: cell.raw, data: cell.data ? JSON.parse(JSON.stringify(cell.data)) : null };
    }) });
    if (undos.length > 30) undos.shift();
  }
  function redraw(select, first, last) {
    M.cells.forEach(function (cell) { nb.forget(cell); });
    nb.rebuild();
    if (select >= 0) { nb.select(first === undefined ? select : first); if (last !== undefined && last !== first) nb.select(last, true, true); }
    nb.emit("changed", { structure: true });
  }
  function undo() {
    var back = undos.pop();
    if (!back) return false;
    nb.leave();
    back.states.forEach(function (state) { state.cell.raw = state.raw; state.cell.data = state.data; });
    M.cells = back.cells.slice();
    M.structureChanged = true;
    redraw(Math.max(0, Math.min(nb.selected(), M.cells.length - 1)));
    return true;
  }
  function said(text) { nb.toast(text, function () { undo(); }); }

  // ----- copy, cut, paste -----------------------------------------------------------------------------------------
  function chosen() { var span = nb.range(); return span[0] < 0 ? [] : [span[0], span[1]]; }
  function copy() {
    var span = chosen();
    if (!span.length) return 0;
    clip = [];
    for (var i = span[0]; i <= span[1]; i++) clip.push(JSON.parse(JSON.stringify(M.cell(i))));
    var text = clip.map(function (data) { return root.CodiCEBookModel.sourceOf(data); }).join("\n\n");
    try { if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).catch(function () {}); } catch (error) { /* the cells stay in the page's own clipboard */ }
    return clip.length;
  }
  function cut() {
    var span = chosen();
    if (!nb.editable || !span.length) return;
    copy();
    undoable();
    for (var i = span[1]; i >= span[0]; i--) M.remove(i);
    redraw(Math.min(span[0], M.cells.length - 1));
    said(t("{count} cells cut", { count: clip.length }));
  }
  function paste(above) {
    if (!nb.editable || !clip.length) return;
    var span = chosen(), at = span.length ? (above ? span[0] : span[1] + 1) : M.cells.length;
    undoable();
    clip.forEach(function (data, k) {
      var cell = M.insert(at + k, data.cell_type, root.CodiCEBookModel.sourceOf(data));
      if (data.metadata) cell.data.metadata = JSON.parse(JSON.stringify(data.metadata));
      if (data.cell_type === "code") {
        cell.data.outputs = JSON.parse(JSON.stringify(data.outputs || []));
        cell.data.execution_count = typeof data.execution_count === "number" ? data.execution_count : null;
      }
      if (data.attachments) cell.data.attachments = JSON.parse(JSON.stringify(data.attachments));
    });
    redraw(at, at, at + clip.length - 1);
    said(t("{count} cells pasted", { count: clip.length }));
  }

  // ----- merge and split ------------------------------------------------------------------------------------------
  function merge() {
    var span = chosen();
    if (!nb.editable || !span.length) return;
    if (span[0] === span[1]) span[1] = span[0] + 1;
    if (span[1] >= M.cells.length) return;
    nb.leave();
    undoable();
    var texts = [];
    for (var i = span[0]; i <= span[1]; i++) texts.push(M.source(i).replace(/\s+$/, ""));
    M.setSource(span[0], texts.join("\n\n"));
    if (M.type(span[0]) === "code" && ((M.cell(span[0]).outputs || []).length || M.cell(span[0]).execution_count !== null)) {
      M.setOutputs(span[0], [], null, null);
    }
    for (var j = span[1]; j > span[0]; j--) M.remove(j);
    redraw(span[0]);
    said(t("{count} cells merged", { count: span[1] - span[0] + 1 }));
  }
  function split(index, at) {
    if (!nb.editable || index < 0) return;
    nb.leave();
    var text = M.source(index);
    if (at < 0 || at > text.length) at = text.length;
    undoable();
    M.setSource(index, text.slice(0, at).replace(/\n$/, ""));
    M.insert(index + 1, M.type(index), text.slice(at).replace(/^\n/, ""));
    redraw(index + 1);
    nb.edit(index + 1, 0);
    said(t("Cell split"));
  }

  // ----- hiding code or output, line numbers --------------------------------------------------------------------
  function fold(which, only) {
    var span = only === undefined ? chosen() : [only, only];
    if (!span.length) return;
    var flag = which === "in" ? "source_hidden" : "outputs_hidden", cls = which === "in" ? "is-in-hidden" : "is-out-hidden";
    var first = nb.cellOf(nb.anchorOf(span[0])), hide = !(first && first.classList.contains(cls)), wrote = false;
    if (which === "in" && hide) nb.leave();
    for (var i = span[0]; i <= span[1]; i++) {
      var section = nb.cellOf(nb.anchorOf(i));
      if (section) section.classList.toggle(cls, hide);
      if (!nb.editable) continue;
      var data = M.cell(i), meta = data.metadata = data.metadata || {}, jupyter = meta.jupyter || {};
      if ((jupyter[flag] === true) === hide) continue;
      if (hide) { jupyter[flag] = true; meta.jupyter = jupyter; } else { delete jupyter[flag]; if (!Object.keys(jupyter).length) delete meta.jupyter; }
      M.cells[i].raw = null;
      wrote = true;
      nb.emit("changed", { index: i });
    }
    return wrote;
  }
  function stored() { try { return root.localStorage.getItem(LINES) === "1"; } catch (error) { return false; } }
  function lines(on) {
    page.classList.toggle("nb-lines", on);
    try { root.localStorage.setItem(LINES, on ? "1" : "0"); } catch (error) { /* this browser keeps nothing */ }
    for (var i = 0; i < M.cells.length; i++) if (M.type(i) === "code") nb.refresh(i);
  }
  if (stored()) lines(true);

  // ----- the list of keys -------------------------------------------------------------------------------------------
  var KEYS = [
    ["Enter", "Edit the cell"], ["Esc", "Leave the cell"], ["Shift+Enter", "Run the cell and go to the next"],
    ["J / K", "Next / previous cell"], ["Shift+J / K", "Select more cells"], ["A / B", "Add a cell above / below"],
    ["M / Y", "Make it code / text"], ["C / X / V", "Copy / cut / paste cells (Shift+V: above)"],
    ["Shift+M", "Merge the selected cells"], ["Ctrl+Shift+-", "Split the cell at the cursor"], ["D D", "Delete the cells"],
    ["Z", "Undo the last change to cells"], ["O / Shift+O", "Hide or show the output / the code"],
    ["L", "Line numbers"], ["F", "Find and replace in every cell"], ["H", "This list"], ["Ctrl+S", "Save"]
  ];
  function closeHelp() { if (help) { help.remove(); help = null; } }
  function showHelp() {
    if (help) { closeHelp(); return; }
    closeMenu();
    help = R.el("div", "nb-help");
    help.setAttribute("role", "dialog");
    help.setAttribute("aria-label", t("Keys"));
    var head = R.el("div", "nb-help-head");
    head.appendChild(R.el("h2", "", t("Keys")));
    var close = head.appendChild(R.el("button", "nb-help-close", "×"));
    close.type = "button";
    close.setAttribute("aria-label", t("Close"));
    close.addEventListener("click", closeHelp);
    help.appendChild(head);
    var list = R.el("dl", "nb-help-list");
    KEYS.forEach(function (pair) {
      var keys = R.el("dt");
      pair[0].split(" / ").forEach(function (key, n) { if (n) keys.appendChild(document.createTextNode(" / ")); keys.appendChild(R.el("kbd", "", key)); });
      list.appendChild(keys);
      list.appendChild(R.el("dd", "", t(pair[1])));
    });
    help.appendChild(list);
    help.addEventListener("keydown", function (event) { if (event.key === "Escape" || event.key === "h" || event.key === "H") { event.preventDefault(); event.stopPropagation(); closeHelp(); } });
    document.body.appendChild(help);
    close.focus();
  }

  // ----- the ⋯ menu of a cell ----------------------------------------------------------------------------------------
  function closeMenu(back) { if (!menu) return; var anchor = menu.anchor; menu.node.remove(); menu = null; if (back && anchor) anchor.focus(); }
  function openMenu(index, anchor, at) {
    closeMenu();
    if (nb.selected() < 0 || index < nb.range()[0] || index > nb.range()[1]) nb.select(index, false);
    var node = R.el("div", "nb-menu");
    node.setAttribute("role", "menu");
    function item(label, run, off) {
      var b = node.appendChild(R.el("button", "nb-menu-item", label));
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.disabled = !!off;
      b.addEventListener("click", function () { closeMenu(false); run(); });
    }
    var editable = nb.editable, section = nb.cellOf(nb.anchorOf(index));
    item(t("Copy"), copy);
    if (editable) {
      item(t("Cut"), cut);
      item(t("Paste below"), function () { paste(false); }, !clip.length);
      item(t("Merge with the cell below"), merge, index >= M.cells.length - 1 && nb.range()[0] === nb.range()[1]);
      if (at >= 0) item(t("Split at the cursor"), function () { split(index, at); });
    }
    item(section && section.classList.contains("is-in-hidden") ? t("Show the code") : t("Hide the code"), function () { fold("in"); });
    if (M.type(index) === "code") item(section && section.classList.contains("is-out-hidden") ? t("Show the output") : t("Hide the output"), function () { fold("out"); });
    item(page.classList.contains("nb-lines") ? t("Hide line numbers") : t("Show line numbers"), function () { lines(!page.classList.contains("nb-lines")); });
    item(t("Find and replace"), function () { if (root.CodiCEBookFind) root.CodiCEBookFind.open(); });
    item(t("Keys"), showHelp);
    if (undos.length && editable) item(t("Undo"), undo);
    document.body.appendChild(node);
    var box = anchor.getBoundingClientRect(), width = node.offsetWidth;
    node.style.top = Math.round(box.bottom + root.scrollY + 4) + "px";
    node.style.left = Math.round(Math.max(8, Math.min(box.right - width, root.innerWidth - width - 8)) + root.scrollX) + "px";
    menu = { node: node, anchor: anchor };
    var first = node.querySelector("button:not([disabled])");
    if (first) first.focus({ preventScroll: true });
  }
  var cursorAt = -1;                                        // where the caret was when the ⋯ button was pressed
  document.addEventListener("pointerdown", function (event) {
    var more = event.target.closest && event.target.closest('[data-act="more"]');
    cursorAt = more && nb.editing() === nb.indexOf(more) ? nb.cursor() : -1;
    if (menu && !menu.node.contains(event.target) && !more) closeMenu(false);
    if (help && !help.contains(event.target)) closeHelp();
  }, true);
  nb.on("more", function (index) {
    var anchor = nb.cellOf(nb.anchorOf(index)).querySelector('[data-act="more"]');
    if (menu && menu.anchor === anchor) { closeMenu(true); return; }
    openMenu(index, anchor, nb.editing() === index || cursorAt >= 0 ? cursorAt : -1);
    cursorAt = -1;
  });
  nb.on("fold", function (change) { fold(change.which, change.index); });

  // ----- the keys -------------------------------------------------------------------------------------------------------
  document.addEventListener("keydown", function (event) {
    if (menu && menu.node.contains(document.activeElement)) {
      event.stopPropagation();
      var items = Array.prototype.slice.call(menu.node.querySelectorAll("button:not([disabled])")), at = items.indexOf(document.activeElement);
      if (event.key === "Escape") { event.preventDefault(); closeMenu(true); }
      else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      } else if (event.key === "Tab") closeMenu(false);
      return;
    }
    var ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && event.shiftKey && (event.key === "-" || event.key === "_" || event.code === "Minus") && nb.editing() >= 0) {
      event.preventDefault();
      event.stopPropagation();
      split(nb.editing(), nb.cursor());
      return;
    }
    if (nb.editing() >= 0 || event.defaultPrevented || ctrl || event.altKey) return;
    var target = event.target;
    if (target && target.closest && target.closest("textarea, input, select, [contenteditable='true'], .nb-help")) return;
    var key = event.key, handled = true;
    if (key === "h" || key === "H") showHelp();
    else if (key === "l" || key === "L") lines(!page.classList.contains("nb-lines"));
    else if (key === "c") { if (!copy()) handled = false; else nb.toast(t("{count} cells copied", { count: clip.length })); }
    else if (key === "o" || key === "O") fold(event.shiftKey ? "in" : "out");
    else if (!nb.editable) handled = false;
    else if (key === "x") cut();
    else if (key === "v") paste(false);
    else if (key === "V") paste(true);
    else if (key === "M") merge();
    else if (key === "z") { if (!undo()) handled = false; }
    else handled = false;
    if (handled) event.preventDefault();
  });

  var keysLine = document.querySelector(".nb-keys");
  if (keysLine) {
    var all = keysLine.appendChild(R.el("button", "nb-keys-all", t("All keys (H)")));
    all.type = "button";
    all.addEventListener("click", showHelp);
  }
  root.CodiCEBookCells = { undoable: undoable, undo: undo, copy: copy, paste: paste, merge: merge, split: split, fold: fold, lines: lines, help: showHelp };
})(window);
