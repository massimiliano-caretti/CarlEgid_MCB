// The document kind, the editor: "Edit" turns the page into a rich-text editor over contenteditable (paragraph and
// heading styles, bold, italic, underline, strike, inline code, lists, checklist, quote, code block, link, table,
// image from the artifact's own files, undo / redo, word count); Save (Ctrl+S) writes it back as Markdown
// (md_convert.js) and publishes index.md as a new version. Selecting text in
// view or edit mode offers "Ask CarlEgid". Typing "# ", "## ", "- ", "* ", "1. ", "> " or "```" at the start of a
// paragraph turns it into that block, as the Markdown it stands for; Tab / Shift+Tab move between table cells (Tab in
// the last cell adds a row); Enter on the empty last line of a code block, or on an empty quote line, leaves it.
// Needs office.js first. md_convert.js and the sanitizer it uses (doc_markup.js) come with the colour and alignment
// tools in the on-demand file the toolbar names (data-format, _build/document-format.<sha>.js): loaded at the first
// Edit, and Save and the .md download wait for it (E.tools(): a promise; never a Markdown written without it).
// The rest of the editor builds on CarlEgidDocEditor (the API at the end):
// doc_find.js (find and replace), doc_insert.js (table menu, contents, footnotes, rules, highlight, download menu),
// doc_paste.js (rich paste, image upload, paste and drop, the description of an image).
(function (root) {
  "use strict";
  var Office = root.CarlEgidOffice, t = Office.t, $ = function (q) { return document.querySelector(q); };
  var doc = $("main.document"), bar = $(".doc-bar"), tools = $(".doc-tools"), asker = Office.asker();
  var info = JSON.parse(($("#carlegid-source") || {}).textContent || "{}");
  var editing = false, savedRange = null, pop = null, acts = {}, hooks = { changed: [], editing: [] }, groups = [], redos = [];
  var control = Office.editor({
    files: function () { return { "index.md": root.CarlEgidMarkdown.fromNode(doc) }; }, label: t("Edited in the document"),
    status: $(".office-status"), dot: $(".office-dot"), ready: formatTools
  });

  // the caret where it is when it is in the page (the remembered one lags: selectionchange is async), else where it was
  function caretBack() {
    var s = root.getSelection(), live = s.rangeCount && doc.contains(s.anchorNode);
    doc.focus();
    if (!live) restoreRange();
  }
  // a block's command (a list, a heading, an indent) keeps the caret where it was in the text: Chrome puts it at the
  // start of the line, and the next Enter then made an empty item above the text
  var BLOCK_COMMANDS = /^(insertOrderedList|insertUnorderedList|formatBlock|indent|outdent)$/;
  function textOffset(block, node, offset) {           // the caret as a count of the block's characters before it
    var r = document.createRange();
    r.setStart(block, 0);
    r.setEnd(node, offset);
    return r.toString().length;
  }
  function caretAt(block, count) {                     // and back: the caret after that many characters
    var walk = document.createTreeWalker(block, NodeFilter.SHOW_TEXT), node;
    while ((node = walk.nextNode())) {
      if (count <= node.length) { caret(node, count); return; }
      count -= node.length;
    }
  }
  function command(name, value) {
    caretBack();
    var s = root.getSelection(), block = s.rangeCount && s.isCollapsed && BLOCK_COMMANDS.test(name) && blockOf(s.anchorNode);
    var at = block ? textOffset(block, s.anchorNode, s.anchorOffset) : -1;
    document.execCommand(name, false, value === undefined ? null : value);
    changed();
    var now = at >= 0 && s.rangeCount && blockOf(s.anchorNode);
    if (now && textOffset(now, s.anchorNode, s.anchorOffset) !== at) caretAt(now, at);
  }
  function insert(html) { command("insertHTML", html); }
  // the Checklist button (and Ctrl+Shift+9): the paragraph the caret is in becomes a checklist item, its text and the
  // caret kept (as a list button does); a selection, an item of its own; an empty line, an empty item with the caret
  // after its box, as in Google Docs (no placeholder text to select and delete first)
  function checklist() {
    caretBack();
    var s = root.getSelection(), block = s.rangeCount && s.isCollapsed && blockOf(s.anchorNode);
    if (!block || block.nodeName !== "P" || block.closest("li, td, th") || !block.textContent.trim()) {
      var picked = savedRange && !savedRange.collapsed ? savedRange.toString() : "";
      insert('<ul class="checklist"><li><input type="checkbox">' + (picked ? " " + escapeHtml(picked) : "&nbsp;") + "</li></ul>");
      return;
    }
    var at = textOffset(block, s.anchorNode, s.anchorOffset), whole = document.createRange();
    whole.selectNodeContents(block);
    s.removeAllRanges();
    s.addRange(whole);
    document.execCommand("insertHTML", false, '<ul class="checklist"><li><input type="checkbox"> ' + block.innerHTML + "</li></ul>");
    changed();
    var item = blockOf(s.anchorNode);
    if (item && item.nodeName === "LI") caretAt(item, at + 1);
  }
  function changed() { unnest(); hooks.changed.forEach(function (fn) { fn(); }); control.changed(); count(); state(); }
  // one action made of several native edits (replace all): undone and redone as one, while the page is as it left it
  function group(n) { if (n > 1) groups.push({ n: n, html: doc.innerHTML }); redos = []; }
  function history(name) {
    caretBack();
    var stack = name === "undo" ? groups : redos, top = stack[stack.length - 1], times = 1;
    if (top && top.html === doc.innerHTML) { times = top.n; stack.pop(); }
    for (var i = 0; i < times; i++) document.execCommand(name);
    if (times > 1) (name === "undo" ? redos : groups).push({ n: times, html: doc.innerHTML });
    changed();
  }
  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]; });
  }
  function count() {
    var words = (doc.innerText || doc.textContent || "").trim().split(/\s+/).filter(Boolean).length;
    $(".word-count").textContent = t("{count} words", { count: words });
  }
  function rememberRange() {
    var s = root.getSelection();
    if (s.rangeCount && doc.contains(s.anchorNode)) savedRange = s.getRangeAt(0).cloneRange();
  }
  function restoreRange() {
    if (!savedRange) return;
    var s = root.getSelection();
    s.removeAllRanges();
    s.addRange(savedRange);
  }
  function blockOf(node) {
    while (node && node !== doc) {
      if (node.nodeType === 1 && /^(P|H[1-6]|PRE|BLOCKQUOTE|LI)$/.test(node.nodeName)) return node;
      node = node.parentNode;
    }
    return null;
  }
  // Chrome nests a list (or another block) in the paragraph it was made from (<p><ul>…</ul></p>): not valid HTML,
  // and read back as one paragraph. Every such block is lifted out, the caret kept where it was.
  var NESTED = ["ul", "ol", "table", "pre", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "div", "p", "hr"]
    .map(function (tag) { return "p > " + tag; }).join(", ");
  function blank(el) { return !(el.textContent || "").replace(/[\s\u200b]/g, "") && !el.querySelector("img,input,math"); }
  function unnest() {
    var found = doc.querySelectorAll(NESTED);
    if (!found.length) return;
    var s = root.getSelection(), at = s.rangeCount ? [s.anchorNode, s.anchorOffset, s.focusNode, s.focusOffset] : null;
    found.forEach(function (inner) {
      var p = inner.parentNode;
      if (!p || p.nodeName !== "P" || !p.parentNode) return;
      var rest = document.createElement("p");
      while (inner.nextSibling) rest.appendChild(inner.nextSibling);
      p.parentNode.insertBefore(inner, p.nextSibling);
      if (!blank(rest)) inner.parentNode.insertBefore(rest, inner.nextSibling);
      if (blank(p)) p.remove();
    });
    if (at && doc.contains(at[0]) && doc.contains(at[2])) s.setBaseAndExtent(at[0], at[1], at[2], at[3]);
  }
  function caret(node, offset) {
    var r = document.createRange(), s = root.getSelection();
    r.setStart(node, offset);
    r.collapse(true);
    s.removeAllRanges();
    s.addRange(r);
  }
  // Markdown typed at the start of a paragraph becomes the block it stands for (as Google Docs and Notion do)
  var SHORTCUTS = [
    [/^(#{1,6}) $/, function (m) { document.execCommand("formatBlock", false, "h" + m[1].length); }],
    [/^[-*+] $/, function () { document.execCommand("insertUnorderedList"); }],
    [/^(\d{1,9})[.)] $/, function (m) {
      document.execCommand("insertOrderedList");
      var list = blockOf(root.getSelection().anchorNode);
      list = list && list.parentNode;
      if (list && list.nodeName === "OL" && +m[1] !== 1) list.setAttribute("start", String(+m[1]));
    }],
    [/^\[([ xX]?)\] $/, function (m) {
      document.execCommand("insertHTML", false, '<ul class="checklist"><li><input type="checkbox"' + (m[1].trim() ? " checked" : "")
                                                 + '>&nbsp;</li></ul>');
    }],
    [/^> $/, function () { document.execCommand("formatBlock", false, "blockquote"); }],
    [/^```$/, function () { document.execCommand("formatBlock", false, "pre"); }]
  ];
  function autoformat(event) {
    if (event.inputType !== "insertText" || (event.data !== " " && event.data !== "`")) return false;
    var s = root.getSelection();
    if (!s.isCollapsed || !s.rangeCount) return false;
    var block = blockOf(s.anchorNode);
    if (!block || block.nodeName !== "P" || block.closest("li, td, th")) return false;
    var head = document.createRange();
    head.setStart(block, 0);
    head.setEnd(s.anchorNode, s.anchorOffset);
    var typed = head.toString().replace(/\u00a0/g, " ");
    return SHORTCUTS.some(function (rule) {
      var m = rule[0].exec(typed);
      if (!m) return false;
      s.removeAllRanges();
      s.addRange(head);
      document.execCommand("delete");
      rule[1](m);
      return true;
    });
  }
  // ----- tables: Tab / Shift+Tab go to the next / previous cell, Tab in the last cell adds a row ---------------
  function cellOf(node) {
    while (node && node !== doc) {
      if (node.nodeName === "TD" || node.nodeName === "TH") return node;
      node = node.parentNode;
    }
    return null;
  }
  function moveCell(cell, back) {
    var table = cell.closest("table"), cells = Array.prototype.filter.call(table.querySelectorAll("th, td"),
      function (c) { return c.closest("table") === table; });
    var next = cells[cells.indexOf(cell) + (back ? -1 : 1)];
    if (!next && back) return;
    if (!next) {
      var row = document.createElement("tr"), body = table.tBodies[table.tBodies.length - 1] || table;
      for (var i = 0; i < cell.parentNode.cells.length; i++) row.appendChild(document.createElement("td")).appendChild(document.createElement("br"));
      body.appendChild(row);
      next = row.cells[0];
      changed();
    }
    var r = document.createRange(), s = root.getSelection();
    r.selectNodeContents(next);
    if (blank(next)) r.collapse(true);
    s.removeAllRanges();
    s.addRange(r);
  }
  // ----- code blocks: Enter on the empty last line leaves the block for a new paragraph ------------------------
  function leaveCode(pre) {
    var nodes = Array.prototype.filter.call(pre.childNodes, function (n) { return !(n.nodeType === 3 && !n.nodeValue); });
    var n = nodes.length, s = root.getSelection();
    if (n < 2 || nodes[n - 1].nodeName !== "BR" || nodes[n - 2].nodeName !== "BR" || !s.rangeCount) return false;
    var tail = document.createRange();
    tail.setStart(s.anchorNode, s.anchorOffset);
    tail.setEnd(pre, pre.childNodes.length);
    if (tail.toString() || tail.cloneContents().querySelectorAll("br").length > 1) return false;
    nodes[n - 1].remove();
    nodes[n - 2].remove();
    if (!pre.firstChild) pre.appendChild(document.createElement("br"));
    var p = document.createElement("p");
    p.appendChild(document.createElement("br"));
    pre.parentNode.insertBefore(p, pre.nextSibling);
    caret(p, 0);
    changed();
    return true;
  }

  // the toolbar's pressed states follow the caret
  function state() {
    if (!editing) return;
    ["bold", "italic", "underline", "strikeThrough", "insertUnorderedList", "insertOrderedList"].forEach(function (name) {
      var b = bar.querySelector('[data-cmd="' + name + '"]');
      if (b) b.setAttribute("aria-pressed", document.queryCommandState(name) ? "true" : "false");
    });
    var block = blockOf(root.getSelection().anchorNode), tag = block ? block.nodeName.toLowerCase() : "p";
    $('[data-act="block"]').value = /^h[1-6]$/.test(tag) ? tag : "p";
  }

  // the on-demand file (the sanitizer, md_convert.js, the colour and alignment tools): loaded once, at the first Edit
  // or before the first Save / .md download; a promise, refused (and asked again next time) when it does not load
  var formatLoad = null;
  function formatTools() {
    if (root.CarlEgidMarkdown && root.CarlEgidDocMarkup) return Promise.resolve();
    if (formatLoad) return formatLoad;
    var src = bar.getAttribute("data-format");
    formatLoad = new Promise(function (done, fail) {
      var script = document.createElement("script");
      function failed() { formatLoad = null; script.remove(); fail(new Error(t("The editing tools did not load: try again"))); }
      script.onload = function () { if (root.CarlEgidMarkdown && root.CarlEgidDocMarkup) done(); else failed(); };
      script.onerror = failed;
      script.src = src || "";
      if (src) document.head.appendChild(script); else failed();
    });
    return formatLoad;
  }

  // ----- edit mode ---------------------------------------------------------------------------------------------
  function setEditing(on) {
    editing = on;
    document.body.classList.toggle("editing", on);
    doc.contentEditable = on ? "true" : "false";
    tools.hidden = !on;
    $('[data-act="edit"]').hidden = on;
    $('[data-act="done"]').hidden = !on;
    doc.querySelectorAll('input[type="checkbox"]').forEach(function (box) { box.disabled = !on; });
    if (on) {
      formatTools().catch(function () { /* Save says it */ });
      try { document.execCommand("defaultParagraphSeparator", false, "p"); document.execCommand("styleWithCSS", false, false); } catch (e) { /* older browsers */ }
      doc.focus();
      count();
    }
    closePop();
    hooks.editing.forEach(function (fn) { fn(on); });
  }
  doc.addEventListener("input", function (event) { if (editing) { autoformat(event); changed(); } });
  doc.addEventListener("change", function (event) {
    if (event.target.type === "checkbox") {
      if (event.target.checked) event.target.setAttribute("checked", ""); else event.target.removeAttribute("checked");
      changed();
    }
  });
  doc.addEventListener("keydown", function (event) {
    if (!editing) return;
    var ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && !event.shiftKey && (event.key === "k" || event.key === "K")) { event.preventDefault(); rememberRange(); linkPop(); }
    if (ctrl && (event.key === "u" || event.key === "U")) { event.preventDefault(); command("underline"); }
    var key = event.key.toLowerCase();
    if (ctrl && !event.altKey && (key === "z" || key === "y")) { event.preventDefault(); history(key === "y" || event.shiftKey ? "redo" : "undo"); return; }
    // Google Docs' keys: Ctrl+Alt+0..6 normal text / headings, Ctrl+Shift+7 / 8 / 9 numbered, bulleted, checklist,
    // Alt+Shift+5 strikethrough (by the key's place: a layout's shifted digit is not a digit)
    var digit = /^Digit(\d)$/.exec(event.code || "");
    if (digit && ctrl && event.altKey && !event.shiftKey && +digit[1] <= 6) {
      event.preventDefault();
      command("formatBlock", +digit[1] ? "h" + digit[1] : "p");
      return;
    }
    if (digit && ctrl && event.shiftKey && !event.altKey && "789".indexOf(digit[1]) >= 0) {
      event.preventDefault();
      if (digit[1] === "9") bar.querySelector('[data-act="checklist"]').click();
      else command(digit[1] === "7" ? "insertOrderedList" : "insertUnorderedList");
      return;
    }
    if (digit && digit[1] === "5" && event.altKey && event.shiftKey && !ctrl) { event.preventDefault(); command("strikeThrough"); return; }
    var block = blockOf(root.getSelection().anchorNode);
    if (event.key === "Tab" && !ctrl && !event.altKey) {
      var cell = cellOf(root.getSelection().anchorNode);
      if (block && block.nodeName === "LI" && !(cell && !cell.contains(block))) { event.preventDefault(); command(event.shiftKey ? "outdent" : "indent"); }
      else if (cell) { event.preventDefault(); moveCell(cell, event.shiftKey); }
    }
    if (event.key === "Enter" && !event.shiftKey && !ctrl && block && block.nodeName === "PRE" && leaveCode(block)) event.preventDefault();
    var quote = block && block.closest("blockquote");
    if (event.key === "Enter" && !event.shiftKey && !ctrl && quote && blank(block)) {
      event.preventDefault();
      document.execCommand("formatBlock", false, "p");
      changed();
    }
  });
  document.addEventListener("selectionchange", function () { if (editing && doc.contains(root.getSelection().anchorNode)) { rememberRange(); state(); } });

  // ----- popovers (link, table, image) -------------------------------------------------------------------------
  function closePop() { if (pop) { pop.remove(); pop = null; } }
  function popover(anchor, build) {
    closePop();
    pop = document.createElement("div");
    pop.className = "doc-pop";
    build(pop);
    document.body.appendChild(pop);
    var r = anchor.getBoundingClientRect();
    pop.style.top = (r.bottom + root.scrollY + 6) + "px";
    pop.style.left = Math.max(8, Math.min(r.left + root.scrollX, root.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 8)) + "px";
    var first = pop.querySelector("input,button");
    if (first) first.focus();
  }
  function field(holder, label, value) {
    var wrap = document.createElement("label"), input = document.createElement("input");
    wrap.textContent = label;
    input.value = value || "";
    wrap.appendChild(input);
    holder.appendChild(wrap);
    return input;
  }
  function action(holder, label, primary, run) {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    if (primary) b.className = "primary";
    b.addEventListener("click", run);
    holder.appendChild(b);
    return b;
  }
  function linkPop() {
    var text = savedRange ? savedRange.toString() : "";
    popover(bar.querySelector('[data-act="link"]'), function (p) {
      var url = field(p, t("Address"), "https://"), label = text ? null : field(p, t("Text"), "");
      var row = document.createElement("div");
      row.className = "row";
      p.appendChild(row);
      action(row, t("Insert link"), true, function () {
        var href = url.value.trim();
        if (!/^(https?:|mailto:|#|\.{0,2}\/|[\w-]+\.\w)/i.test(href)) { url.focus(); return; }
        closePop();
        if (text) command("createLink", href);
        else insert('<a href="' + escapeHtml(href) + '">' + escapeHtml(label.value || href) + "</a>");
      });
      action(row, t("Cancel"), false, closePop);
      url.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); row.firstChild.click(); } if (e.key === "Escape") closePop(); });
    });
  }
  function tablePop() {
    popover(bar.querySelector('[data-act="table"]'), function (p) {
      var grid = document.createElement("div"), note = document.createElement("div");
      grid.className = "table-grid";
      note.className = "muted";
      note.textContent = "3 × 3";
      for (var r = 1; r <= 6; r++) for (var c = 1; c <= 6; c++) {
        (function (rows, cols) {
          var cellBtn = document.createElement("button");
          cellBtn.type = "button";
          cellBtn.setAttribute("aria-label", rows + " × " + cols);
          cellBtn.addEventListener("mouseenter", function () {
            note.textContent = rows + " × " + cols;
            grid.querySelectorAll("button").forEach(function (b, i) { b.classList.toggle("on", Math.floor(i / 6) < rows && i % 6 < cols); });
          });
          cellBtn.addEventListener("click", function () { closePop(); insertTable(rows, cols); });
          grid.appendChild(cellBtn);
        })(r, c);
      }
      p.append(grid, note);
    });
  }
  function insertTable(rows, cols) {
    var head = "", body = "";
    for (var c = 0; c < cols; c++) head += "<th>" + escapeHtml(t("Column {number}", { number: c + 1 })) + "</th>";
    for (var r = 1; r < rows; r++) { body += "<tr>"; for (c = 0; c < cols; c++) body += "<td><br></td>"; body += "</tr>"; }
    insert("<table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table><p><br></p>");
  }
  function imagePop() {
    popover(bar.querySelector('[data-act="image"]'), function (p) {
      p.classList.add("image-pop");
      var images = Array.isArray(info.images) ? info.images : [];
      if (images.length) {
        var list = document.createElement("div");
        list.className = "image-list";
        images.forEach(function (path) {
          var b = document.createElement("button"), img = document.createElement("img");
          b.type = "button";
          b.title = path;
          img.src = path;
          img.alt = "";
          b.appendChild(img);
          b.addEventListener("click", function () { closePop(); insert('<img src="' + escapeHtml(path) + '" alt="' + escapeHtml(path.split("/").pop().replace(/\.\w+$/, "")) + '">'); });
          list.appendChild(b);
        });
        p.appendChild(list);
      } else {
        var none = document.createElement("p");
        none.className = "muted";
        none.textContent = t("This document has no images yet: give the path of one of its files.");
        p.appendChild(none);
      }
      var path = field(p, t("Image file"), ""), alt = field(p, t("Description"), "");
      var row = document.createElement("div");
      row.className = "row";
      p.appendChild(row);
      action(row, t("Insert image"), true, function () {
        var src = path.value.trim();
        if (!src || /^(javascript|vbscript|data:(?!image\/))/i.test(src)) { path.focus(); return; }
        closePop();
        insert('<img src="' + escapeHtml(src) + '" alt="' + escapeHtml(alt.value) + '">');
      });
      action(row, t("Cancel"), false, closePop);
    });
  }
  document.addEventListener("pointerdown", function (event) {
    if (pop && !pop.contains(event.target) && !event.target.closest(".doc-bar")) closePop();
  });

  // ----- toolbar -----------------------------------------------------------------------------------------------
  bar.addEventListener("mousedown", function (event) {
    if (event.target.closest("button") && !event.target.closest(".doc-pop")) { rememberRange(); event.preventDefault(); }
  });
  bar.addEventListener("click", function (event) {
    var b = event.target.closest("button");
    if (!b) return;
    var cmd = b.getAttribute("data-cmd"), act = b.getAttribute("data-act");
    if (cmd) { command(cmd); return; }
    if (act === "edit") setEditing(true);
    else if (act === "done") {
      if (control.isDirty()) control.save().then(function (answer) { if (answer || !root.carlegid) setEditing(false); });
      else setEditing(false);
    }
    else if (act === "save") control.save();
    else if (act === "undo" || act === "redo") history(act);
    else if (act === "quote") command("formatBlock", "blockquote");
    else if (act === "codeblock") command("formatBlock", "pre");
    else if (act === "code") {
      var text = savedRange ? savedRange.toString() : "";
      insert("<code>" + escapeHtml(text || "code") + "</code>​");
    } else if (act === "checklist") checklist();
    else if (act === "link") linkPop();
    else if (act === "table") { if (!(acts["table-menu"] && acts["table-menu"](b))) tablePop(); }
    else if (act === "image") imagePop();
    else if (acts[act]) acts[act](b);
  });
  $('[data-act="block"]').addEventListener("change", function (event) { command("formatBlock", event.target.value); });

  // ----- "Ask CarlEgid" over selected text ---------------------------------------------------------------------
  function heading(node) {
    var found = null, walker = document.createTreeWalker(doc, NodeFilter.SHOW_ELEMENT);
    while (walker.nextNode()) {
      var el = walker.currentNode;
      if (/^H[1-6]$/.test(el.nodeName) && el.id) found = el;
      if (el === node || el.contains(node)) break;
    }
    return found;
  }
  function offerSelection() {
    var s = root.getSelection();
    if (!s.rangeCount || s.isCollapsed || !doc.contains(s.anchorNode)) { asker.hide(); return; }
    var range = s.getRangeAt(0), text = s.toString().trim();
    if (!text) { asker.hide(); return; }
    var before = document.createRange();
    before.selectNodeContents(doc);
    before.setEnd(range.startContainer, range.startOffset);
    var h = heading(range.startContainer), anchor = { offset: before.toString().length };
    if (h) anchor.selector = "#" + h.id;
    asker.show(text, range.getBoundingClientRect(), anchor);
  }
  document.addEventListener("mouseup", function () { setTimeout(offerSelection, 0); });
  document.addEventListener("keyup", function (event) { if (event.shiftKey) offerSelection(); });

  root.CarlEgidAssets.watch(doc);
  setEditing(false);
  count();
  root.CarlEgidDocEditor = {
    doc: doc, bar: bar, info: info, t: t, command: command, insert: insert, changed: changed, escapeHtml: escapeHtml,
    blank: blank, caret: caret, cellOf: cellOf, blockOf: blockOf, popover: popover, field: field, action: action,
    closePop: closePop, rememberRange: rememberRange, restoreRange: restoreRange, group: group, control: control,
    range: function () { return savedRange; }, editing: function () { return editing; }, setEditing: setEditing,
    tools: formatTools,
    act: function (name, fn) { acts[name] = fn; }, on: function (name, fn) { hooks[name].push(fn); },
    // a node replaced by new markup as one native edit (undone with Ctrl+Z like typing)
    replace: function (node, html) {
      doc.focus();
      var r = document.createRange(), s = root.getSelection();
      r.selectNode(node);
      s.removeAllRanges();
      s.addRange(r);
      document.execCommand("insertHTML", false, html);
      changed();
    }
  };
})(window);
