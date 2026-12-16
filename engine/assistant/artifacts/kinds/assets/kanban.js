// The board kind's page (kinds/kanban.py draws the board once; this script redraws it from the state on every change).
// The state ({columns: [{id, title, cards: [{id, text, tags, due}]}], sig, gone}, see assets/kanban_state.js) lives
// in the artifact's db, collection "board", document "state": every viewer sees the same board, a change is written
// with the version it was made on (a refused write reads the board again), and the board is read again every 5 s while
// the page is in view. Without the db (a file opened on its own) it lives in memory.
// Keys on a card: arrows move between cards, Space picks it up (then arrows move it, Space drops it, Escape puts it
// back), Enter edits it, Delete removes it (Undo in the note that appears). Mouse and touch drag: kanban_drag.js.
// Columns: "+ Add a column" after the last one; each column's ⋯ menu renames it (or a double click on its title),
// moves it left / right, sets its limit of cards (WIP: over it the column is marked) and deletes it (at once when
// empty, after a confirmation when it holds cards; Undo either way). A click on a card (or O on it) opens its details
// (kanban_card.js: description, checklist, due date, labels, comments, archive); kanban_card.js also filters the board.
// window.CarlEgidBoardPage is what kanban_card.js uses: state(), changed(id), draw(id), note(...), find(id), ...
(function () {
  "use strict";
  var Kit = window.CarlEgidKit, B = window.CarlEgidBoard, Drag = window.CarlEgidBoardDrag;
  var island = document.getElementById("kb-data"), board = document.querySelector(".kb-board");
  if (!Kit || !B || !island || !board) return;
  var COLLECTION = "board", DOC = "state", POLL = 5000, TAGS = 8, MAX_COLUMNS = 12;
  var source = JSON.parse(island.textContent || "{}");
  var state = B.clean(source);
  var db = window.carlegid && window.carlegid.db && typeof window.carlegid.db.get === "function" ? window.carlegid.db : null;
  var version = null, picked = null, before = null, editing = false, drawing = false, undo = null, changes = 0;
  var shown = function () { return true; };             // the filter (kanban_card.js): false hides a card
  var live = document.querySelector(".kb-live"), toast = document.querySelector(".kb-toast");
  var count = document.querySelector(".kb-count"), lang = Kit.lang();
  var today = (function () { var d = new Date(); return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); })();

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function active(column) { return column.cards.filter(function (card) { return !card.archived; }).length; }

  function name(column) { return column.renamed ? column.title : Kit.t(column.title); }   // a renamed one as typed

  function tagClass(tag) { return "kb-tag kb-t" + (parseInt(Kit.hash(tag), 36) % TAGS + 1); }

  function dueText(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
    var date = new Date(Date.UTC(+value.slice(0, 4), +value.slice(5, 7) - 1, +value.slice(8, 10)));
    var options = { day: "numeric", month: "short", timeZone: "UTC" };
    if (value.slice(0, 4) !== today.slice(0, 4)) options.year = "numeric";
    try { return date.toLocaleDateString(lang, options); } catch (error) { return value; }
  }

  function line(card) {
    return [card.text].concat(card.tags.map(function (tag) { return "#" + tag; }), card.due ? ["@" + card.due] : []).join(" ");
  }

  // ----- drawing ------------------------------------------------------------------------------------------------------

  function cardNode(card) {
    var item = el("li", "kb-card");
    item.tabIndex = 0;
    item.setAttribute("data-id", card.id);
    if (card.archived) item.classList.add("kb-archived");
    if (card.archived || !shown(card)) item.hidden = true;
    item.setAttribute("aria-describedby", "kb-help");
    if (picked === card.id) item.classList.add("kb-picked");
    var grip = el("span", "kb-grip", "⠿");
    grip.setAttribute("aria-hidden", "true");
    item.appendChild(grip);
    item.appendChild(el("p", "kb-text", card.text));
    if (card.tags.length || card.due) {
      var meta = el("p", "kb-meta");
      card.tags.forEach(function (tag) { meta.appendChild(el("span", tagClass(tag), "#" + tag)); });
      if (card.due) {
        var due = el("time", "kb-due", dueText(card.due)), mark = B.due(card.due, today);
        if (/^\d{4}-\d{2}-\d{2}$/.test(card.due)) due.setAttribute("datetime", card.due);
        if (mark) due.classList.add("kb-" + mark);
        due.title = Kit.t("Due {date}", { date: dueText(card.due) });
        meta.appendChild(due);
      }
      item.appendChild(meta);
    }
    var badges = window.CarlEgidBoardCard ? window.CarlEgidBoardCard.badges(card) : null;
    if (badges) item.appendChild(badges);
    var remove = el("button", "kb-del", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", Kit.t("Delete the card"));
    remove.title = Kit.t("Delete the card");
    remove.tabIndex = -1;
    item.appendChild(remove);
    return item;
  }

  function draw(focusId) {
    var focused = document.activeElement;
    var keep = focusId || (focused && focused.classList && focused.classList.contains("kb-card") ? focused.getAttribute("data-id") : null);
    drawing = true;
    board.textContent = "";
    var total = 0;
    state.columns.forEach(function (column, c) {
      var open = active(column);
      total += open;
      var section = el("section", "kb-col kb-c" + (c % 8 + 1)), over = column.wip && open > column.wip;
      if (over) section.classList.add("kb-over");
      section.setAttribute("data-col", column.id);
      section.setAttribute("aria-labelledby", "kb-h-" + c);
      var head = el("header", "kb-col-head"), title = el("h2", "", name(column));
      title.id = "kb-h-" + c;
      head.appendChild(title);
      var n = el("span", "kb-n", column.wip ? open + "/" + column.wip : String(open));
      if (column.wip) n.title = Kit.t(over ? "Over the limit of {n} cards" : "Limit: {n} cards", { n: column.wip });
      if (over) n.setAttribute("role", "img");
      if (over) n.setAttribute("aria-label", n.title);
      head.appendChild(n);
      var menuButton = el("button", "kb-col-menu", "⋯");
      menuButton.type = "button";
      menuButton.setAttribute("aria-haspopup", "menu");
      menuButton.setAttribute("aria-label", Kit.t("Column actions") + ": " + title.textContent);
      menuButton.title = Kit.t("Column actions");
      head.appendChild(menuButton);
      section.appendChild(head);
      var list = el("ul", "kb-cards");
      list.setAttribute("role", "list");
      column.cards.forEach(function (card) { list.appendChild(cardNode(card)); });
      section.appendChild(list);
      var add = el("button", "kb-add", "+ " + Kit.t("Add a card"));
      add.type = "button";
      section.appendChild(add);
      board.appendChild(section);
    });
    if (state.columns.length < MAX_COLUMNS) {
      var more = el("button", "kb-add-col", "+ " + Kit.t("Add a column"));
      more.type = "button";
      board.appendChild(more);
    }
    if (count) {
      var last = state.columns[state.columns.length - 1], done = last ? active(last) : 0;
      count.querySelector(".kb-count-text").textContent = total ? Kit.t("{done} of {total} cards in {column}",
        { done: done, total: total, column: last ? name(last) : "" }) : Kit.t("This board has no cards yet.");
      count.querySelector(".kb-bar span").style.width = (total ? done / total * 100 : 0) + "%";
    }
    if (keep) {
      var node = board.querySelector('.kb-card[data-id="' + CSS.escape(keep) + '"]');
      if (node) { node.focus({ preventScroll: true }); node.scrollIntoView({ block: "nearest", inline: "nearest" }); }
    }
    drawing = false;
  }

  // ----- keeping the state ------------------------------------------------------------------------------------------

  var write = Kit.serial(function (snapshot) {
    if (!db) return null;
    var options = version === null ? undefined : { ifVersion: version };
    return Promise.resolve(db.set(COLLECTION, DOC, snapshot, options)).then(function (answer) {
      var doc = Kit.found(answer);
      if (doc && typeof doc.version === "number") version = doc.version;
    }, function (error) {
      var text = String(error && (error.message || error) || "");
      if (/409|changed/i.test(text)) { load(true); return; }
      db = null;                                                            // no db here: the board lives in memory
    });
  });

  function changed(focusId) {
    changes++;
    draw(focusId);
    write(B.copy(state));
  }

  function load(conflict) {
    if (!db) return Promise.resolve();
    return Promise.resolve(db.get(COLLECTION, DOC)).then(function (answer) {
      var doc = Kit.found(answer);
      if (!doc) { version = 0; return; }
      if (doc.version === version && !conflict) return;
      version = doc.version;
      var merged = B.merge(doc.data, source);
      var moved = JSON.stringify(merged) !== JSON.stringify(B.clean(doc.data));
      if (picked || editing) return;
      state = merged;
      draw();
      if (conflict) Kit.say(live, Kit.t("The board changed elsewhere: it is shown again"));
      if (moved) write(B.copy(state));                                      // a new version of the source merged in
    }, function () { db = null; });
  }

  // ----- moving, editing, adding, deleting ----------------------------------------------------------------------

  function where(id) {
    var at = B.find(state, id);
    if (!at) return "";
    return Kit.t("{column}, position {n} of {total}", { column: name(state.columns[at.column]), n: at.index + 1,
                                                       total: state.columns[at.column].cards.length });
  }

  function drop(id, column, index) {
    if (!B.move(state, id, column, index)) { draw(id); return; }
    changed(id);
    Kit.say(live, Kit.t("Moved to {place}", { place: where(id) }));
  }

  function remove(id) {
    var at = B.find(state, id);
    if (!at) return;
    var snapshot = B.copy(state);
    state.columns[at.column].cards.splice(at.index, 1);
    if (id.charAt(0) === "s") { state.gone = state.gone || []; state.gone.push(id); }
    var next = state.columns[at.column].cards[Math.min(at.index, state.columns[at.column].cards.length - 1)];
    changed(next ? next.id : null);
    if (!next) { var add = board.querySelectorAll(".kb-add")[at.column]; if (add) add.focus(); }
    undo = { state: snapshot, changes: changes, id: id };
    note(Kit.t("Card deleted"), Kit.t("Undo"), function () {
      if (!undo || undo.changes !== changes) return;
      state = undo.state;
      var back = undo.id;
      undo = null;
      changed(back);
    });
  }

  var noteTimer = 0;
  function note(text, action, run) {
    if (!toast) return;
    clearTimeout(noteTimer);
    toast.textContent = "";
    toast.appendChild(el("span", "", text));
    if (action) {
      var button = el("button", "kb-undo", action);
      button.type = "button";
      button.addEventListener("click", function () { toast.hidden = true; run(); });
      toast.appendChild(button);
    }
    toast.hidden = false;
    noteTimer = setTimeout(function () { toast.hidden = true; }, 6000);
  }

  function editor(value, done) {
    var box = el("textarea", "kb-edit");
    box.value = value;
    box.rows = 2;
    box.setAttribute("aria-label", Kit.t("Type the card; #tag and @date are optional"));
    box.placeholder = Kit.t("Type the card; #tag and @date are optional");
    var finished = false;
    function finish(keep, how) { if (finished) return; finished = true; editing = false; done(keep ? box.value : null, how); }
    box.addEventListener("keydown", function (event) {
      event.stopPropagation();
      if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); finish(true, "enter"); }
      else if (event.key === "Escape") { event.preventDefault(); finish(false, "escape"); }
    });
    box.addEventListener("blur", function () { if (!drawing) finish(true, "blur"); });
    editing = true;
    return box;
  }

  function edit(id) {
    var at = B.find(state, id), node = board.querySelector('.kb-card[data-id="' + CSS.escape(id) + '"]');
    if (!at || !node) return;
    var box = editor(line(at.card), function (value) {
      var made = value === null ? null : B.card(value);
      if (made && made.text) { at.card.text = made.text; at.card.tags = made.tags; at.card.due = made.due; changed(id); }
      else draw(id);
    });
    node.textContent = "";
    node.classList.add("kb-editing");
    node.appendChild(box);
    box.focus();
    box.select();
  }

  function add(columnIndex) {
    var section = board.querySelectorAll(".kb-col")[columnIndex];
    if (!section) return;
    var button = section.querySelector(".kb-add");
    var box = editor("", function (value, how) {
      var made = value === null ? null : B.card(value);
      if (made && made.text) {
        made.id = B.newId();
        state.columns[columnIndex].cards.push({ id: made.id, text: made.text, tags: made.tags, due: made.due });
        changed(how === "enter" ? undefined : made.id);
        Kit.say(live, Kit.t("Moved to {place}", { place: where(made.id) }));
        if (how === "enter") add(columnIndex);                              // ready for the next one
        return;
      }
      draw();
      var again = board.querySelectorAll(".kb-add")[columnIndex];
      if (again) again.focus();
    });
    button.replaceWith(box);
    box.focus();
  }

  // ----- columns: add, rename, move, delete -------------------------------------------------------------------------

  var menu = null;
  function closeMenu(focus) {
    if (!menu) return;
    var back = menu.anchor;
    back.setAttribute("aria-expanded", "false");
    menu.node.remove();
    menu = null;
    if (focus && back && document.body.contains(back)) back.focus();
  }
  function columnAt(index) { return board.querySelectorAll(".kb-col")[index]; }
  function arranged() { state.arranged = true; }
  function titleEditor(value, done) {
    var box = el("input", "kb-col-edit");
    box.value = value;
    box.maxLength = 60;
    box.setAttribute("aria-label", Kit.t("Column title"));
    var finished = false;
    function finish(keep) { if (finished) return; finished = true; editing = false; done(keep ? box.value.replace(/\s+/g, " ").trim() : null); }
    box.addEventListener("keydown", function (event) {
      event.stopPropagation();
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      else if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    box.addEventListener("blur", function () { if (!drawing) finish(true); });
    editing = true;
    return box;
  }
  function focusColumn(index) {
    var section = columnAt(index), button = section && section.querySelector(".kb-col-menu");
    if (button) button.focus();
  }
  function rename(index) {
    var section = columnAt(index), title = section && section.querySelector("h2");
    if (!title) return;
    var column = state.columns[index];
    var box = titleEditor(title.textContent, function (value) {
      if (value && value !== title.textContent) { column.title = value; column.renamed = true; changed(); }
      else draw();
      focusColumn(index);
    });
    title.replaceWith(box);
    box.focus();
    box.select();
  }
  function addColumn() {
    var button = board.querySelector(".kb-add-col");
    if (!button) return;
    var box = titleEditor("", function (value) {
      if (value) {
        state.columns.push({ id: B.newId(), title: value, renamed: true, cards: [] });
        arranged();
        changed();
        focusColumn(state.columns.length - 1);
        return;
      }
      draw();
      var again = board.querySelector(".kb-add-col");
      if (again) again.focus();
    });
    box.placeholder = Kit.t("Column title");
    button.replaceWith(box);
    box.focus();
  }
  function moveColumn(index, step) {
    var to = index + step;
    if (to < 0 || to >= state.columns.length) return;
    var moved = state.columns.splice(index, 1)[0];
    state.columns.splice(to, 0, moved);
    arranged();
    changed();
    focusColumn(to);
    Kit.say(live, Kit.t("{column}, position {n} of {total}", { column: name(moved), n: to + 1, total: state.columns.length }));
  }
  function deleteColumn(index) {
    var snapshot = B.copy(state), column = state.columns[index];
    column.cards.forEach(function (card) { if (card.id.charAt(0) === "s") { state.gone = state.gone || []; state.gone.push(card.id); } });
    state.columns.splice(index, 1);
    state.goneCols = (state.goneCols || []).concat([column.id]);
    arranged();
    changed();
    focusColumn(Math.min(index, state.columns.length - 1));
    if (!state.columns.length) { var add = board.querySelector(".kb-add-col"); if (add) add.focus(); }
    undo = { state: snapshot, changes: changes };
    note(Kit.t("Column deleted"), Kit.t("Undo"), function () {
      if (!undo || undo.changes !== changes) return;
      state = undo.state;
      undo = null;
      changed();
      focusColumn(index);
    });
  }
  function openMenu(index, anchor) {
    closeMenu(false);
    var column = state.columns[index], box = el("div", "kb-menu");
    box.setAttribute("role", "menu");
    function item(label, run, disabled) {
      var b = el("button", "kb-menu-item", label);
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.tabIndex = -1;
      if (disabled) b.disabled = true;
      b.addEventListener("click", run);
      box.appendChild(b);
    }
    function confirmDelete() {
      box.textContent = "";
      box.setAttribute("role", "alertdialog");
      var ask = el("p", "kb-menu-ask", Kit.t("Delete {column} with its cards ({count})?", { column: name(column), count: column.cards.length }));
      ask.id = "kb-menu-ask";
      box.setAttribute("aria-labelledby", ask.id);
      box.appendChild(ask);
      item(Kit.t("Delete the column"), function () { closeMenu(false); deleteColumn(index); });
      item(Kit.t("Cancel"), function () { closeMenu(true); });
      box.querySelector(".kb-menu-item").classList.add("kb-danger");
      box.querySelector(".kb-menu-item").focus();
    }
    item(Kit.t("Rename the column"), function () { closeMenu(false); rename(index); });
    item(Kit.t("Move left"), function () { closeMenu(false); moveColumn(index, -1); }, index === 0);
    item(Kit.t("Move right"), function () { closeMenu(false); moveColumn(index, 1); }, index === state.columns.length - 1);
    item(Kit.t("Limit of cards (WIP)"), function () {
      box.textContent = "";
      var field = el("input", "kb-col-edit");
      field.type = "number";
      field.min = "0";
      field.max = "99";
      field.value = column.wip ? String(column.wip) : "";
      field.placeholder = Kit.t("No limit");
      field.setAttribute("aria-label", Kit.t("Limit of cards (WIP)"));
      var set = false;
      function apply() {                                                    // Enter, or leaving the field changed
        if (set) return;
        set = true;
        var n = Math.round(+field.value);
        if (n > 0 && n <= 99) column.wip = n; else delete column.wip;
        closeMenu(false);
        changed();
        focusColumn(index);
      }
      field.addEventListener("blur", function () { if (field.value !== (column.wip ? String(column.wip) : "")) apply(); });
      field.addEventListener("keydown", function (event) {
        event.stopPropagation();
        if (event.key === "Escape") { event.preventDefault(); set = true; closeMenu(true); }
        if (event.key === "Enter") { event.preventDefault(); apply(); }
      });
      box.appendChild(field);
      field.focus();
    });
    item(Kit.t("Delete the column"), function () { if (column.cards.length) confirmDelete(); else { closeMenu(false); deleteColumn(index); } });
    box.addEventListener("keydown", function (event) {
      var items = Array.prototype.filter.call(box.querySelectorAll(".kb-menu-item"), function (b) { return !b.disabled; });
      var at = items.indexOf(document.activeElement);
      event.stopPropagation();
      if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); closeMenu(true); }
      else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      }
    });
    anchor.parentNode.appendChild(box);
    menu = { node: box, anchor: anchor };
    anchor.setAttribute("aria-expanded", "true");
    var first = box.querySelector(".kb-menu-item:not([disabled])");
    if (first) first.focus();
  }
  document.addEventListener("pointerdown", function (event) {
    if (menu && !menu.node.contains(event.target) && event.target !== menu.anchor) closeMenu(false);
  }, true);

  // ----- keys -------------------------------------------------------------------------------------------------------

  function focusAt(column, index) {
    var section = board.querySelectorAll(".kb-col")[column];
    if (!section) return;
    var cards = section.querySelectorAll(".kb-card:not([hidden])");
    var node = cards.length ? cards[Math.max(0, Math.min(index, cards.length - 1))] : section.querySelector(".kb-add");
    if (node) { node.focus(); node.scrollIntoView({ block: "nearest", inline: "nearest" }); }
  }

  board.addEventListener("keydown", function (event) {
    var card = event.target.closest && event.target.closest(".kb-card");
    if (!card || event.target.tagName === "TEXTAREA") return;
    var id = card.getAttribute("data-id"), at = B.find(state, id), key = event.key;
    if (!at) return;
    var step = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[key];
    if (picked) {
      event.preventDefault();
      if (step) {
        var column = at.column + step[0], index = step[0] ? Math.min(at.index, (state.columns[column] || { cards: [] }).cards.length) : at.index + step[1];
        if (column >= 0 && column < state.columns.length && index >= 0 && B.move(state, id, column, index)) {
          draw(id);
          Kit.say(live, where(id));
        }
      } else if (key === " " || key === "Enter") {
        picked = null;
        changed(id);
        Kit.say(live, Kit.t("Moved to {place}", { place: where(id) }));
      } else if (key === "Escape") {
        state = before;
        picked = null;
        draw(id);
        Kit.say(live, Kit.t("Move cancelled"));
      }
      return;
    }
    if (step) {
      event.preventDefault();
      focusAt(at.column + step[0], step[0] ? at.index : at.index + step[1]);
    } else if (key === " ") {
      event.preventDefault();
      before = B.copy(state);
      picked = id;
      draw(id);
      Kit.say(live, Kit.t("Picked up: {card}. Arrows move it, Space drops it, Escape cancels.", { card: at.card.text }));
    } else if (key === "Enter" || key === "F2") {
      event.preventDefault();
      edit(id);
    } else if ((key === "o" || key === "O") && window.CarlEgidBoardCard) {
      event.preventDefault();
      window.CarlEgidBoardCard.open(id);
    } else if (key === "Delete" || key === "Backspace") {
      event.preventDefault();
      remove(id);
    }
  });
  board.addEventListener("focusout", function (event) {
    if (!picked || drawing || (event.relatedTarget && board.contains(event.relatedTarget))) return;
    picked = null;                                                          // focus left the board: keep the move
    changed();
  });
  board.addEventListener("click", function (event) {
    var opener = event.target.closest(".kb-col-menu");
    if (opener) {
      var index = Array.prototype.indexOf.call(board.querySelectorAll(".kb-col"), opener.closest(".kb-col"));
      if (menu && menu.anchor === opener) closeMenu(true); else openMenu(index, opener);
      return;
    }
    if (event.target.closest(".kb-add-col")) { addColumn(); return; }
    var del = event.target.closest(".kb-del");
    if (del) { remove(del.closest(".kb-card").getAttribute("data-id")); return; }
    var plus = event.target.closest(".kb-add");
    if (plus) { add(Array.prototype.indexOf.call(board.querySelectorAll(".kb-col"), plus.closest(".kb-col"))); return; }
    var opened = event.target.closest(".kb-card");
    if (opened && !editing && !picked && window.CarlEgidBoardCard) window.CarlEgidBoardCard.open(opened.getAttribute("data-id"));
  });
  board.addEventListener("dblclick", function (event) {
    var heading = event.target.closest(".kb-col-head h2");
    if (heading && !editing) rename(Array.prototype.indexOf.call(board.querySelectorAll(".kb-col"), heading.closest(".kb-col")));
  });

  // ----- start ------------------------------------------------------------------------------------------------------

  window.CarlEgidBoardPage = {
    state: function () { return state; }, changed: changed, draw: draw, note: note, remove: remove, find: function (id) { return B.find(state, id); },
    snapshot: function () { undo = { state: B.copy(state), changes: changes + 1 }; return undo; },
    undo: function (token, focus) { if (!token || undo !== token || undo.changes !== changes) return; state = undo.state; undo = null; changed(focus); },
    filter: function (fn) { shown = fn || function () { return true; }; draw(); },
    busy: function (on) { editing = !!on; }, dueText: dueText, tagClass: tagClass, today: today, live: live
  };
  var dragger = Drag ? Drag.attach(board, { drop: drop, busy: function () { return editing || !!picked; } }) : null;
  draw();
  document.querySelectorAll(".kb-keys, .kb-count").forEach(function (node) { node.hidden = false; });
  load(false);
  setInterval(function () {
    if (document.visibilityState === "visible" && !editing && !picked && !menu && !(dragger && dragger.dragging())) load(false);
  }, POLL);
})();
