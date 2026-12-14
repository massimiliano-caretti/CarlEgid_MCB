// The board kind's page (kinds/kanban.py draws the board once; this script redraws it from the state on every change).
// The state ({columns: [{id, title, cards: [{id, text, tags, due}]}], sig, gone}, see assets/kanban_state.js) lives
// in the artifact's db, collection "board", document "state": every viewer sees the same board, a change is written
// with the version it was made on (a refused write reads the board again), and the board is read again every 5 s while
// the page is in view. Without the db (a file opened on its own) it lives in memory.
// Keys on a card: arrows move between cards, Space picks it up (then arrows move it, Space drops it, Escape puts it
// back), Enter edits it, Delete removes it (Undo in the note that appears). Mouse and touch drag: kanban_drag.js.
(function () {
  "use strict";
  var Kit = window.CarlEgidKit, B = window.CarlEgidBoard, Drag = window.CarlEgidBoardDrag;
  var island = document.getElementById("kb-data"), board = document.querySelector(".kb-board");
  if (!Kit || !B || !island || !board) return;
  var COLLECTION = "board", DOC = "state", POLL = 5000, TAGS = 8;
  var source = JSON.parse(island.textContent || "{}");
  var state = B.clean(source);
  var db = window.carlegid && window.carlegid.db && typeof window.carlegid.db.get === "function" ? window.carlegid.db : null;
  var version = null, picked = null, before = null, editing = false, drawing = false, undo = null, changes = 0;
  var live = document.querySelector(".kb-live"), toast = document.querySelector(".kb-toast");
  var count = document.querySelector(".kb-count"), lang = Kit.lang();
  var today = (function () { var d = new Date(); return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); })();

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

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
    var remove = el("button", "kb-del", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", Kit.t("Delete the card"));
    remove.title = Kit.t("Delete the card");
    remove.tabIndex = -1;
    item.appendChild(remove);
    return item;
  }

  function draw(focusId) {
    var active = document.activeElement;
    var keep = focusId || (active && active.classList && active.classList.contains("kb-card") ? active.getAttribute("data-id") : null);
    drawing = true;
    board.textContent = "";
    var total = 0;
    state.columns.forEach(function (column, c) {
      total += column.cards.length;
      var section = el("section", "kb-col kb-c" + (c % 8 + 1));
      section.setAttribute("data-col", column.id);
      section.setAttribute("aria-labelledby", "kb-h-" + c);
      var head = el("header", "kb-col-head"), title = el("h2", "", Kit.t(column.title));
      title.id = "kb-h-" + c;
      head.appendChild(title);
      head.appendChild(el("span", "kb-n", String(column.cards.length)));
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
    if (count) {
      var last = state.columns[state.columns.length - 1], done = last ? last.cards.length : 0;
      count.querySelector(".kb-count-text").textContent = total ? Kit.t("{done} of {total} cards in {column}",
        { done: done, total: total, column: last ? Kit.t(last.title) : "" }) : Kit.t("This board has no cards yet.");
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
    return Kit.t("{column}, position {n} of {total}", { column: Kit.t(state.columns[at.column].title), n: at.index + 1,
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

  // ----- keys -------------------------------------------------------------------------------------------------------

  function focusAt(column, index) {
    var section = board.querySelectorAll(".kb-col")[column];
    if (!section) return;
    var cards = section.querySelectorAll(".kb-card");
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
    var del = event.target.closest(".kb-del");
    if (del) { remove(del.closest(".kb-card").getAttribute("data-id")); return; }
    var plus = event.target.closest(".kb-add");
    if (plus) add(Array.prototype.indexOf.call(board.querySelectorAll(".kb-col"), plus.closest(".kb-col")));
  });
  board.addEventListener("dblclick", function (event) {
    var card = event.target.closest(".kb-card");
    if (card && !editing) edit(card.getAttribute("data-id"));
  });

  // ----- start ------------------------------------------------------------------------------------------------------

  var dragger = Drag ? Drag.attach(board, { drop: drop, busy: function () { return editing || !!picked; } }) : null;
  draw();
  document.querySelectorAll(".kb-keys, .kb-count").forEach(function (node) { node.hidden = false; });
  load(false);
  setInterval(function () {
    if (document.visibilityState === "visible" && !editing && !picked && !(dragger && dragger.dragging())) load(false);
  }, POLL);
})();
