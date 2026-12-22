// The whiteboard kind, the editor: an endless canvas (wheel pans, Ctrl+wheel or the buttons zoom, Space+drag or the
// middle button pans, two fingers pan and pinch), pen, rectangle, ellipse, line, arrow (its ends attach to the shapes
// they start or end on and follow them), sticky note, text, a label inside a rectangle or an ellipse (double-click
// the shape, or Enter: centred, wrapped to the shape, moved and resized with it), picture, eraser, select / move / resize (a box around the
// selection with a corner handle; Shift+click adds or removes one, a drag on empty space selects by area), arrows
// nudge the selection (Shift: 10 px; a run of presses is one undo step), stroke and fill colours and stroke width,
// copy / cut / paste / duplicate (board_tools.js), undo / redo, zoom to fit and to 100%, "Ask CarlEgid" over the
// selection, Save (Ctrl+S) as a new version. A drag redraws only what moves. Texts go in as textContent only. Needs
// office.js and board_draw.js first.
(function (root) {
  "use strict";
  var Office = root.CarlEgidOffice, Draw = root.CarlEgidBoardDraw, t = Office.t, el = Draw.el, boxOf = Draw.boxOf, union = Draw.union;
  var NOTE_COLOURS = ["#fde68a", "#fbcfe8", "#bfdbfe", "#bbf7d0", "#fed7aa", "#e9d5ff"];
  var SHORTCUTS = { v: "select", p: "pen", r: "rect", o: "ellipse", l: "line", a: "arrow", n: "note", t: "text", e: "eraser" };
  var MIN_ZOOM = 0.1, MAX_ZOOM = 6, MAX_UNDO = 100, NUDGE_MS = 1000;
  var island = document.getElementById("carlegid-source");
  var board = JSON.parse((island && island.textContent) || "{}");
  board.items = Array.isArray(board.items) ? board.items : [];
  var stage = document.querySelector("main.board"), $ = function (q) { return document.querySelector(q); };
  var view = { x: 0, y: 0, z: 1 }, tool = "select", selected = [], undo = [], redo = [], action = null, space = false;
  var colourInput = $('[data-act="color"]'), widthInput = $('[data-act="width"]'), asker = Office.asker();
  var counter = board.items.length, nodes = {}, byId = {}, nudged = null, touches = {}, pinch = null;
  var style = { fill: "none" };

  stage.textContent = "";
  var svg = el("svg", { "class": "board-svg" }), world = el("g", {}), overlay = el("g", { "class": "overlay" });
  svg.append(world, overlay);
  var hint = document.createElement("p");
  hint.className = "board-hint";
  hint.textContent = t("Double-click to write");
  stage.append(svg, hint);
  var control = Office.editor({
    files: function () { return { "board.json": JSON.stringify(board) }; }, label: t("Edited on the whiteboard"),
    status: $(".office-status"), dot: $(".office-dot")
  });

  function find(id) {
    var item = byId[id];
    if (item && board.items.indexOf(item) >= 0) return item;
    for (var i = 0; i < board.items.length; i++) if (board.items[i].id === id) return board.items[i];
    return null;
  }
  function nextId() { counter += 1; return "i" + counter + "-" + Date.now().toString(36); }
  function toWorld(clientX, clientY) {
    var r = svg.getBoundingClientRect();
    return { x: (clientX - r.left - view.x) / view.z, y: (clientY - r.top - view.y) / view.z };
  }
  function round(v) { return Math.round(v * 10) / 10; }

  // ----- drawing -----------------------------------------------------------------------------------------------
  function render() {
    world.textContent = "";
    nodes = {};
    byId = {};
    board.items.forEach(function (item) {
      var node = Draw.draw(item);
      world.appendChild(node);
      nodes[item.id] = node;
      byId[item.id] = item;
      if (item.type === "text") fitText(item, node);
    });
    hint.hidden = board.items.length > 0;
    place();
    marks();
  }
  function redraw(item) {                          // one item drawn again in its place (a drag, a nudge)
    var node = Draw.draw(item), old = nodes[item.id];
    if (old && old.parentNode) old.replaceWith(node); else world.appendChild(node);
    nodes[item.id] = node;
    byId[item.id] = item;
    if (item.type === "text") fitText(item, node);
  }
  function fitText(item, node) {
    var text = node.querySelector("text");
    if (!text || !text.getBBox) return;
    var box = text.getBBox();
    item.w = Math.max(20, Math.round(box.width) + 4);
    item.h = Math.max(item.size * 1.3, Math.round(box.height) + 4);
    node.querySelector(".hit-box").setAttribute("width", item.w);
    node.querySelector(".hit-box").setAttribute("height", item.h);
  }
  function place() {
    world.setAttribute("transform", "translate(" + view.x + " " + view.y + ") scale(" + view.z + ")");
    overlay.setAttribute("transform", world.getAttribute("transform"));
    var size = 24 * view.z;
    stage.style.backgroundSize = size + "px " + size + "px";
    stage.style.backgroundPosition = view.x + "px " + view.y + "px";
    $(".zoom-level").textContent = Math.round(view.z * 100) + "%";
  }
  function marks(box) {
    overlay.textContent = "";
    var items = box ? null : selected.map(find).filter(Boolean);
    if (!box && !items.length) return;
    var b = box || union(items.map(boxOf)), pad = 6 / view.z;
    overlay.appendChild(el("rect", { x: b.x - pad, y: b.y - pad, width: b.w + 2 * pad, height: b.h + 2 * pad, "class": "sel", "stroke-width": 1.5 / view.z }));
    var s = 10 / view.z;
    overlay.appendChild(el("rect", { x: b.x + b.w + pad - s / 2, y: b.y + b.h + pad - s / 2, width: s, height: s, "class": "handle", "data-handle": "1", "stroke-width": 1.5 / view.z }));
  }

  // ----- changes -----------------------------------------------------------------------------------------------
  function remember() {
    undo.push(JSON.stringify(board.items));
    if (undo.length > MAX_UNDO) undo.shift();
    redo = [];
    nudged = null;
  }
  function changed() { control.changed(); render(); buttons(); }
  function restore(from, to) {
    if (!from.length) return;
    to.push(JSON.stringify(board.items));
    board.items = JSON.parse(from.pop());
    nudged = null;
    selected = selected.filter(find);
    changed();
  }
  function buttons() {
    $('[data-act="undo"]').disabled = !undo.length;
    $('[data-act="redo"]').disabled = !redo.length;
    ["delete", "front", "copy", "duplicate"].forEach(function (act) { $('[data-act="' + act + '"]').disabled = !selected.length; });
    if (tools) tools.update();
  }
  function setTool(name) {
    tool = name;
    document.querySelectorAll('[data-act^="tool-"]').forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-act") === "tool-" + name ? "true" : "false"); });
    stage.setAttribute("data-tool", name);
    if (name !== "select") { selected = []; marks(); asker.hide(); buttons(); }
  }
  function select(ids) { selected = ids; marks(); buttons(); offer(); }
  function removeSelected() {
    if (!selected.length) return;
    remember();
    board.items = board.items.filter(function (i) { return selected.indexOf(i.id) < 0; });
    selected = [];
    asker.hide();
    changed();
  }
  // the arrows attached to any of `ids` (and not among them): drawn again when those move
  function attachedTo(ids) {
    var set = {};
    ids.forEach(function (id) { set[id] = true; });
    return board.items.filter(function (i) { return (i.from && set[i.from] || i.to && set[i.to]) && !set[i.id]; });
  }
  function follow(arrows) { arrows.forEach(function (a) { Draw.attach(a, find); redraw(a); }); }
  // arrows moved without the shapes they were attached to come free of them
  function loosen(ids) {
    var set = {};
    ids.forEach(function (id) { set[id] = true; });
    ids.map(find).forEach(function (item) {
      if (!item || !item.points) return;
      if (item.from && !set[item.from]) delete item.from;
      if (item.to && !set[item.to]) delete item.to;
    });
  }
  function nudge(dx, dy) {
    var items = selected.map(find).filter(Boolean), key = selected.join(","), now = Date.now();
    if (!items.length) return;
    if (!(nudged && nudged.key === key && now - nudged.at < NUDGE_MS && undo.length)) remember();
    nudged = { key: key, at: now };
    items.forEach(function (item) {
      if (item.points) item.points = item.points.map(function (q) { return [round(q[0] + dx), round(q[1] + dy)]; });
      else { item.x = round(item.x + dx); item.y = round(item.y + dy); }
    });
    loosen(selected);
    items.forEach(redraw);
    follow(attachedTo(selected));
    control.changed();
    marks();
    buttons();
    offer();
  }

  // ----- "Ask CarlEgid" ----------------------------------------------------------------------------------------
  function describe(item) {
    var b = boxOf(item), where = " (" + Math.round(b.x) + ", " + Math.round(b.y) + ")";
    if (item.type === "note" || item.type === "text") return item.type + where + ": " + item.text;
    if (item.type === "image") return "image" + where + " " + Math.round(b.w) + "×" + Math.round(b.h);
    return item.type + where + " " + Math.round(b.w) + "×" + Math.round(b.h) + " " + item.color + (item.text ? ": " + item.text : "");
  }
  function offer() {
    var items = selected.map(find).filter(Boolean);
    if (!items.length || tool !== "select") { asker.hide(); return; }
    var b = union(items.map(boxOf)), r = svg.getBoundingClientRect();
    var rect = { left: r.left + view.x + b.x * view.z, top: r.top + view.y + b.y * view.z - 8, bottom: r.top + view.y + (b.y + b.h) * view.z + 8 };
    asker.show(items.map(describe).join("\n"), rect, { selector: selected.join(",").slice(0, 300) });
  }

  // ----- text editing ------------------------------------------------------------------------------------------
  // `fresh`: the item was just placed and is not in the history yet: left empty it goes away without a trace (no undo
  // step, no unsaved change); written, the board as it was before it joins the undo list
  // a shape's label: the editor centred on the shape, as wide as the label's room, as tall as its lines; the drawn
  // label hidden meanwhile; emptied, the label goes; the shape grows to a label taller than it
  function editText(item, fresh) {
    if (isShape(item)) return editLabel(item);
    var r = svg.getBoundingClientRect(), area = document.createElement("textarea"), pad = item.type === "note" ? 14 : 0;
    area.className = "board-editor" + (item.type === "note" ? " on-note" : "");
    area.value = item.text || "";
    area.style.left = (r.left + root.scrollX + view.x + (item.x + pad) * view.z) + "px";
    area.style.top = (r.top + root.scrollY + view.y + (item.y + (pad ? 10 : 0)) * view.z) + "px";
    area.style.width = Math.max(120, (item.w - 2 * pad) * view.z) + "px";
    area.style.height = Math.max(item.size * 1.6 * view.z, (item.h - (pad ? 20 : 0)) * view.z) + "px";
    area.style.fontSize = item.size * view.z + "px";
    area.style.color = item.type === "note" ? "#2a2520" : item.color;
    writing(item, area, fresh);
  }
  function editLabel(item) {
    var r = svg.getBoundingClientRect(), area = document.createElement("textarea"), room = Draw.labelRoom(item);
    var size = +item.size || Draw.LABEL_SIZE, shown = nodes[item.id] && nodes[item.id].querySelector(".shape-label");
    area.className = "board-editor on-shape";
    area.value = item.text || "";
    area.style.left = (r.left + root.scrollX + view.x + (room.cx - room.w / 2) * view.z) + "px";
    area.style.width = room.w * view.z + "px";
    area.style.fontSize = size * view.z + "px";
    function centre() {
      area.style.height = "0px";
      var tall = Math.max(area.scrollHeight, size * 1.25 * view.z);
      area.style.height = tall + "px";
      area.style.top = (r.top + root.scrollY + view.y + room.cy * view.z - tall / 2) + "px";
    }
    if (shown) shown.style.visibility = "hidden";
    area.addEventListener("input", centre);
    writing(item, area, false, size);
    centre();
  }
  function isShape(item) { return item.type === "rect" || item.type === "ellipse"; }
  function fitLabel(item) {                         // a shape as tall as its label at least; its arrows follow
    if (!isShape(item) || !item.text || Draw.labelHeight(item) <= item.h) return;
    item.h = Draw.labelHeight(item);
    attachedTo([item.id]).forEach(function (a) { Draw.attach(a, find); });
  }
  function writing(item, area, fresh, size) {
    document.body.appendChild(area);
    area.focus();
    area.select();
    var before = JSON.stringify(fresh ? board.items.filter(function (i) { return i !== item; }) : board.items);
    function done() {
      area.remove();
      var text = area.value.slice(0, 5000);
      if (isShape(item)) {
        if (text.trim()) { item.text = text; item.size = size; fitLabel(item); } else { delete item.text; delete item.size; }
      } else if (!text.trim() && (item.type === "text" || fresh)) {
        board.items = board.items.filter(function (i) { return i !== item; });
        selected = selected.filter(find);
      } else {
        item.text = text;
        if (item.type === "note") item.h = Math.max(item.h, Draw.noteHeight(item));    // a note grows to its text
      }
      if (JSON.stringify(board.items) !== before) {
        undo.push(before);
        if (undo.length > MAX_UNDO) undo.shift();
        redo = [];
        nudged = null;
        changed();
      } else { render(); buttons(); }
    }
    area.addEventListener("blur", done);
    area.addEventListener("keydown", function (event) {
      if (event.key === "Escape" || (event.key === "Enter" && (event.ctrlKey || event.metaKey))) { event.preventDefault(); area.blur(); }
      event.stopPropagation();
    });
  }

  // ----- pointer -----------------------------------------------------------------------------------------------
  function itemAt(event) {
    var node = event.target.closest && event.target.closest("[data-id]");
    return node ? find(node.getAttribute("data-id")) : null;
  }
  // two fingers on the board pan and pinch (whatever the tool); the first finger's action is dropped
  function gesture(event, phase) {
    if (event.pointerType !== "touch") return false;
    if (phase === "down") touches[event.pointerId] = { x: event.clientX, y: event.clientY };
    else if (phase === "move" && touches[event.pointerId]) touches[event.pointerId] = { x: event.clientX, y: event.clientY };
    else if (phase === "up") delete touches[event.pointerId];
    var ids = Object.keys(touches);
    if (ids.length < 2) { var was = Boolean(pinch); pinch = null; return was; }
    var a = touches[ids[0]], b = touches[ids[1]], mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, span = Math.hypot(a.x - b.x, a.y - b.y) || 1;
    if (!pinch) {
      if (action && action.kind !== "pan") { cancelAction(); }
      pinch = { mid: mid, span: span };
      return true;
    }
    view.x += mid.x - pinch.mid.x;
    view.y += mid.y - pinch.mid.y;
    zoomAt(mid.x, mid.y, span / pinch.span);
    pinch = { mid: mid, span: span };
    return true;
  }
  function cancelAction() {                         // a second finger: what the first one started is undone
    var was = action;
    action = null;
    if (!was || was.kind === "pan" || was.kind === "marquee") return;
    if (was.kind === "write") board.items = board.items.filter(function (i) { return i !== was.item; });
    else if (undo.length) board.items = JSON.parse(undo.pop());
    selected = selected.filter(find);
    render();
    buttons();
  }
  svg.addEventListener("pointerdown", function (event) {
    if (event.button === 2) return;
    try { svg.setPointerCapture(event.pointerId); } catch (error) { /* a synthetic pointer */ }
    if (gesture(event, "down")) return;
    var p = toWorld(event.clientX, event.clientY), colour = colourInput.value, width = +widthInput.value;
    asker.hide();
    if (tools) tools.close();
    if (event.button === 1 || space) { action = { kind: "pan", sx: event.clientX, sy: event.clientY, vx: view.x, vy: view.y }; return; }
    if (tool === "select") {
      if (event.target.getAttribute("data-handle")) {
        var items = selected.map(find).filter(Boolean);
        remember();
        action = { kind: "resize", box: union(items.map(boxOf)), start: JSON.parse(JSON.stringify(items)), items: items, p: p, arrows: attachedTo(selected) };
        return;
      }
      var hit = itemAt(event);
      if (hit) {
        if (event.shiftKey) { select(selected.indexOf(hit.id) >= 0 ? selected.filter(function (i) { return i !== hit.id; }) : selected.concat(hit.id)); }
        else if (selected.indexOf(hit.id) < 0) select([hit.id]);
        remember();
        var moving = selected.map(find).filter(Boolean);
        action = { kind: "move", p: p, items: moving, start: JSON.parse(JSON.stringify(moving)), box: moving.length ? union(moving.map(boxOf)) : null, arrows: attachedTo(selected), moved: false };
        return;
      }
      action = { kind: "marquee", p: p, add: event.shiftKey ? selected.slice() : [], boxes: board.items.map(function (i) { return { id: i.id, b: boxOf(i) }; }) };
      if (!event.shiftKey) select([]);
      return;
    }
    if (tool === "eraser") { remember(); action = { kind: "erase", removed: 0 }; erase(event); return; }
    var item = { id: nextId(), type: tool, color: colour, width: width };
    if (tool === "pen") item.points = [[round(p.x), round(p.y)]];
    else if (tool === "line" || tool === "arrow") {
      item.points = [[round(p.x), round(p.y)], [round(p.x), round(p.y)]];
      var start = Draw.topAt(board.items, p.x, p.y);
      if (start) item.from = start.id;
    } else if (tool === "note" || tool === "text") {
      // placed now, written once the button is up: the press's own focus change would close an editor opened here
      Object.assign(item, { x: round(p.x), y: round(p.y), w: tool === "note" ? 200 : 160, h: tool === "note" ? 160 : 34, text: "", size: tool === "note" ? 18 : 24 });
      if (tool === "note") item.color = NOTE_COLOURS.indexOf(colour) >= 0 ? colour : NOTE_COLOURS[board.items.filter(function (i) { return i.type === "note"; }).length % NOTE_COLOURS.length];
      board.items.push(item);
      render();
      setTool("select");
      select([item.id]);
      action = { kind: "write", item: item };
      return;
    } else Object.assign(item, { x: round(p.x), y: round(p.y), w: 1, h: 1, fill: style.fill });
    remember();
    board.items.push(item);
    action = { kind: "draw", item: item, p: p };
    render();
  });
  function erase(event) {
    var under = document.elementFromPoint(event.clientX, event.clientY), node = under && under.closest && under.closest("[data-id]");
    if (!node || !svg.contains(node)) return;
    var id = node.getAttribute("data-id");
    board.items = board.items.filter(function (i) { return i.id !== id; });
    node.remove();
    delete nodes[id];
    action.removed += 1;
  }
  svg.addEventListener("pointermove", function (event) {
    if (gesture(event, "move")) return;
    if (!action) return;
    var p = toWorld(event.clientX, event.clientY);
    if (action.kind === "pan") { view.x = action.vx + event.clientX - action.sx; view.y = action.vy + event.clientY - action.sy; place(); return; }
    if (action.kind === "erase") { erase(event); return; }
    if (action.kind === "write") return;
    if (action.kind === "move") {
      var dx = p.x - action.p.x, dy = p.y - action.p.y, shift = "translate(" + round(dx) + " " + round(dy) + ")";
      action.moved = action.moved || Math.abs(dx) + Math.abs(dy) > 0.5 / view.z;
      action.dx = dx;
      action.dy = dy;
      action.items.forEach(function (item, i) {     // the model follows; the nodes only shift until the drop
        var orig = action.start[i];
        if (orig.points) item.points = orig.points.map(function (q) { return [round(q[0] + dx), round(q[1] + dy)]; });
        else { item.x = round(orig.x + dx); item.y = round(orig.y + dy); }
        var node = nodes[item.id];
        if (node) node.setAttribute("transform", shift);
      });
      follow(action.arrows);
      if (action.box) marks({ x: action.box.x + dx, y: action.box.y + dy, w: action.box.w, h: action.box.h });
      return;
    }
    if (action.kind === "resize") {
      var b = action.box, sx = Math.max(0.05, (b.w + p.x - action.p.x) / (b.w || 1)), sy = Math.max(0.05, (b.h + p.y - action.p.y) / (b.h || 1));
      action.start.forEach(function (orig) {
        var item = find(orig.id);
        if (!item) return;
        if (orig.points) item.points = orig.points.map(function (q) { return [round(b.x + (q[0] - b.x) * sx), round(b.y + (q[1] - b.y) * sy)]; });
        else {
          item.x = round(b.x + (orig.x - b.x) * sx); item.y = round(b.y + (orig.y - b.y) * sy);
          item.w = Math.max(4, round(orig.w * sx)); item.h = Math.max(4, round(orig.h * sy));
          if (item.type === "text") item.size = Math.max(8, Math.min(200, round(orig.size * sy)));
        }
        redraw(item);
      });
      follow(action.arrows);
      marks();
      return;
    }
    if (action.kind === "marquee") {
      var x = Math.min(p.x, action.p.x), y = Math.min(p.y, action.p.y), w = Math.abs(p.x - action.p.x), h = Math.abs(p.y - action.p.y);
      selected = action.add.concat(action.boxes.filter(function (e) {
        var bx = e.b;
        return bx.x >= x && bx.y >= y && bx.x + bx.w <= x + w && bx.y + bx.h <= y + h && action.add.indexOf(e.id) < 0;
      }).map(function (e) { return e.id; }));
      marks();
      overlay.appendChild(el("rect", { x: x, y: y, width: w, height: h, "class": "marquee", "stroke-width": 1 / view.z }));
      return;
    }
    var item = action.item;
    if (item.type === "pen") {
      var last = item.points[item.points.length - 1];
      if (Math.hypot(p.x - last[0], p.y - last[1]) * view.z >= 1.5 && item.points.length < 5000) item.points.push([round(p.x), round(p.y)]);
    } else if (item.points) {
      item.points[1] = [round(p.x), round(p.y)];
      var target = Draw.topAt(board.items, p.x, p.y, item.from);
      overlay.textContent = "";
      if (target && target.id !== item.id) overlay.appendChild(el("rect", { x: target.x - 4, y: target.y - 4, width: target.w + 8, height: target.h + 8, rx: 6, "class": "bind-target", "stroke-width": 2 / view.z }));
    } else {
      item.x = round(Math.min(p.x, action.p.x)); item.y = round(Math.min(p.y, action.p.y));
      item.w = round(Math.max(1, Math.abs(p.x - action.p.x))); item.h = round(Math.max(1, Math.abs(p.y - action.p.y)));
      if (event.shiftKey) { item.w = item.h = Math.max(item.w, item.h); }
    }
    redraw(item);
  });
  function release(event) {
    if (event && gesture(event, "up")) return;
    var done = action;
    action = null;
    if (!done) return;
    if (done.kind === "pan") return;
    if (done.kind === "write") { editText(done.item, true); return; }
    if (done.kind === "erase") { if (done.removed) changed(); else { undo.pop(); render(); } return; }
    if (done.kind === "move") {
      if (done.moved) { loosen(selected); changed(); } else { undo.pop(); done.items.forEach(function (i) { if (nodes[i.id]) nodes[i.id].removeAttribute("transform"); }); }
      offer();
      return;
    }
    if (done.kind === "resize") { done.items.forEach(fitLabel); changed(); offer(); return; }
    if (done.kind === "marquee") { marks(); buttons(); offer(); return; }
    var item = done.item, box = boxOf(item);
    if (item.type !== "pen" && box.w < 3 && box.h < 3) {           // a click, not a drag: a default size
      if (item.points) item.points[1] = [item.points[0][0] + 160, item.points[0][1]];
      else { item.w = 160; item.h = 100; }
    }
    if (item.points && item.type !== "pen") {
      var end = item.points[1], target = Draw.topAt(board.items, end[0], end[1], item.from);
      if (target && target.id !== item.id) item.to = target.id;
      Draw.attach(item, find);
    }
    changed();
  }
  svg.addEventListener("pointerup", release);
  svg.addEventListener("pointercancel", release);
  // the shape whose inside is under the pointer (one with no fill is hit on its outline only)
  function shapeAt(event) {
    var p = toWorld(event.clientX, event.clientY);
    for (var i = board.items.length - 1; i >= 0; i--) {
      var it = board.items[i], dx = (p.x - it.x) / it.w - 0.5, dy = (p.y - it.y) / it.h - 0.5;
      if (it.type === "rect" ? Math.abs(dx) <= 0.5 && Math.abs(dy) <= 0.5 : it.type === "ellipse" && dx * dx + dy * dy <= 0.25) return it;
    }
    return null;
  }
  svg.addEventListener("dblclick", function (event) {
    var hit = itemAt(event) || shapeAt(event);
    if (hit && (hit.type === "note" || hit.type === "text" || isShape(hit))) { setTool("select"); select([hit.id]); asker.hide(); editText(hit); }
    else if (!hit && tool === "select") {
      var p = toWorld(event.clientX, event.clientY), item = { id: nextId(), type: "text", color: colourInput.value, width: 2, x: round(p.x), y: round(p.y - 16), w: 160, h: 34, text: "", size: 24 };
      board.items.push(item);
      render();
      editText(item, true);
    }
  });
  svg.addEventListener("wheel", function (event) {
    event.preventDefault();
    if (event.ctrlKey || event.metaKey) zoomAt(event.clientX, event.clientY, Math.exp(-event.deltaY * 0.0025));
    else { view.x -= event.deltaX; view.y -= event.deltaY; place(); }
    asker.hide();
  }, { passive: false });
  function zoomAt(clientX, clientY, factor) {
    var r = svg.getBoundingClientRect(), z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, view.z * factor));
    var cx = clientX - r.left, cy = clientY - r.top;
    view.x = cx - (cx - view.x) * z / view.z;
    view.y = cy - (cy - view.y) * z / view.z;
    view.z = z;
    place();
    marks();
  }
  function zoomCentre(factor) { var r = svg.getBoundingClientRect(); zoomAt(r.left + r.width / 2, r.top + r.height / 2, factor); }
  var fitted = null;
  // the first view by readable_view.js: the whole board when its text can be read so, else the text at a readable
  // size from the top-left; `whole` (the Fit button, Shift+1): every item in view, however small
  function fit(whole) {
    var r = svg.getBoundingClientRect();
    if (!board.items.length) { view = { x: r.width / 2 - 400, y: r.height / 2 - 250, z: 1 }; place(); return; }
    var b = union(board.items.map(boxOf)), Readable = root.CarlEgidReadableView;
    var text = Readable.mainText(board.items.map(function (i) {
      return { size: i.type === "text" || i.type === "note" || (isShape(i) && i.text) ? i.size || Draw.LABEL_SIZE : 0, chars: String(i.text || "").length };
    }));
    var made = Readable.view(b, { w: r.width, h: r.height }, { text: text, pad: 60, min: MIN_ZOOM, max: 2, limit: MAX_ZOOM, whole: whole });
    view = { z: made.z, x: made.x, y: made.y };
    fitted = { z: made.z, x: made.x, y: made.y, whole: whole };
    place();
    marks();
  }
  // a new size of the frame fits again a view nobody moved since its fit
  function resized() {
    if (fitted && view.z === fitted.z && view.x === fitted.x && view.y === fitted.y) fit(fitted.whole); else place();
  }
  function centre() { var r = svg.getBoundingClientRect(); return toWorld(r.left + r.width / 2, r.top + r.height / 2); }

  // ----- the clipboard, pictures, style and help (board_tools.js) ----------------------------------------------
  var tools = null;
  tools = root.CarlEgidBoardTools.attach({
    board: function () { return board; }, selected: function () { return selected.slice(); }, find: find,
    select: function (ids) { setTool("select"); select(ids); }, remember: remember, changed: changed, nextId: nextId,
    removeSelected: removeSelected, centre: centre, toWorld: toWorld, view: function () { return view; },
    stage: stage, svg: svg, colourInput: colourInput, style: style, t: t, say: function (text) { $(".office-status").textContent = text; },
    restyle: restyle
  });

  // ----- toolbar and keys --------------------------------------------------------------------------------------
  document.querySelectorAll("[data-act]").forEach(function (button) {
    if (button.tagName !== "BUTTON") return;
    button.addEventListener("click", function () {
      var act = button.getAttribute("data-act");
      if (act.indexOf("tool-") === 0) setTool(act.slice(5));
      else if (act === "save") control.save();
      else if (act === "undo") restore(undo, redo);
      else if (act === "redo") restore(redo, undo);
      else if (act === "delete") removeSelected();
      else if (act === "front") {
        remember();
        var picked = board.items.filter(function (i) { return selected.indexOf(i.id) >= 0; });
        board.items = board.items.filter(function (i) { return selected.indexOf(i.id) < 0; }).concat(picked);
        changed();
      } else if (act === "zoom-in" || act === "zoom-out") zoomCentre(act === "zoom-in" ? 1.25 : 0.8);
      else if (act === "zoom-reset") zoomCentre(1 / view.z);
      else if (act === "fit") fit(true);
    });
  });
  function restyle(apply) {
    var items = selected.map(find).filter(Boolean);
    if (!items.length) return;
    remember();
    items.forEach(apply);
    changed();
  }
  colourInput.addEventListener("change", function () { restyle(function (i) { if (i.type !== "image") i.color = colourInput.value; }); });
  widthInput.addEventListener("change", function () { restyle(function (i) { i.width = +widthInput.value; }); });
  var MOVES = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  document.addEventListener("keydown", function (event) {
    var tag = event.target.tagName, ctrl = event.ctrlKey || event.metaKey, key = String(event.key).toLowerCase();
    if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || event.target.isContentEditable) return;
    if (document.querySelector(".board-editor")) return;          // a text being written: no tool shortcut
    if (event.key === " ") { space = true; stage.classList.add("panning"); event.preventDefault(); return; }
    if (ctrl && key === "z") { event.preventDefault(); if (event.shiftKey) restore(redo, undo); else restore(undo, redo); return; }
    if (ctrl && key === "y") { event.preventDefault(); restore(redo, undo); return; }
    if (ctrl && key === "a") { event.preventDefault(); setTool("select"); select(board.items.map(function (i) { return i.id; })); return; }
    if (ctrl && key === "d") { event.preventDefault(); tools.duplicate(); return; }
    if (ctrl && (key === "=" || key === "+" || key === "-")) { event.preventDefault(); zoomCentre(key === "-" ? 0.8 : 1.25); return; }
    if (tools.keydown(event)) return;
    if (ctrl || event.altKey) return;
    if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); removeSelected(); return; }
    if (event.key === "Escape") { tools.close(); select([]); setTool("select"); return; }
    var one = selected.length === 1 && find(selected[0]);
    if (event.key === "Enter" && one && (isShape(one) || one.type === "note" || one.type === "text")) {
      event.preventDefault();
      asker.hide();
      editText(one);
      return;
    }
    if (MOVES[event.key] && selected.length) {
      event.preventDefault();
      var step = event.shiftKey ? 10 : 1;
      nudge(MOVES[event.key][0] * step, MOVES[event.key][1] * step);
      return;
    }
    if (event.shiftKey && event.code === "Digit1") { fit(true); return; }
    if (event.shiftKey && event.code === "Digit0") { zoomCentre(1 / view.z); return; }
    if (key === "+" || key === "=") { zoomCentre(1.25); return; }
    if (key === "-" || key === "_") { zoomCentre(0.8); return; }
    if (SHORTCUTS[key]) setTool(SHORTCUTS[key]);
  });
  document.addEventListener("keyup", function (event) { if (event.key === " ") { space = false; stage.classList.remove("panning"); } });
  root.addEventListener("resize", resized);

  setTool("select");
  render();
  fit();
  buttons();
})(window);
