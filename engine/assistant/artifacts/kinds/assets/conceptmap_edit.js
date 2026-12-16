// The concept map's editor, for its owner and an editor only (kinds/conceptmap.py keeps this code as text in the
// page; assets/conceptmap_tools.js runs it when the bridge's capabilities say the viewer may edit). As in a mind
// mapping program: Tab adds a sub-idea, Enter an idea beside it, F2 or a double click renames, Delete removes (Ctrl+Z
// brings it back), Alt+arrows move an idea among its siblings or a level up / down, a drag drops it into another idea
// (its middle), or before / after it (its top / bottom edge); the colour button paints an idea and its sub-ideas.
// Undo / redo (Ctrl+Z, Ctrl+Shift+Z or Ctrl+Y); Save (Ctrl+S, and by itself AUTOSAVE_MS after the last change)
// publishes conceptmap.md, the kind's own source, through the bridge (office.js editor()). Text goes in with
// textContent only; a click on the selected idea still folds it.
(function () {
  "use strict";
  var kit = window.CarlEgidKit, map = window.CarlEgidMap, Office = window.CarlEgidOffice;
  if (!kit || !map || !Office || map.editing) return;
  map.editing = true;
  var t = kit.t, data = map.data, shell = map.shell, stage = map.stage;
  var MAX_NODES = 400, MAX_DEPTH = 7, MAX_TEXT = 140, MAX_UNDO = 100, AUTOSAVE_MS = 20000, DRAG = 6;
  var COLOURS = ["blue", "orange", "teal", "yellow", "pink", "green", "purple", "red"];
  var undoStack = [], redoStack = [], autosave = 0, folding = 0, field = null;
  var named = data.title === data.root.text;            // the heading follows the centre's text
  var g = window.carlegid && typeof window.carlegid.publish === "function" ? window.carlegid : null;

  // ----- the toolbar ------------------------------------------------------------------------------------------
  function button(name, label, text, keys) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "cm-" + name;
    b.textContent = text;
    b.setAttribute("aria-label", t(label) + (keys ? " (" + keys + ")" : ""));
    b.title = b.getAttribute("aria-label");
    return b;
  }
  var bar = document.createElement("div");
  bar.className = "cm-edit";
  bar.setAttribute("role", "toolbar");
  bar.setAttribute("aria-label", t("Edit the map"));
  var addChild = button("add-child", "Add a sub-idea", "↳", "Tab"), addSibling = button("add-sibling", "Add an idea beside", "+", "Enter");
  var rename = button("rename", "Rename", "✎", "F2"), remove = button("delete", "Delete", "✕", "Delete");
  var paint = button("paint", "Colour", "●", ""), undo = button("undo", "Undo", "↶", "Ctrl+Z"), redo = button("redo", "Redo", "↷", "Ctrl+Y");
  var save = document.createElement("button");
  save.type = "button";
  save.className = "cm-save primary";
  save.textContent = t("Save");
  var dot = document.createElement("span");
  dot.className = "office-dot";
  var status = document.createElement("span");
  status.className = "office-status";
  status.setAttribute("role", "status");
  var swatches = document.createElement("div");
  swatches.className = "cm-swatches";
  swatches.setAttribute("role", "group");
  swatches.setAttribute("aria-label", t("Colour"));
  swatches.hidden = true;
  COLOURS.concat(["auto"]).forEach(function (name, index) {
    var swatch = document.createElement("button");
    swatch.type = "button";
    swatch.className = "cm-swatch" + (name === "auto" ? " cm-swatch-auto" : " cm-b" + (index + 1));
    swatch.dataset.colour = name === "auto" ? "0" : String(index + 1);
    swatch.setAttribute("aria-label", t(name === "auto" ? "Automatic colour" : "Colour {n}", { n: index + 1 }));
    swatch.title = swatch.getAttribute("aria-label");
    swatches.appendChild(swatch);
  });
  [addChild, addSibling, rename, remove, paint, undo, redo].forEach(function (b) { bar.appendChild(b); });
  bar.append(swatches, dot, save, status);
  shell.querySelector(".cm-head").appendChild(bar);
  shell.classList.add("cm-editing");

  var control = Office.editor({ files: function () { return { "conceptmap.md": serialize() }; }, status: status, dot: dot,
    onSave: function () { clearTimeout(autosave); } });
  save.addEventListener("click", function () { control.save(); });

  // ----- the source, written back (kinds/conceptmap_text.py to_markdown: parse(serialize()) gives this tree) -----
  function serialize() {
    var lines = data.root.text ? ["# " + data.root.text] : [];
    if (!data.auto) lines.push("layout: " + data.mode);
    (function walk(node, depth) {
      node.children.forEach(function (child) {
        lines.push(new Array(depth + 1).join("  ") + "- " + child.text + (child.colour ? " {colour: " + COLOURS[child.colour - 1] + "}" : ""));
        walk(child, depth + 1);
      });
    })(data.root, 0);
    return lines.join("\n").trim() + "\n";
  }
  // an idea's text as the source reads it back (conceptmap_text.clean)
  function clean(text) {
    return String(text || "").replace(/\{\s*(?:colou?r|colore)\s*[:=][^{}]*\}\s*$/i, "")
      .replace(/\*\*|__|`|(?<!\w)\*(?=\S)|(?<=\S)\*(?!\w)/g, "").replace(/\s+/g, " ").trim()
      .replace(/[:;,]+$/, "").trim().slice(0, MAX_TEXT);
  }
  function count(node) { return 1 + node.children.reduce(function (sum, child) { return sum + count(child); }, 0); }
  function height(node) { return node.children.reduce(function (most, child) { return Math.max(most, 1 + height(child)); }, 0); }
  function depthOf(id) { return id.split(".").length - 1; }
  function parentId(id) { return id.split(".").slice(0, -1).join("."); }
  function indexOf(id) { return Number(id.split(".").pop()); }
  function idOf(target) {                                 // the id of a node object, after the tree changed
    var found = null;
    (function walk(node, id) {
      if (found) return;
      if (node === target) { found = id; return; }
      node.children.forEach(function (child, index) { walk(child, id + "." + index); });
    })(data.root, "0");
    return found;
  }

  // ----- changes, undo and redo -------------------------------------------------------------------------------
  function say(text) { status.textContent = text; kit.say(map.live, text); }
  function snapshot() { return JSON.stringify(data.root); }
  function states() {
    undo.disabled = !undoStack.length;
    redo.disabled = !redoStack.length;
    var id = map.active();
    remove.disabled = paint.disabled = id === "0";
    if (paint.disabled) swatches.hidden = true;
  }
  // change(): runs `edit` on the tree, keeping the folded branches and the selection on the same ideas
  function change(edit, select) {
    var before = snapshot(), closed = Object.keys(map.folded()).map(function (id) { return map.source(id); });
    var chosen = select === undefined ? map.source(map.active()) : null;
    if (edit() === false) return false;
    undoStack.push(before);
    if (undoStack.length > MAX_UNDO) undoStack.shift();
    redoStack = [];
    var folded = {};
    closed.forEach(function (node) { var id = idOf(node); if (id) folded[id] = true; });
    map.folded(folded);
    changed(typeof select === "function" ? select() : select !== undefined ? select : idOf(chosen) || "0");
    return true;
  }
  function changed(select) {
    map.draw();
    map.setActive(select);
    map.focus(select);
    outline();
    control.changed();
    clearTimeout(autosave);
    if (g) autosave = setTimeout(function () { control.save(); }, AUTOSAVE_MS);
    states();
  }
  function restore(from, to) {
    if (!from.length) return;
    to.push(snapshot());
    data.root = JSON.parse(from.pop());
    map.folded({});
    var keep = map.active();
    var exists = true;
    try { exists = !!map.source(keep); } catch (error) { exists = false; }
    changed(exists ? keep : "0");
  }

  function fresh() { return { text: t("New idea"), children: [] }; }
  function full() {
    if (count(data.root) < MAX_NODES) return false;
    say(t("A map holds at most {n} ideas", { n: MAX_NODES }));
    return true;
  }
  function addUnder(id) {
    if (full()) return;
    if (depthOf(id) >= MAX_DEPTH) { say(t("Ideas go at most {n} levels deep", { n: MAX_DEPTH })); return; }
    var node = fresh();
    delete map.folded()[id];
    change(function () { map.source(id).children.push(node); }, id + "." + map.source(id).children.length);
    startRename(map.active(), true);
  }
  function addBeside(id) {
    if (id === "0") { addUnder(id); return; }
    if (full()) return;
    var node = fresh(), at = indexOf(id) + 1, parent = parentId(id);
    change(function () { map.source(parent).children.splice(at, 0, node); }, parent + "." + at);
    startRename(map.active(), true);
  }
  function erase(id) {
    if (id === "0") return;
    var parent = parentId(id), at = indexOf(id), name = map.source(id).text;
    var next = at > 0 ? parent + "." + (at - 1) : map.source(parent).children.length > 1 ? id : parent;
    change(function () { map.source(parent).children.splice(at, 1); }, next);
    say(t("Deleted “{name}” (Ctrl+Z brings it back)", { name: name }));
  }
  function colour(id, value) {
    if (id === "0") return;
    change(function () {
      var node = map.source(id);
      if (value) node.colour = value; else delete node.colour;
    });
  }
  // move(id, target, where): where "child" (the last sub-idea of target), "before" or "after" target
  function move(id, target, where) {
    if (id === "0" || target === id || target.indexOf(id + ".") === 0) return false;
    if (target === "0" && where !== "child") return false;
    var node = map.source(id), host = where === "child" ? target : parentId(target);
    if (depthOf(host) + 1 + height(node) > MAX_DEPTH) { say(t("Ideas go at most {n} levels deep", { n: MAX_DEPTH })); return false; }
    var anchor = map.source(target);
    if (where === "child") delete map.folded()[target];
    return change(function () {
      var from = findParent(node).children;
      from.splice(from.indexOf(node), 1);
      if (where === "child") { anchor.children.push(node); return; }
      var list = findParent(anchor).children;
      list.splice(list.indexOf(anchor) + (where === "after" ? 1 : 0), 0, node);
    }, function () { return idOf(node); });
  }
  function findParent(child) {
    var found = null;
    (function walk(node) {
      if (found) return;
      if (node.children.indexOf(child) >= 0) { found = node; return; }
      node.children.forEach(walk);
    })(data.root);
    return found;
  }
  function shift(id, key) {                               // Alt+arrows: among the siblings, a level up or down
    if (id === "0") return;
    var parent = parentId(id), at = indexOf(id), siblings = map.source(parent).children;
    if (key === "ArrowUp" && at > 0) move(id, parent + "." + (at - 1), "before");
    else if (key === "ArrowDown" && at < siblings.length - 1) move(id, parent + "." + (at + 1), "after");
    else if (key === "ArrowRight" && at > 0) move(id, parent + "." + (at - 1), "child");
    else if (key === "ArrowLeft" && parent !== "0") move(id, parent, "after");
  }

  // ----- renaming in place ------------------------------------------------------------------------------------
  function startRename(id, isNew) {
    var group = map.node(id);
    if (!group || field) return;
    var box = group.querySelector("rect").getBoundingClientRect(), room = stage.getBoundingClientRect();
    var node = map.source(id), before = node.text;
    field = document.createElement("input");
    field.type = "text";
    field.className = "cm-field";
    field.value = node.text;
    field.maxLength = MAX_TEXT;
    field.setAttribute("aria-label", t("Rename"));
    field.style.left = Math.max(4, box.left - room.left - 8) + "px";
    field.style.top = (box.top - room.top + box.height / 2) + "px";
    field.style.width = Math.max(160, box.width + 16) + "px";
    var input = field;
    function finish(keep) {
      if (field !== input) return;
      field = null;
      var text = clean(input.value);
      input.remove();
      if (keep && text && text !== before) change(function () { node.text = text; });
      else map.focus(idOf(node) || "0");
      if (isNew && !keep) say(t("New idea"));
    }
    input.addEventListener("keydown", function (event) {
      event.stopPropagation();
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      else if (event.key === "Escape") { event.preventDefault(); finish(false); }
      else if (event.key === "Tab") { event.preventDefault(); finish(true); }
    });
    input.addEventListener("pointerdown", function (event) { event.stopPropagation(); });
    input.addEventListener("blur", function () { finish(true); });
    stage.appendChild(input);
    input.focus();
    input.select();
  }

  // ----- the mouse and the finger -----------------------------------------------------------------------------
  var pressedOn = null;                                   // the selected idea when the press began (focus moves it)
  map.hooks.click = function (id, event) {
    if (event.detail > 1) return true;                    // the second click of a double click
    if (id !== pressedOn) { map.setActive(id); map.focus(id); states(); return true; }
    clearTimeout(folding);
    folding = setTimeout(function () { map.toggle(id); map.focus(id); }, 260);
    return true;
  };
  map.svg.addEventListener("dblclick", function (event) {
    var group = event.target.closest && event.target.closest(".cm-n");
    if (!group) return;
    clearTimeout(folding);
    event.preventDefault();
    startRename(group.dataset.id, false);
  });
  map.hooks.press = function (id, event) {
    pressedOn = map.active();
    if (id === "0" || field) return false;
    var start = { x: event.clientX, y: event.clientY }, group = map.node(id), lifted = false, target = null;
    var item = map.item(id);
    function clear() {
      shell.querySelectorAll(".cm-drop-child,.cm-drop-before,.cm-drop-after").forEach(function (node) {
        node.classList.remove("cm-drop-child", "cm-drop-before", "cm-drop-after");
      });
    }
    function moveTo(event) {
      var dx = event.clientX - start.x, dy = event.clientY - start.y;
      if (!lifted && Math.hypot(dx, dy) < DRAG) return;
      if (!lifted) { lifted = true; group.classList.add("cm-lifted"); }
      var k = map.zoomLevel();
      group.style.transform = "translate(" + (item.x + dx / k) + "px," + (item.y + dy / k) + "px)";
      clear();
      target = null;
      var under = document.elementFromPoint(event.clientX, event.clientY), hit = under && under.closest && under.closest(".cm-n");
      if (!hit || hit === group) return;
      var rect = hit.getBoundingClientRect(), y = (event.clientY - rect.top) / Math.max(1, rect.height);
      var where = hit.dataset.id === "0" ? "child" : y < 0.25 ? "before" : y > 0.75 ? "after" : "child";
      target = { id: hit.dataset.id, where: where };
      hit.classList.add("cm-drop-" + where);
    }
    function end(event) {
      window.removeEventListener("pointermove", moveTo);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      if (!lifted) return;
      group.classList.remove("cm-lifted");
      clear();
      if (event.type === "pointerup" && target && move(id, target.id, target.where)) return;
      map.draw();                                         // back where it was
    }
    window.addEventListener("pointermove", moveTo);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    return true;
  };

  // ----- the keyboard -----------------------------------------------------------------------------------------
  function typing(event) { return event.target.closest && event.target.closest("input, textarea, select"); }
  document.addEventListener("keydown", function (event) {
    if (typing(event) || !(event.ctrlKey || event.metaKey) || event.altKey) return;
    var key = event.key.toLowerCase();
    if (key === "z" && !event.shiftKey) { event.preventDefault(); restore(undoStack, redoStack); }
    else if (key === "y" || (key === "z" && event.shiftKey)) { event.preventDefault(); restore(redoStack, undoStack); }
  });
  shell.addEventListener("keydown", function (event) {
    var group = event.target.closest && event.target.closest(".cm-n");
    if (!group || typing(event) || event.ctrlKey || event.metaKey) return;
    var id = group.dataset.id, key = event.key;
    if (event.altKey) { if (/^Arrow/.test(key)) shift(id, key); else return; }
    else if (key === "Tab" && !event.shiftKey) addUnder(id);
    else if (key === "Enter" && !event.shiftKey) addBeside(id);
    else if (key === "F2") startRename(id, false);
    else if (key === "Delete" || key === "Backspace") erase(id);
    else return;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  map.after(states);

  // ----- the toolbar's buttons --------------------------------------------------------------------------------
  bar.addEventListener("click", function (event) {
    var b = event.target.closest && event.target.closest("button");
    if (!b || b === save) return;
    var id = map.active();
    if (b === addChild) addUnder(id);
    else if (b === addSibling) addBeside(id);
    else if (b === rename) startRename(id, false);
    else if (b === remove) erase(id);
    else if (b === undo) restore(undoStack, redoStack);
    else if (b === redo) restore(redoStack, undoStack);
    else if (b === paint) { swatches.hidden = !swatches.hidden; if (!swatches.hidden) swatches.firstChild.focus(); }
    else if (b.dataset.colour) { swatches.hidden = true; colour(id, Number(b.dataset.colour)); }
  });
  bar.addEventListener("pointerdown", function (event) { if (event.target.closest("button")) event.preventDefault(); });

  // ----- the outline under the map, kept in step --------------------------------------------------------------
  function outline() {
    var list = shell.querySelector(".cm-list");
    if (!list) return;
    list.textContent = "";
    var head = document.createElement("p"), strong = document.createElement("strong");
    strong.textContent = data.root.text;
    head.appendChild(strong);
    list.appendChild(head);
    (function walk(node, into) {
      if (!node.children.length) return;
      var ul = document.createElement("ul");
      node.children.forEach(function (child) {
        var li = document.createElement("li");
        li.textContent = child.text;
        walk(child, li);
        ul.appendChild(li);
      });
      into.appendChild(ul);
    })(data.root, list);
    var title = shell.querySelector(".cm-head h1");
    if (title && named) { data.title = data.root.text; title.textContent = data.root.text; }
  }

  var keys = shell.querySelector(".cm-keys-edit");
  if (keys) keys.hidden = false;
  map.serialize = serialize;
  states();
  kit.say(map.live, t("You can edit this map"));
})();
