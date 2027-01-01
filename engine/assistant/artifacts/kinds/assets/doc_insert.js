// The document kind, what the editor inserts and the page's own menus (needs doc_editor.js):
//   table menu    rows above / below, columns left / right, delete a row / a column / the table, a column's
//                 alignment (kept as the pipe table's :--: marks); from the Table button while the caret is in a
//                 table, the small button over the table, or a right click in a cell. Each change replaces the
//                 table as one native edit (Ctrl+Z undoes it)
//   insert menu   horizontal line, page break (\pagebreak: a new page when printed), table of contents ([TOC]: the
//                 headings, refreshed while editing), footnote ([^n] at the caret, its text asked in a popover; the
//                 notes listed at the end, numbered by where they are cited; a click on a mark or a note edits it)
//   highlight     ==text== (a background colour while editing, a <mark> once saved); again on highlighted text removes it
//   download      Markdown, web page (the document alone) and print / PDF (the browser's print), in view and edit mode;
//                 Word (.docx) and PDF (.pdf) made by the engine from the saved version (carlegid.export; unsaved
//                 changes are saved first), offered only where the bridge lists them (carlegid.exportFormats: not in an
//                 exported page nor a page opened alone)
(function (root) {
  "use strict";
  var E = root.CarlEgidDocEditor, Office = root.CarlEgidOffice;
  if (!E) return;
  var t = E.t, doc = E.doc, esc = E.escapeHtml, tableButton = null, menu = null;

  // ----- a small menu of actions under an anchor ---------------------------------------------------------------
  function closeMenu() { if (menu) { menu.remove(); menu = null; } }
  function openMenu(anchor, items) {
    closeMenu();
    E.closePop();
    menu = document.createElement("div");
    menu.className = "doc-menu";
    menu.setAttribute("role", "menu");
    items.forEach(function (item) {
      if (!item) { menu.appendChild(document.createElement("hr")); return; }
      var b = document.createElement("button");
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.setAttribute("data-menu", item[0]);
      b.textContent = item[1];
      b.addEventListener("mousedown", function (event) { event.preventDefault(); });
      b.addEventListener("click", function () { closeMenu(); item[2](); });
      menu.appendChild(b);
    });
    document.body.appendChild(menu);
    var r = anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : anchor;
    menu.style.top = (r.bottom + root.scrollY + 4) + "px";
    menu.style.left = Math.max(8, Math.min(r.left + root.scrollX, root.scrollX + document.documentElement.clientWidth - menu.offsetWidth - 8)) + "px";
    menu.querySelector("button").focus();
    menu.addEventListener("keydown", function (event) {
      var all = Array.prototype.slice.call(menu.querySelectorAll("button")), i = all.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); all[(i + (event.key === "ArrowDown" ? 1 : -1) + all.length) % all.length].focus(); }
      if (event.key === "Escape") { event.preventDefault(); closeMenu(); doc.focus(); E.restoreRange(); }
    });
  }
  document.addEventListener("pointerdown", function (event) {
    if (menu && !menu.contains(event.target)) closeMenu();
  });

  // ----- tables ------------------------------------------------------------------------------------------------
  function grid(table) {
    return Array.prototype.filter.call(table.rows, function (row) { return row.closest("table") === table; });
  }
  function where() {
    var r = E.range(), cell = r && E.cellOf(r.startContainer);
    if (!cell || !doc.contains(cell)) return null;
    var table = cell.closest("table"), rows = grid(table), row = rows.indexOf(cell.parentNode);
    return { table: table, rows: rows, row: row, col: Array.prototype.indexOf.call(cell.parentNode.cells, cell) };
  }
  function emptyCell(tag, like) {
    var c = document.createElement(tag), align = like && like.style.textAlign;
    c.appendChild(document.createElement("br"));
    if (align) c.style.textAlign = align;
    return c;
  }
  function retag(cell, tag) {
    var c = document.createElement(tag);
    while (cell.firstChild) c.appendChild(cell.firstChild);
    if (cell.style.textAlign) c.style.textAlign = cell.style.textAlign;
    return c;
  }
  // the table changed on a copy, written back as one native edit; the caret goes to [row, col]
  function tableEdit(change) {
    var at = where();
    if (!at) return;
    var copy = at.table.cloneNode(true), next = change(copy, grid(copy), at);
    var index = Array.prototype.indexOf.call(doc.querySelectorAll("table"), at.table);
    if (copy.tHead && !copy.tHead.rows.length) copy.deleteTHead();
    var first = !copy.tHead && copy.tBodies.length && copy.tBodies[0].rows[0];
    if (first) {                                                   // a header row is what Markdown needs first
      var head = copy.createTHead().insertRow();
      Array.prototype.slice.call(first.cells).forEach(function (cell) { head.appendChild(retag(cell, "th")); });
      first.remove();
    }
    var wrap = at.table.parentNode.classList.contains("table-wrap") ? at.table.parentNode : at.table;
    if (!next || !grid(copy).length || !grid(copy)[0].cells.length) { E.replace(wrap, "<p><br></p>"); return; }
    E.replace(at.table, copy.outerHTML);
    var table = doc.querySelectorAll("table")[index], rows = table ? grid(table) : [], r = rows[Math.min(next[0], rows.length - 1)];
    var cell = r && r.cells[Math.max(0, Math.min(next[1], r.cells.length - 1))];
    if (cell) { E.caret(cell, 0); E.rememberRange(); }
  }
  function closestTable() {
    var s = root.getSelection(), n = s.anchorNode;
    return n && (n.nodeType === 1 ? n : n.parentNode).closest("table");
  }
  function addRow(copy, rows, at, below) {
    var source = rows[at.row], fresh = document.createElement("tr"), header = at.row === 0 && !below;
    Array.prototype.forEach.call(source.cells, function (c) { fresh.appendChild(emptyCell(header ? "th" : "td", c)); });
    if (header) {                                                  // above the header: the new row is the header
      var old = document.createElement("tr");
      Array.prototype.slice.call(source.cells).forEach(function (c) { old.appendChild(retag(c, "td")); });
      source.parentNode.insertBefore(fresh, source);
      source.remove();
      (copy.tBodies[0] || copy.createTBody()).insertBefore(old, (copy.tBodies[0] || {}).firstChild || null);
      return [0, at.col];
    }
    if (at.row === 0) (copy.tBodies[0] || copy.createTBody()).insertBefore(fresh, copy.tBodies[0].firstChild);
    else source.parentNode.insertBefore(fresh, below ? source.nextSibling : source);
    return [below ? at.row + 1 : at.row, at.col];
  }
  function addCol(copy, rows, at, right) {
    rows.forEach(function (row, i) {
      var ref = row.cells[at.col] || null, c = emptyCell(i === 0 && row.parentNode.nodeName === "THEAD" ? "th" : "td");
      row.insertBefore(c, ref ? (right ? ref.nextSibling : ref) : null);
    });
    return [at.row, right ? at.col + 1 : at.col];
  }
  function dropRow(copy, rows, at) { rows[at.row].remove(); return [Math.max(0, at.row - 1), at.col]; }
  function dropCol(copy, rows, at) {
    rows.forEach(function (row) { if (row.cells[at.col]) row.cells[at.col].remove(); });
    return [at.row, Math.max(0, at.col - 1)];
  }
  function align(side) {
    return function (copy, rows, at) {
      rows.forEach(function (row) { var c = row.cells[at.col]; if (c) c.style.textAlign = side === "left" ? "" : side; });
      return [at.row, at.col];
    };
  }
  function tableMenu(anchor) {
    if (!where()) return false;
    openMenu(anchor, [
      ["row-above", t("Insert row above"), function () { tableEdit(function (c, r, a) { return addRow(c, r, a, false); }); }],
      ["row-below", t("Insert row below"), function () { tableEdit(function (c, r, a) { return addRow(c, r, a, true); }); }],
      ["col-left", t("Insert column left"), function () { tableEdit(function (c, r, a) { return addCol(c, r, a, false); }); }],
      ["col-right", t("Insert column right"), function () { tableEdit(function (c, r, a) { return addCol(c, r, a, true); }); }],
      null,
      ["align-left", t("Align column left"), function () { tableEdit(align("left")); }],
      ["align-center", t("Align column center"), function () { tableEdit(align("center")); }],
      ["align-right", t("Align column right"), function () { tableEdit(align("right")); }],
      null,
      ["delete-row", t("Delete row"), function () { tableEdit(dropRow); }],
      ["delete-col", t("Delete column"), function () { tableEdit(dropCol); }],
      ["delete-table", t("Delete table"), function () { tableEdit(function () { return null; }); }]
    ]);
    return true;
  }
  // the small "table" button over the table the caret is in (touch: a tap in a cell shows it)
  function placeTableButton() {
    var table = E.editing() && closestTable();
    if (!table || !doc.contains(table)) { if (tableButton) tableButton.hidden = true; return; }
    if (!tableButton) {
      tableButton = document.createElement("button");
      tableButton.type = "button";
      tableButton.className = "doc-table-btn";
      tableButton.textContent = "⋯";
      tableButton.title = t("Table options");
      tableButton.setAttribute("aria-label", t("Table options"));
      tableButton.addEventListener("mousedown", function (event) { event.preventDefault(); E.rememberRange(); });
      tableButton.addEventListener("click", function () { tableMenu(tableButton); });
      document.body.appendChild(tableButton);
    }
    var r = table.getBoundingClientRect();
    tableButton.hidden = false;
    tableButton.style.top = (r.top + root.scrollY - 14) + "px";
    tableButton.style.left = Math.min(r.right + root.scrollX - 14, root.scrollX + document.documentElement.clientWidth - 34) + "px";
  }
  document.addEventListener("selectionchange", placeTableButton);
  doc.addEventListener("contextmenu", function (event) {
    if (!E.editing() || !E.cellOf(event.target)) return;
    var s = root.getSelection();
    if (!s.rangeCount || !E.cellOf(s.anchorNode)) E.caret(E.cellOf(event.target), 0);
    E.rememberRange();
    event.preventDefault();
    tableMenu({ bottom: event.clientY, left: event.clientX });
  });

  // ----- table of contents -------------------------------------------------------------------------------------
  function slug(text, used) {
    var base = text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || "section", id = base, n = 2;
    while (used[id]) id = base + "-" + n++;
    used[id] = 1;
    return id;
  }
  function contents() {
    var navs = doc.querySelectorAll("nav[data-toc]");
    if (!navs.length) return;
    var heads = Array.prototype.filter.call(doc.querySelectorAll("h1,h2,h3,h4"), function (h) { return !h.closest("nav,section[data-footnotes]") && h.textContent.trim(); });
    var used = {}, titled = heads.filter(function (h) { return h.nodeName === "H1"; }).length === 1;
    var html = heads.filter(function (h) { return !(titled && h.nodeName === "H1"); }).map(function (h) {
      if (!h.id || used[h.id]) h.id = slug(h.textContent, used); else used[h.id] = 1;
      return '<li class="toc-' + h.nodeName.charAt(1) + '"><a href="#' + esc(h.id) + '">' + esc(h.textContent.trim()) + "</a></li>";
    }).join("");
    navs.forEach(function (nav) {
      nav.contentEditable = "false";
      var list = nav.querySelector("ol") || nav.appendChild(document.createElement("ol"));
      if (list.innerHTML !== html) list.innerHTML = html;
      if (!html) list.setAttribute("data-empty", t("Table of contents: add headings to fill it"));
      else list.removeAttribute("data-empty");
    });
  }
  function block(html) { E.insert(html + "<p><br></p>"); }

  // ----- footnotes ---------------------------------------------------------------------------------------------
  var notes = {};                    // id -> the note's HTML, kept while the page is open (an undone mark keeps its note)
  function section() { return doc.querySelector("section[data-footnotes]"); }
  function readNotes() {
    var s = section();
    if (s) s.querySelectorAll("li[data-fn]").forEach(function (li) {
      var copy = li.cloneNode(true);
      copy.querySelectorAll(".fn-back").forEach(function (a) { a.remove(); });
      notes[li.getAttribute("data-fn")] = { html: copy.innerHTML.trim(), unused: li.hasAttribute("data-unused") };
    });
  }
  // the marks numbered in reading order, the list at the end rebuilt to match (only when it differs)
  function renumber() {
    var order = [], s = section();
    doc.querySelectorAll("sup[data-fn]").forEach(function (sup) {
      var id = sup.getAttribute("data-fn"), n = order.indexOf(id);
      if (n < 0) { order.push(id); n = order.length - 1; }
      sup.contentEditable = "false";
      var a = sup.querySelector("a") || sup.appendChild(document.createElement("a"));
      if (a.textContent !== String(n + 1)) a.textContent = String(n + 1);
      a.setAttribute("href", "#fn-" + id);
    });
    var items = order.filter(function (id) { return notes[id]; }).map(function (id) {
      return '<li id="fn-' + esc(id) + '" data-fn="' + esc(id) + '">' + notes[id].html + "</li>";
    }).concat(Object.keys(notes).filter(function (id) { return notes[id].unused && order.indexOf(id) < 0; }).map(function (id) {
      return '<li data-fn="' + esc(id) + '" data-unused>' + notes[id].html + "</li>";
    })).join("");
    if (!items) { if (s) s.remove(); return; }
    if (!s) {
      s = document.createElement("section");
      s.className = "footnotes";
      s.setAttribute("data-footnotes", "");
      s.innerHTML = "<hr><ol></ol>";
      doc.appendChild(s);
    }
    s.contentEditable = "false";
    var list = s.querySelector("ol");
    if (list.innerHTML !== items) list.innerHTML = items;
    if (s !== doc.lastElementChild) doc.appendChild(s);
  }
  function notePop(anchor, id) {
    var note = notes[id], holder = document.createElement("div");
    holder.innerHTML = note ? note.html : "";
    E.popover(anchor, function (p) {
      var text = E.field(p, t("Footnote text"), holder.textContent), row = document.createElement("div");
      row.className = "row";
      p.appendChild(row);
      function apply() {
        var value = text.value.trim();
        if (!value) { text.focus(); return; }
        E.closePop();
        notes[id] = { html: esc(value), unused: false };
        if (!doc.querySelector('sup[data-fn="' + CSS.escape(id) + '"]')) E.insert('<sup class="fn-ref" data-fn="' + esc(id) + '"><a href="#fn-' + esc(id) + '">#</a></sup>\u200b');
        renumber();
        E.changed();
      }
      E.action(row, note ? t("Apply") : t("Insert footnote"), true, apply);
      E.action(row, t("Cancel"), false, E.closePop);
      text.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); apply(); } if (e.key === "Escape") E.closePop(); });
    });
  }
  function newNote(anchor) {
    readNotes();
    var n = 1;
    while (notes[String(n)] || doc.querySelector('sup[data-fn="' + n + '"]')) n++;
    notePop(anchor, String(n));
  }
  doc.addEventListener("click", function (event) {
    if (!E.editing()) return;
    var mark = event.target.closest("sup[data-fn], section[data-footnotes] li[data-fn]");
    if (!mark || !doc.contains(mark)) return;
    event.preventDefault();
    readNotes();
    notePop(mark, mark.getAttribute("data-fn"));
  });

  // ----- highlight ---------------------------------------------------------------------------------------------
  function highlight() {
    var r = E.range();
    if (!r) return;
    var holder = r.commonAncestorContainer, mark = (holder.nodeType === 1 ? holder : holder.parentNode).closest("mark, span[style*=background]");
    if (mark && doc.contains(mark)) { E.replace(mark, mark.innerHTML); return; }
    if (r.collapsed) return;
    E.command("styleWithCSS", true);
    E.command("hiliteColor", "#fde68a");
    E.command("styleWithCSS", false);
  }

  // ----- download / print --------------------------------------------------------------------------------------
  function fileName(ext) {
    var title = (document.title || "document").trim().replace(/[\\/:*?"<>|]+/g, "").slice(0, 80) || "document";
    return title + "." + ext;
  }
  var note = document.createElement("div"), noteTimer = 0;      // what a download says, in view and edit mode alike
  note.className = "doc-note";
  note.setAttribute("role", "status");
  document.body.appendChild(note);
  function say(message) {
    note.textContent = message;
    clearTimeout(noteTimer);
    noteTimer = setTimeout(function () { note.textContent = ""; }, 6000);
  }
  function save(name, text, type) {
    var g = root.carlegid;
    if (Office.downloadable()) { Office.download(name, text, type); return; }
    if (g && g.files && typeof g.files.download === "function") {
      Promise.resolve(g.files.download(name, text, type)).catch(function () { say(t(Office.NO_DOWNLOAD)); });
      return;
    }
    say(t(Office.NO_DOWNLOAD));
  }
  function webPage() {
    var copy = doc.cloneNode(true);
    copy.removeAttribute("contenteditable");
    copy.querySelectorAll("[contenteditable]").forEach(function (n) { n.removeAttribute("contenteditable"); });
    copy.querySelectorAll("img").forEach(function (n) { n.setAttribute("src", root.CarlEgidAssets.stored(n.getAttribute("src") || "")); });
    var style = Array.prototype.map.call(document.querySelectorAll("style"), function (s) { return s.textContent; }).join("\n");
    return "<!doctype html>\n<html lang=\"" + esc(document.documentElement.lang || "en") + "\"><head><meta charset=\"utf-8\">" +
      "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>" + esc(document.title) + "</title><style>" +
      style.replace(/<\/style/gi, "<\\/style") + "</style></head><body>" + copy.outerHTML + "</body></html>\n";
  }
  var ENGINE_EXPORTS = [["docx", "Word document (.docx)"], ["pdf", "PDF document (.pdf)"]], exportable = null;
  function engineFormats() {        // asked once, at the menu's first opening; [] without a working bridge
    var g = root.carlegid;
    if (exportable) return exportable;
    if (!g || typeof g.exportFormats !== "function") return Promise.resolve([]);
    var late = new Promise(function (done) { setTimeout(function () { done(null); }, 1500); });
    exportable = Promise.race([Promise.resolve(g.exportFormats()).catch(function () { return []; }), late]).then(function (found) {
      if (found === null) exportable = null;       // no answer yet: asked again at the next opening
      return Array.isArray(found) ? found : [];
    });
    return exportable;
  }
  function engineExport(format) {       // the engine makes it from the saved version: unsaved changes are saved first
    var dirty = E.control && E.control.isDirty();
    Promise.resolve(dirty ? E.control.save() : true).then(function (saved) {
      if (!saved) return;                 // not saved: the bar says why
      say(t("Preparing the file…"));
      return Promise.resolve(root.carlegid.export(format)).then(function (done) {
        say(t("Downloaded {name}", { name: (done && done.name) || fileName(format) }));
      }, function (error) { say(String((error && error.message) || error)); });
    });
  }
  // the .md as Save writes it: md_convert.js and its sanitizer come in the on-demand file, waited for (never skipped)
  function markdownFile() {
    var wait = !root.CarlEgidMarkdown;
    if (wait) say(t("Preparing the file…"));
    E.tools().then(function () {
      if (wait) say("");
      save(fileName("md"), root.CarlEgidMarkdown.fromNode(doc), "text/markdown");
    }, function (error) { say(String((error && error.message) || error)); });
  }
  function downloadMenu(anchor) {
    engineFormats().then(function (formats) {
      var items = [
        ["md", t("Markdown (.md)"), markdownFile],
        ["html", t("Web page (.html)"), function () { save(fileName("html"), webPage(), "text/html"); }]
      ];
      ENGINE_EXPORTS.forEach(function (pair) {
        if (formats.indexOf(pair[0]) >= 0) items.push([pair[0], t(pair[1]), function () { engineExport(pair[0]); }]);
      });
      items.push(["print", t("Print or save as PDF"), function () { root.print(); }]);
      openMenu(anchor, items);
    });
  }

  E.act("table-menu", function (b) { return tableMenu(b); });
  E.act("insert", function (b) {
    openMenu(b, [
      ["hr", t("Horizontal line"), function () { block("<hr>"); }],
      ["pagebreak", t("Page break"), function () { block('<div class="page-break" data-pagebreak contenteditable="false"></div>'); }],
      ["toc", t("Table of contents"), function () { block('<nav class="toc" data-toc contenteditable="false"><ol></ol></nav>'); contents(); E.changed(); }],
      ["footnote", t("Footnote"), function () { newNote(b); }]
    ]);
  });
  E.act("highlight", highlight);
  E.act("download", downloadMenu);
  E.on("changed", function () { contents(); if (doc.querySelector("sup[data-fn], section[data-footnotes]")) renumber(); });
  E.on("editing", function (on) {
    if (on) { readNotes(); contents(); doc.querySelectorAll("nav[data-toc], div[data-pagebreak], section[data-footnotes], sup[data-fn]").forEach(function (n) { n.contentEditable = "false"; }); }
    else { closeMenu(); doc.querySelectorAll("[contenteditable=false]").forEach(function (n) { n.removeAttribute("contenteditable"); }); }
    placeTableButton();
  });
  root.CarlEgidDocInsert = { tableMenu: tableMenu, contents: contents, renumber: renumber };
})(window);
