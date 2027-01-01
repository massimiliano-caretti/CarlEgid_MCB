// The notebook kind (CodiCEBook), find and replace in every cell: F (or Ctrl+F) with no cell being edited opens a bar
// over the notebook (inside a cell being edited, Ctrl+F stays the editor's own search). It looks in the cells' text
// (code and Markdown as written), counts the matches ("2 of 7"), Enter / Shift+Enter (or the arrows) go to the next /
// previous one: its cell is selected and scrolled to, the matches in view painted (CSS Highlight API, where the browser
// has it). Match case is a toggle. For who edits: Replace changes the current match, Replace all every match in every
// cell, as one change (Z or the Undo in its note puts every cell back as it was). Esc closes.
(function (root) {
  "use strict";
  var nb = root.CodiCEBook, R = root.CodiCEBookRender, kit = root.CarlEgidKit;
  if (!nb || !R || !kit) return;
  var M = nb.model, t = kit.t, bar = null, matches = [], at = -1;
  var paints = typeof root.Highlight === "function" && root.CSS && CSS.highlights;

  function el(tag, cls, text) { return R.el(tag, cls, text); }
  function pattern() {
    var text = bar.find.value;
    if (!text) return null;
    return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), bar.matchCase ? "g" : "gi");
  }
  function search(keep) {
    var re = pattern(), was = matches[at];
    matches = [];
    if (re) {
      for (var i = 0; i < M.cells.length; i++) {
        var text = M.source(i), found;
        re.lastIndex = 0;
        while ((found = re.exec(text))) {
          if (!found[0].length) { re.lastIndex++; continue; }
          matches.push({ cell: i, start: found.index, end: found.index + found[0].length });
        }
      }
    }
    at = -1;
    if (matches.length) {
      at = 0;
      if (keep && was) for (var k = 0; k < matches.length; k++) if (matches[k].cell > was.cell || (matches[k].cell === was.cell && matches[k].start >= was.start)) { at = k; break; }
    }
    show(false);
  }
  function count() {
    bar.count.textContent = !bar.find.value ? "" : matches.length ? t("{current} of {total}", { current: at + 1, total: matches.length }) : t("No matches");
    bar.count.classList.toggle("is-none", !!bar.find.value && !matches.length);
    bar.one.disabled = bar.every.disabled = !matches.length;
  }
  function paint() {
    if (!paints) return;
    CSS.highlights.delete("nb-find");
    CSS.highlights.delete("nb-find-now");
    var re = pattern(), now = matches[at];
    if (!re || !bar || bar.node.hidden) return;
    var all = new root.Highlight(), current = new root.Highlight();
    var seen = {};
    matches.forEach(function (match) { seen[match.cell] = 1; });
    Object.keys(seen).forEach(function (key) {
      var index = +key, section = nb.cellOf(nb.anchorOf(index)), input = section && section.querySelector(".nb-input");
      if (!input || nb.editing() === index) return;
      var walker = document.createTreeWalker(input, NodeFilter.SHOW_TEXT), node, nth = 0;
      var wanted = now && now.cell === index ? matches.filter(function (m) { return m.cell === index; }).indexOf(now) : -1;
      while ((node = walker.nextNode())) {
        if (node.parentNode.closest(".nb-ln")) continue;
        re.lastIndex = 0;
        var found;
        while ((found = re.exec(node.data))) {
          if (!found[0].length) { re.lastIndex++; continue; }
          var range = document.createRange();
          range.setStart(node, found.index);
          range.setEnd(node, found.index + found[0].length);
          (nth === wanted ? current : all).add(range);
          nth++;
        }
      }
    });
    CSS.highlights.set("nb-find", all);
    CSS.highlights.set("nb-find-now", current);
  }
  function show(scroll) {
    count();
    var now = matches[at];
    if (now && scroll !== false) {
      if (nb.editing() >= 0 && nb.editing() !== now.cell) nb.leave();
      nb.select(now.cell, true);
    }
    paint();
    if (bar && scroll !== false) bar.find.focus();
  }
  function step(by) {
    if (!matches.length) return;
    at = (at + by + matches.length) % matches.length;
    show(true);
  }
  function rewrite(index, edits) {             // edits: [{start, end}] of one cell, any order
    var text = M.source(index), replacement = bar.replace.value;
    edits.slice().sort(function (a, b) { return b.start - a.start; }).forEach(function (edit) {
      text = text.slice(0, edit.start) + replacement + text.slice(edit.end);
    });
    M.setSource(index, text);
    nb.refresh(index);
    nb.emit("changed", { index: index });
  }
  function replaceOne() {
    var now = matches[at];
    if (!nb.editable || !now) return;
    nb.leave();
    if (root.CodiCEBookCells) root.CodiCEBookCells.undoable();
    rewrite(now.cell, [now]);
    search(true);
    show(true);
  }
  function replaceAll() {
    if (!nb.editable || !matches.length) return;
    nb.leave();
    if (root.CodiCEBookCells) root.CodiCEBookCells.undoable();
    var total = matches.length, by = {};
    matches.forEach(function (match) { (by[match.cell] = by[match.cell] || []).push(match); });
    Object.keys(by).forEach(function (index) { rewrite(+index, by[index]); });
    search(false);
    nb.toast(t("Replaced {count}", { count: total }), root.CodiCEBookCells ? function () { root.CodiCEBookCells.undo(); if (bar && !bar.node.hidden) search(false); } : null);
  }

  function build() {
    var node = el("div", "nb-find");
    node.setAttribute("role", "search");
    node.setAttribute("aria-label", t("Find and replace"));
    function field(cls, label) {
      var input = el("input", cls);
      input.type = "text";
      input.placeholder = label;
      input.setAttribute("aria-label", label);
      return input;
    }
    function button(cls, text, label, run) {
      var b = el("button", cls, text);
      b.type = "button";
      if (label) { b.setAttribute("aria-label", label); b.title = label; }
      b.addEventListener("click", run);
      return b;
    }
    var made = { node: node, matchCase: false };
    var row1 = node.appendChild(el("div", "nb-find-row")), row2 = node.appendChild(el("div", "nb-find-row nb-find-replace"));
    made.find = row1.appendChild(field("nb-find-text", t("Find")));
    made.count = row1.appendChild(el("span", "nb-find-count"));
    made.count.setAttribute("aria-live", "polite");
    var aa = row1.appendChild(button("nb-find-opt", "Aa", t("Match case"), function () {
      made.matchCase = !made.matchCase;
      aa.setAttribute("aria-pressed", String(made.matchCase));
      search(true);
    }));
    aa.setAttribute("aria-pressed", "false");
    row1.appendChild(button("nb-find-nav", "↑", t("Previous match"), function () { step(-1); }));
    row1.appendChild(button("nb-find-nav", "↓", t("Next match"), function () { step(1); }));
    row1.appendChild(button("nb-find-close", "×", t("Close"), close));
    made.replace = row2.appendChild(field("nb-find-with", t("Replace with")));
    made.one = row2.appendChild(button("nb-find-one", t("Replace"), "", replaceOne));
    made.every = row2.appendChild(button("nb-find-all", t("Replace all"), "", replaceAll));
    made.row2 = row2;
    made.find.addEventListener("input", function () { search(false); show(false); });
    node.addEventListener("keydown", function (event) {
      event.stopPropagation();                         // the notebook's own keys stay out of the bar
      if (event.key === "Escape") { event.preventDefault(); close(); }
      else if (event.key === "Enter" && event.target === made.find) { event.preventDefault(); step(event.shiftKey ? -1 : 1); }
      else if (event.key === "Enter" && event.target === made.replace) { event.preventDefault(); if (event.ctrlKey || event.metaKey) replaceAll(); else replaceOne(); }
      else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && event.target === made.find) { event.preventDefault(); step(event.key === "ArrowDown" ? 1 : -1); }
    });
    document.body.appendChild(node);
    return made;
  }
  function open() {
    if (!bar) bar = build();
    var chosen = nb.selectedText ? nb.selectedText() : "";
    if (nb.editing() >= 0) nb.leave();
    bar.node.hidden = false;
    bar.row2.hidden = !nb.editable;
    if (chosen && chosen.indexOf("\n") < 0) bar.find.value = chosen;
    bar.find.focus();
    bar.find.select();
    search(false);
  }
  function close() {
    if (!bar) return;
    bar.node.hidden = true;
    paint();
    var index = nb.selected();
    if (index >= 0) nb.select(index, false);
  }

  document.addEventListener("keydown", function (event) {
    if (nb.editing() >= 0 || event.defaultPrevented || event.altKey) return;
    var target = event.target, ctrl = event.ctrlKey || event.metaKey;
    if (event.key === "Escape" && bar && !bar.node.hidden) { event.preventDefault(); close(); return; }
    if (target && target.closest && target.closest("textarea, input, select, [contenteditable='true']")) return;
    if ((ctrl && !event.shiftKey && (event.key === "f" || event.key === "F")) || (!ctrl && event.key === "f")) {
      event.preventDefault();
      open();
    }
  });
  nb.on("changed", function () { if (bar && !bar.node.hidden && document.activeElement !== bar.find) search(true); });
  root.CodiCEBookFind = { open: open, close: close };
})(window);
