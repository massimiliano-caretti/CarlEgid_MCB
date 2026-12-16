// The board kind, a card's details and the board's filter (kinds/kanban.py inlines it after kanban.js; it works on
// window.CarlEgidBoardPage). Never builds markup from text.
//   details   a click on a card (or O on it) opens a dialog: the card's text, labels (#tags), due date, description
//             (Markdown: paragraphs, lists, **bold**, *italic*, `code`, links, shown rendered, edited as text),
//             checklist (items ticked, added, removed; "2 of 5" on the card), comments (newest first, with their
//             time), Archive (the card leaves the board; Undo in the note) and Delete. Every change is written to the
//             board's db state at once, as the board's own edits are; the poll waits while the dialog is open.
//   badges    on the card: the description, the checklist's progress and the number of comments
//   filter    a bar over the board: text (card, description, labels), a label, the due date (late, due in 3 days,
//             none); the cards that do not match are hidden, not moved. "Archived (n)" lists the archived cards to
//             restore or delete.
(function () {
  "use strict";
  var Kit = window.CarlEgidKit, B = window.CarlEgidBoard, P = window.CarlEgidBoardPage;
  if (!Kit || !B || !P) return;
  var t = Kit.t, dialog = null, filters = { text: "", tag: "", due: "" };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(cls, text, label, run) {
    var b = el("button", cls, text);
    b.type = "button";
    if (label) { b.setAttribute("aria-label", label); b.title = label; }
    b.addEventListener("click", run);
    return b;
  }

  // ----- a small, safe Markdown view (text nodes only) --------------------------------------------------------------
  function inline(text, into) {
    var re = /\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+|mailto:[^\s)]+)\)/g, at = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > at) into.appendChild(document.createTextNode(text.slice(at, m.index)));
      if (m[1]) into.appendChild(el("strong", "", m[1]));
      else if (m[2]) into.appendChild(el("em", "", m[2]));
      else if (m[3]) into.appendChild(el("code", "", m[3]));
      else { var a = el("a", "", m[4]); a.href = m[5]; a.target = "_blank"; a.rel = "noopener noreferrer"; into.appendChild(a); }
      at = re.lastIndex;
    }
    if (at < text.length) into.appendChild(document.createTextNode(text.slice(at)));
    return into;
  }
  function markdown(text) {
    var out = el("div", "kb-md"), list = null;
    text.split(/\n/).forEach(function (line) {
      var item = /^\s*(?:[-*+]|(\d+)[.)])\s+(.*)$/.exec(line);
      if (item) {
        var tag = item[1] ? "ol" : "ul";
        if (!list || list.tagName.toLowerCase() !== tag) { list = el(tag); out.appendChild(list); }
        list.appendChild(inline(item[2], el("li")));
        return;
      }
      list = null;
      if (!line.trim()) return;
      var head = /^#{1,6}\s+(.*)$/.exec(line);
      out.appendChild(inline(head ? head[1] : line, el(head ? "h4" : "p")));
    });
    return out;
  }

  // ----- badges on the card -----------------------------------------------------------------------------------------
  function badges(card) {
    var items = card.checklist || [], done = items.filter(function (i) { return i.done; }).length, n = (card.comments || []).length;
    if (!card.desc && !items.length && !n) return null;
    var row = el("p", "kb-badges");
    if (card.desc) { var d = el("span", "kb-badge kb-has-desc", "≡"); d.title = t("Has a description"); d.setAttribute("aria-label", d.title); row.appendChild(d); }
    if (items.length) {
      var c = el("span", "kb-badge kb-check" + (done === items.length ? " kb-all" : ""), "✓ " + done + "/" + items.length);
      c.title = t("{done} of {total} items done", { done: done, total: items.length });
      c.setAttribute("aria-label", c.title);
      row.appendChild(c);
    }
    if (n) { var m = el("span", "kb-badge kb-comments", "❝ " + n); m.title = t("{count} comments", { count: n }); m.setAttribute("aria-label", m.title); row.appendChild(m); }
    return row;
  }

  // ----- the dialog -------------------------------------------------------------------------------------------------
  function card(id) { var at = P.find(id); return at ? at.card : null; }
  function save(id, mutate) { var c = card(id); if (!c) return; mutate(c); P.changed(); fill(id); }
  function close() {
    if (!dialog) return;
    var id = dialog.id;
    dialog.node.remove();
    dialog.shade.remove();
    dialog = null;
    P.busy(false);
    var node = document.querySelector('.kb-card[data-id="' + CSS.escape(id) + '"]:not([hidden])');
    if (node) node.focus();
  }
  function section(title, body) {
    var box = el("section", "kb-d-sec");
    box.appendChild(el("h3", "", title));
    body.forEach(function (n) { if (n) box.appendChild(n); });
    return box;
  }
  function fill(id) {
    if (!dialog || dialog.id !== id) return;
    var c = card(id), body = dialog.body;
    if (!c) { close(); return; }
    var inside = document.activeElement && dialog.node.contains(document.activeElement);
    var focus = dialog.next || (inside ? document.activeElement.getAttribute("data-focus") || "close" : null);
    dialog.next = null;
    body.textContent = "";
    var at = P.find(id), column = P.state().columns[at.column];
    dialog.where.textContent = column.renamed ? column.title : t(column.title);
    // the card's text
    var text = el("textarea", "kb-d-title");
    text.value = c.text;
    text.rows = 2;
    text.setAttribute("aria-label", t("Card"));
    text.setAttribute("data-focus", "title");
    text.addEventListener("change", function () { var v = text.value.replace(/\s+/g, " ").trim(); if (v) save(id, function (x) { x.text = v.slice(0, 280); }); });
    text.addEventListener("keydown", function (event) { if (event.key === "Enter") { event.preventDefault(); text.blur(); } });
    body.appendChild(text);
    // labels and due date
    var tags = el("input", "kb-d-tags");
    tags.value = c.tags.map(function (tag) { return "#" + tag; }).join(" ");
    tags.placeholder = "#tag";
    tags.setAttribute("data-focus", "tags");
    tags.addEventListener("change", function () {
      var list = [];
      tags.value.split(/[\s,]+/).forEach(function (w) { w = w.replace(/^#/, "").toLowerCase().slice(0, 32); if (w && list.indexOf(w) < 0) list.push(w); });
      save(id, function (x) { x.tags = list.slice(0, 8); });
    });
    var due = el("input", "kb-d-due");
    due.type = "date";
    due.value = /^\d{4}-\d{2}-\d{2}$/.test(c.due) ? c.due : "";
    due.setAttribute("data-focus", "due");
    due.addEventListener("change", function () { save(id, function (x) { x.due = due.value; }); });
    var labelBox = el("label", "kb-d-field"), dueBox = el("label", "kb-d-field");
    labelBox.append(el("span", "", t("Labels")), tags);
    dueBox.append(el("span", "", t("Due date")), due);
    var meta = el("div", "kb-d-meta");
    meta.append(labelBox, dueBox);
    body.appendChild(meta);
    // description
    var view = c.desc ? markdown(c.desc) : el("p", "kb-d-empty", t("Add a description…"));
    view.tabIndex = 0;
    view.setAttribute("role", "button");
    view.setAttribute("data-focus", "desc");
    view.title = t("Edit the description");
    function editDesc() {
      var area = el("textarea", "kb-d-desc");
      area.value = c.desc || "";
      area.rows = 6;
      area.setAttribute("aria-label", t("Description"));
      area.placeholder = t("Markdown: **bold**, *italic*, - lists, [links](https://…)");
      var done = false;
      function finish(keep) {
        if (done) return;
        done = true;
        if (keep && area.value.trim() !== (c.desc || "")) save(id, function (x) { if (area.value.trim()) x.desc = area.value.trim().slice(0, 5000); else delete x.desc; });
        else fill(id);
      }
      area.addEventListener("keydown", function (event) {
        event.stopPropagation();
        if (event.key === "Escape") { event.preventDefault(); finish(false); }
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); finish(true); }
      });
      area.addEventListener("blur", function () { finish(true); });
      view.replaceWith(area);
      area.focus();
    }
    view.addEventListener("click", function (event) { if (!event.target.closest("a")) editDesc(); });
    view.addEventListener("keydown", function (event) { if (event.key === "Enter") { event.preventDefault(); editDesc(); } });
    body.appendChild(section(t("Description"), [view]));
    // checklist
    var items = c.checklist || [], done = items.filter(function (i) { return i.done; }).length;
    var progress = el("div", "kb-d-progress"), bar = el("span", "kb-bar"), fillBar = el("span");
    fillBar.style.width = (items.length ? done / items.length * 100 : 0) + "%";
    bar.appendChild(fillBar);
    progress.append(el("span", "", items.length ? t("{done} of {total} items done", { done: done, total: items.length }) : ""), bar);
    var list = el("ul", "kb-d-list");
    items.forEach(function (item, i) {
      var li = el("li"), box = el("input"), label = el("label");
      box.type = "checkbox";
      box.checked = item.done;
      box.setAttribute("data-focus", "item-" + i);
      box.addEventListener("change", function () { save(id, function (x) { x.checklist[i].done = box.checked; }); });
      label.append(box, el("span", item.done ? "kb-d-done" : "", item.text));
      li.append(label, button("kb-d-x", "×", t("Remove {item}", { item: item.text }), function () {
        save(id, function (x) { x.checklist.splice(i, 1); if (!x.checklist.length) delete x.checklist; });
      }));
      list.appendChild(li);
    });
    var adder = el("input", "kb-d-add");
    adder.placeholder = t("Add an item");
    adder.setAttribute("aria-label", t("Add an item"));
    adder.setAttribute("data-focus", "add-item");
    adder.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || !adder.value.trim()) return;
      event.preventDefault();
      var v = adder.value.trim().slice(0, 200);
      save(id, function (x) { (x.checklist = x.checklist || []).push({ text: v, done: false }); });
    });
    body.appendChild(section(t("Checklist"), [items.length ? progress : null, list, adder]));
    // comments
    var notes = el("ol", "kb-d-comments"), say = el("textarea", "kb-d-say");
    say.rows = 2;
    say.placeholder = t("Write a comment");
    say.setAttribute("aria-label", t("Write a comment"));
    say.setAttribute("data-focus", "comment");
    (c.comments || []).slice().reverse().forEach(function (note) {
      var li = el("li"), when = el("time", "", note.at ? new Date(note.at).toLocaleString(Kit.lang(), { dateStyle: "medium", timeStyle: "short" }) : "");
      if (note.at) when.setAttribute("datetime", note.at);
      li.append(when, el("p", "", note.text));
      notes.appendChild(li);
    });
    function comment() {
      var v = say.value.trim();
      if (!v) return;
      dialog.next = "comment";
      save(id, function (x) { (x.comments = x.comments || []).push({ text: v.slice(0, 2000), at: new Date().toISOString() }); });
    }
    say.addEventListener("keydown", function (event) { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); comment(); } });
    body.appendChild(section(t("Comments"), [say, button("kb-d-post", t("Comment"), "", comment), notes]));
    // archive / delete
    var actions = el("div", "kb-d-actions");
    actions.append(
      button("kb-d-archive", c.archived ? t("Restore") : t("Archive"), "", function () { archive(id, !c.archived); }),
      button("kb-d-delete", t("Delete the card"), "", function () { removeCard(id); }));
    body.appendChild(actions);
    var back = focus && dialog.node.querySelector('[data-focus="' + focus + '"]');
    if (back) back.focus();
  }
  function open(id) {
    if (!card(id)) return;
    if (dialog) close();
    var shade = el("div", "kb-shade"), node = el("div", "kb-dialog"), head = el("header", "kb-d-head"), where = el("span", "kb-d-where");
    node.setAttribute("role", "dialog");
    node.setAttribute("aria-modal", "true");
    node.setAttribute("aria-label", t("Card details"));
    var closer = button("kb-d-close", "×", t("Close"), close);
    closer.setAttribute("data-focus", "close");
    head.append(where, closer);
    var body = el("div", "kb-d-body");
    node.append(head, body);
    shade.addEventListener("click", function (event) { if (event.detail < 2) close(); });   // not a double click's second half
    node.addEventListener("keydown", function (event) {
      event.stopPropagation();
      if (event.key === "Escape") { event.preventDefault(); close(); }
      if (event.key === "Tab") {                                       // the focus stays in the dialog
        var all = Array.prototype.filter.call(node.querySelectorAll("button, input, textarea, [tabindex='0']"), function (n) { return !n.disabled; });
        var first = all[0], last = all[all.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    document.body.append(shade, node);
    dialog = { id: id, node: node, shade: shade, body: body, where: where };
    P.busy(true);
    fill(id);
    node.querySelector(".kb-d-title").focus();
  }
  function archive(id, on) {
    var token = P.snapshot();
    var c = card(id);
    if (!c) return;
    if (on) c.archived = true; else delete c.archived;
    close();
    P.changed();
    drawFilter();
    P.note(t(on ? "Card archived" : "Card restored"), t("Undo"), function () { P.undo(token, id); drawFilter(); });
  }
  function removeCard(id) { close(); P.remove(id); drawFilter(); }

  // ----- the filter bar and the archive -----------------------------------------------------------------------------
  function makeBar() {
    var head = document.querySelector(".kb-head");
    if (!head) return null;
    var box = el("div", "kb-filter");
    box.setAttribute("role", "search");
    var text = el("input", "kb-f-text");
    text.type = "search";
    text.placeholder = t("Filter cards");
    text.setAttribute("aria-label", t("Filter cards"));
    text.title = t("Filter cards") + " (/)";
    var tag = el("select", "kb-f-tag");
    tag.setAttribute("aria-label", t("Labels"));
    tag.appendChild(el("option", "", t("All labels"))).value = "";
    var when = el("select", "kb-f-due");
    when.setAttribute("aria-label", t("Due date"));
    [["", "Any date"], ["late", "Late"], ["soon", "Due within 3 days"], ["none", "No date"]].forEach(function (pair) {
      when.appendChild(el("option", "", t(pair[1]))).value = pair[0];
    });
    var clear = el("button", "kb-f-clear", t("Clear the filter")), shelf = el("button", "kb-f-archived");
    clear.type = shelf.type = "button";
    clear.hidden = shelf.hidden = true;
    box.append(text, tag, when, clear, shelf);
    head.insertAdjacentElement("afterend", box);
    return box;
  }
  var bar = makeBar();
  function matches(c) {
    if (filters.text) {
      var hay = (c.text + " " + (c.desc || "") + " " + c.tags.join(" ")).toLowerCase();
      if (hay.indexOf(filters.text) < 0) return false;
    }
    if (filters.tag && c.tags.indexOf(filters.tag) < 0) return false;
    if (filters.due === "none") return !c.due;
    if (filters.due) { var mark = B.due(c.due, P.today); return filters.due === "late" ? mark === "late" : !!mark; }
    return true;
  }
  function drawFilter() {
    if (!bar) return;
    var tags = {}, archived = 0, select = bar.querySelector(".kb-f-tag");
    P.state().columns.forEach(function (col) { col.cards.forEach(function (c) { if (c.archived) archived++; c.tags.forEach(function (tag) { tags[tag] = 1; }); }); });
    var keep = select.value;
    while (select.options.length > 1) select.remove(1);
    Object.keys(tags).sort().forEach(function (tag) { var o = el("option", "", "#" + tag); o.value = tag; select.appendChild(o); });
    select.value = tags[keep] ? keep : "";
    var shelf = bar.querySelector(".kb-f-archived");
    shelf.textContent = t("Archived ({count})", { count: archived });
    shelf.hidden = !archived;
    bar.querySelector(".kb-f-clear").hidden = !(filters.text || filters.tag || filters.due);
  }
  function apply() {
    filters.text = bar.querySelector(".kb-f-text").value.trim().toLowerCase();
    filters.tag = bar.querySelector(".kb-f-tag").value;
    filters.due = bar.querySelector(".kb-f-due").value;
    P.filter(filters.text || filters.tag || filters.due ? matches : null);
    drawFilter();
  }
  function shelf() {
    if (dialog) close();
    var shade = el("div", "kb-shade"), node = el("div", "kb-dialog kb-shelf"), head = el("header", "kb-d-head"), list = el("ul", "kb-d-list");
    node.setAttribute("role", "dialog");
    node.setAttribute("aria-modal", "true");
    node.setAttribute("aria-label", t("Archived cards"));
    function done() { node.remove(); shade.remove(); P.busy(false); bar.querySelector(".kb-f-archived").focus(); }
    head.append(el("span", "kb-d-where", t("Archived cards")), button("kb-d-close", "×", t("Close"), done));
    function draw() {
      list.textContent = "";
      P.state().columns.forEach(function (col) {
        col.cards.forEach(function (c) {
          if (!c.archived) return;
          var li = el("li");
          li.append(el("span", "", c.text), el("small", "", col.renamed ? col.title : t(col.title)),
            button("kb-d-restore", t("Restore"), "", function () { delete c.archived; P.changed(); drawFilter(); draw(); }));
          list.appendChild(li);
        });
      });
      if (!list.children.length) done();
    }
    node.addEventListener("keydown", function (event) { event.stopPropagation(); if (event.key === "Escape") done(); });
    shade.addEventListener("click", done);
    node.append(head, list);
    document.body.append(shade, node);
    P.busy(true);
    draw();
    var first = node.querySelector(".kb-d-restore");
    if (first) first.focus();
  }
  if (bar) {
    bar.querySelector(".kb-f-text").addEventListener("input", apply);
    bar.querySelector(".kb-f-tag").addEventListener("change", apply);
    bar.querySelector(".kb-f-due").addEventListener("change", apply);
    bar.querySelector(".kb-f-clear").addEventListener("click", function () {
      bar.querySelector(".kb-f-text").value = "";
      bar.querySelector(".kb-f-tag").value = "";
      bar.querySelector(".kb-f-due").value = "";
      apply();
    });
    bar.querySelector(".kb-f-archived").addEventListener("click", shelf);
    document.addEventListener("keydown", function (event) {
      if (event.key === "/" && !dialog && !/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) { event.preventDefault(); bar.querySelector(".kb-f-text").focus(); }
    });
  }
  window.CarlEgidBoardCard = { open: open, close: close, badges: badges, markdown: markdown };
  P.draw();
  drawFilter();
  setInterval(function () { if (!dialog) drawFilter(); }, 5000);
})();
