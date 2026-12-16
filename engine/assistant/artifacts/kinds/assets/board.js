// The whiteboard kind, the editor: an endless canvas (wheel pans, Ctrl+wheel or the buttons zoom, Space+drag or the
// middle button pans), pen, rectangle, ellipse, line, arrow, sticky note, text, eraser, select / move / resize
// (a box around the selection with a corner handle; drag on empty space selects by area), colour and stroke width,
// undo / redo, zoom to fit, "Ask CarlEgid" over the selection, Save (Ctrl+S) as a new version. Texts go in as
// textContent only. Needs office.js first.
(function (root) {
  "use strict";
  var NS = "http://www.w3.org/2000/svg", Office = root.CarlEgidOffice, t = Office.t;
  var NOTE_COLOURS = ["#fde68a", "#fbcfe8", "#bfdbfe", "#bbf7d0", "#fed7aa", "#e9d5ff"];
  var SHORTCUTS = { v: "select", p: "pen", r: "rect", o: "ellipse", l: "line", a: "arrow", n: "note", t: "text", e: "eraser" };
  var MIN_ZOOM = 0.1, MAX_ZOOM = 6, MAX_UNDO = 100;
  var island = document.getElementById("carlegid-source");
  var board = JSON.parse((island && island.textContent) || "{}");
  board.items = Array.isArray(board.items) ? board.items : [];
  var stage = document.querySelector("main.board"), $ = function (q) { return document.querySelector(q); };
  var view = { x: 0, y: 0, z: 1 }, tool = "select", selected = [], undo = [], redo = [], action = null, space = false;
  var colourInput = $('[data-act="color"]'), widthInput = $('[data-act="width"]'), asker = Office.asker();
  var counter = board.items.length;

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

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }
  function find(id) { for (var i = 0; i < board.items.length; i++) if (board.items[i].id === id) return board.items[i]; return null; }
  function nextId() { counter += 1; return "i" + counter + "-" + Date.now().toString(36); }
  function toWorld(clientX, clientY) {
    var r = svg.getBoundingClientRect();
    return { x: (clientX - r.left - view.x) / view.z, y: (clientY - r.top - view.y) / view.z };
  }
  function boxOf(item) {
    if (item.points) {
      var xs = item.points.map(function (p) { return p[0]; }), ys = item.points.map(function (p) { return p[1]; });
      return { x: Math.min.apply(null, xs), y: Math.min.apply(null, ys), w: Math.max.apply(null, xs) - Math.min.apply(null, xs), h: Math.max.apply(null, ys) - Math.min.apply(null, ys) };
    }
    return { x: item.x, y: item.y, w: item.w, h: item.h };
  }

  // ----- drawing -----------------------------------------------------------------------------------------------
  function textNode(item, x, y, colour, onNote) {
    var text = el("text", { x: x, y: y + item.size, "font-size": item.size, fill: colour, "class": "board-text" + (onNote ? " on-note" : "") });
    String(item.text || "").split("\n").forEach(function (line, i) {
      var span = el("tspan", { x: x, dy: i ? "1.25em" : 0 });
      span.textContent = line || "​";
      text.appendChild(span);
    });
    return text;
  }
  function draw(item) {
    var g = el("g", { "data-id": item.id }), common = { stroke: item.color, "stroke-width": item.width, "stroke-linecap": "round", "stroke-linejoin": "round", fill: "none" };
    if (item.type === "pen") {
      var d = "M" + item.points.map(function (p) { return p[0] + " " + p[1]; }).join(" L");
      if (item.points.length === 1) d += " l0.01 0";
      g.appendChild(el("path", Object.assign({ d: d }, common)));
    } else if (item.type === "line" || item.type === "arrow") {
      var a = item.points[0], b = item.points[1];
      g.appendChild(el("line", Object.assign({ x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, common)));
      if (item.type === "arrow") {
        var angle = Math.atan2(b[1] - a[1], b[0] - a[0]), head = Math.max(10, item.width * 4);
        var w1 = [b[0] - head * Math.cos(angle + 0.45), b[1] - head * Math.sin(angle + 0.45)];
        var w2 = [b[0] - head * Math.cos(angle - 0.45), b[1] - head * Math.sin(angle - 0.45)];
        g.appendChild(el("path", Object.assign({ d: "M" + w1.join(" ") + " L" + b.join(" ") + " L" + w2.join(" ") }, common)));
      }
      g.appendChild(el("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], "class": "hit", "stroke-width": Math.max(14, item.width + 10) }));
    } else if (item.type === "rect") {
      g.appendChild(el("rect", Object.assign({ x: item.x, y: item.y, width: item.w, height: item.h, rx: 6 }, common, { fill: item.fill || "none" })));
    } else if (item.type === "ellipse") {
      g.appendChild(el("ellipse", Object.assign({ cx: item.x + item.w / 2, cy: item.y + item.h / 2, rx: item.w / 2, ry: item.h / 2 }, common, { fill: item.fill || "none" })));
    } else if (item.type === "note") {
      g.appendChild(el("rect", { x: item.x, y: item.y, width: item.w, height: item.h, rx: 4, fill: item.color, "class": "note-paper" }));
      g.appendChild(textNode(item, item.x + 14, item.y + 10, "#2a2520", true));
    } else {
      g.appendChild(el("rect", { x: item.x, y: item.y, width: item.w, height: item.h, fill: "transparent", "class": "hit-box" }));
      g.appendChild(textNode(item, item.x, item.y, item.color));
    }
    if ((item.type === "rect" || item.type === "ellipse") && (!item.fill || item.fill === "none")) g.firstChild.setAttribute("pointer-events", "visibleStroke");
    if (item.type === "pen") g.appendChild(el("path", { d: g.firstChild.getAttribute("d"), "class": "hit", "stroke-width": Math.max(12, item.width + 8) }));
    return g;
  }
  function render() {
    world.textContent = "";
    board.items.forEach(function (item) {
      var node = draw(item);
      world.appendChild(node);
      if (item.type === "text") fitText(item, node);
    });
    hint.hidden = board.items.length > 0;
    place();
    marks();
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
  function marks() {
    overlay.textContent = "";
    var items = selected.map(find).filter(Boolean);
    if (!items.length) return;
    var b = union(items.map(boxOf)), pad = 6 / view.z;
    overlay.appendChild(el("rect", { x: b.x - pad, y: b.y - pad, width: b.w + 2 * pad, height: b.h + 2 * pad, "class": "sel", "stroke-width": 1.5 / view.z }));
    var s = 10 / view.z;
    overlay.appendChild(el("rect", { x: b.x + b.w + pad - s / 2, y: b.y + b.h + pad - s / 2, width: s, height: s, "class": "handle", "data-handle": "1", "stroke-width": 1.5 / view.z }));
  }
  function union(boxes) {
    var x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    boxes.forEach(function (b) { x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); });
    return { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
  }

  // ----- changes -----------------------------------------------------------------------------------------------
  function remember() {
    undo.push(JSON.stringify(board.items));
    if (undo.length > MAX_UNDO) undo.shift();
    redo = [];
  }
  function changed() { control.changed(); render(); buttons(); }
  function restore(from, to) {
    if (!from.length) return;
    to.push(JSON.stringify(board.items));
    board.items = JSON.parse(from.pop());
    selected = selected.filter(find);
    changed();
  }
  function buttons() {
    $('[data-act="undo"]').disabled = !undo.length;
    $('[data-act="redo"]').disabled = !redo.length;
    $('[data-act="delete"]').disabled = !selected.length;
    $('[data-act="front"]').disabled = !selected.length;
  }
  function setTool(name) {
    tool = name;
    document.querySelectorAll('[data-act^="tool-"]').forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-act") === "tool-" + name ? "true" : "false"); });
    stage.setAttribute("data-tool", name);
    if (name !== "select") { selected = []; marks(); asker.hide(); }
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

  // ----- "Ask CarlEgid" ----------------------------------------------------------------------------------------
  function describe(item) {
    var b = boxOf(item), where = " (" + Math.round(b.x) + ", " + Math.round(b.y) + ")";
    if (item.type === "note" || item.type === "text") return item.type + where + ": " + item.text;
    return item.type + where + " " + Math.round(b.w) + "×" + Math.round(b.h) + " " + item.color;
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
  function editText(item, fresh) {
    var r = svg.getBoundingClientRect(), area = document.createElement("textarea"), pad = item.type === "note" ? 14 : 0;
    area.className = "board-editor" + (item.type === "note" ? " on-note" : "");
    area.value = item.text || "";
    area.style.left = (r.left + root.scrollX + view.x + (item.x + pad) * view.z) + "px";
    area.style.top = (r.top + root.scrollY + view.y + (item.y + (pad ? 10 : 0)) * view.z) + "px";
    area.style.width = Math.max(120, (item.w - 2 * pad) * view.z) + "px";
    area.style.height = Math.max(item.size * 1.6 * view.z, (item.h - (pad ? 20 : 0)) * view.z) + "px";
    area.style.fontSize = item.size * view.z + "px";
    area.style.color = item.type === "note" ? "#2a2520" : item.color;
    document.body.appendChild(area);
    area.focus();
    area.select();
    var before = JSON.stringify(fresh ? board.items.filter(function (i) { return i !== item; }) : board.items);
    function done() {
      area.remove();
      var text = area.value.slice(0, 5000);
      if (!text.trim() && (item.type === "text" || fresh)) {
        board.items = board.items.filter(function (i) { return i !== item; });
        selected = selected.filter(find);
      } else item.text = text;
      if (JSON.stringify(board.items) !== before) {
        undo.push(before);
        if (undo.length > MAX_UNDO) undo.shift();
        redo = [];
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
  svg.addEventListener("pointerdown", function (event) {
    if (event.button === 2) return;
    try { svg.setPointerCapture(event.pointerId); } catch (error) { /* a synthetic pointer */ }
    var p = toWorld(event.clientX, event.clientY), colour = colourInput.value, width = +widthInput.value;
    asker.hide();
    if (event.button === 1 || space) { action = { kind: "pan", sx: event.clientX, sy: event.clientY, vx: view.x, vy: view.y }; return; }
    if (tool === "select") {
      if (event.target.getAttribute("data-handle")) {
        var items = selected.map(find).filter(Boolean);
        remember();
        action = { kind: "resize", box: union(items.map(boxOf)), start: JSON.parse(JSON.stringify(items)), items: items, p: p };
        return;
      }
      var hit = itemAt(event);
      if (hit) {
        if (event.shiftKey) { select(selected.indexOf(hit.id) >= 0 ? selected.filter(function (i) { return i !== hit.id; }) : selected.concat(hit.id)); }
        else if (selected.indexOf(hit.id) < 0) select([hit.id]);
        remember();
        action = { kind: "move", p: p, start: JSON.parse(JSON.stringify(selected.map(find))), moved: false };
        return;
      }
      action = { kind: "marquee", p: p, add: event.shiftKey ? selected.slice() : [] };
      if (!event.shiftKey) select([]);
      return;
    }
    if (tool === "eraser") { remember(); action = { kind: "erase", removed: 0 }; erase(event); return; }
    var item = { id: nextId(), type: tool, color: colour, width: width };
    if (tool === "pen") item.points = [[round(p.x), round(p.y)]];
    else if (tool === "line" || tool === "arrow") item.points = [[round(p.x), round(p.y)], [round(p.x), round(p.y)]];
    else if (tool === "note" || tool === "text") {
      // placed now, written once the button is up: the press's own focus change would close an editor opened here
      Object.assign(item, { x: round(p.x), y: round(p.y), w: tool === "note" ? 200 : 160, h: tool === "note" ? 160 : 34, text: "", size: tool === "note" ? 18 : 24 });
      if (tool === "note") item.color = NOTE_COLOURS.indexOf(colour) >= 0 ? colour : NOTE_COLOURS[board.items.filter(function (i) { return i.type === "note"; }).length % NOTE_COLOURS.length];
      board.items.push(item);
      render();
      setTool("select");
      select([item.id]);
      action = { kind: "write", item: item };
      return;
    } else Object.assign(item, { x: round(p.x), y: round(p.y), w: 1, h: 1, fill: "none" });
    remember();
    board.items.push(item);
    action = { kind: "draw", item: item, p: p, node: null };
    render();
  });
  function round(v) { return Math.round(v * 10) / 10; }
  function erase(event) {
    var under = document.elementFromPoint(event.clientX, event.clientY), node = under && under.closest && under.closest("[data-id]");
    if (!node) return;
    var id = node.getAttribute("data-id");
    board.items = board.items.filter(function (i) { return i.id !== id; });
    action.removed += 1;
    render();
  }
  svg.addEventListener("pointermove", function (event) {
    if (!action) return;
    var p = toWorld(event.clientX, event.clientY);
    if (action.kind === "pan") { view.x = action.vx + event.clientX - action.sx; view.y = action.vy + event.clientY - action.sy; place(); return; }
    if (action.kind === "erase") { erase(event); return; }
    if (action.kind === "write") return;
    if (action.kind === "move") {
      var dx = p.x - action.p.x, dy = p.y - action.p.y;
      action.moved = action.moved || Math.abs(dx) + Math.abs(dy) > 0.5 / view.z;
      action.start.forEach(function (orig) {
        var item = find(orig.id);
        if (!item) return;
        if (orig.points) item.points = orig.points.map(function (q) { return [round(q[0] + dx), round(q[1] + dy)]; });
        else { item.x = round(orig.x + dx); item.y = round(orig.y + dy); }
      });
      render();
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
      });
      render();
      return;
    }
    if (action.kind === "marquee") {
      var x = Math.min(p.x, action.p.x), y = Math.min(p.y, action.p.y), w = Math.abs(p.x - action.p.x), h = Math.abs(p.y - action.p.y);
      selected = action.add.concat(board.items.filter(function (i) {
        var bx = boxOf(i);
        return bx.x >= x && bx.y >= y && bx.x + bx.w <= x + w && bx.y + bx.h <= y + h && action.add.indexOf(i.id) < 0;
      }).map(function (i) { return i.id; }));
      marks();
      overlay.appendChild(el("rect", { x: x, y: y, width: w, height: h, "class": "marquee", "stroke-width": 1 / view.z }));
      return;
    }
    var item = action.item;
    if (item.type === "pen") {
      var last = item.points[item.points.length - 1];
      if (Math.hypot(p.x - last[0], p.y - last[1]) * view.z >= 1.5 && item.points.length < 5000) item.points.push([round(p.x), round(p.y)]);
    } else if (item.points) item.points[1] = [round(p.x), round(p.y)];
    else {
      item.x = round(Math.min(p.x, action.p.x)); item.y = round(Math.min(p.y, action.p.y));
      item.w = round(Math.max(1, Math.abs(p.x - action.p.x))); item.h = round(Math.max(1, Math.abs(p.y - action.p.y)));
      if (event.shiftKey) { item.w = item.h = Math.max(item.w, item.h); }
    }
    var node = world.querySelector('[data-id="' + item.id + '"]');
    if (node) node.replaceWith(draw(item));
  });
  svg.addEventListener("pointerup", function () {
    var done = action;
    action = null;
    if (!done) return;
    if (done.kind === "pan") return;
    if (done.kind === "write") { editText(done.item, true); return; }
    if (done.kind === "erase") { if (done.removed) changed(); else undo.pop(); return; }
    if (done.kind === "move") { if (done.moved) changed(); else undo.pop(); offer(); return; }
    if (done.kind === "resize") { changed(); offer(); return; }
    if (done.kind === "marquee") { marks(); buttons(); offer(); return; }
    var item = done.item, box = boxOf(item);
    if (item.type !== "pen" && box.w < 3 && box.h < 3) {           // a click, not a drag: a default size
      if (item.points) item.points[1] = [item.points[0][0] + 160, item.points[0][1]];
      else { item.w = 160; item.h = 100; }
    }
    changed();
  });
  svg.addEventListener("dblclick", function (event) {
    var hit = itemAt(event);
    if (hit && (hit.type === "note" || hit.type === "text")) { select([hit.id]); asker.hide(); editText(hit); }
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
  function fit() {
    var r = svg.getBoundingClientRect();
    if (!board.items.length) { view = { x: r.width / 2 - 400, y: r.height / 2 - 250, z: 1 }; place(); return; }
    var b = union(board.items.map(boxOf)), pad = 60;
    var z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.min((r.width - 2 * pad) / (b.w || 1), (r.height - 2 * pad) / (b.h || 1), 2)));
    view = { z: z, x: r.width / 2 - (b.x + b.w / 2) * z, y: r.height / 2 - (b.y + b.h / 2) * z };
    place();
    marks();
  }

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
      } else if (act === "zoom-in" || act === "zoom-out") {
        var r = svg.getBoundingClientRect();
        zoomAt(r.left + r.width / 2, r.top + r.height / 2, act === "zoom-in" ? 1.25 : 0.8);
      } else if (act === "fit") fit();
    });
  });
  function restyle(apply) {
    var items = selected.map(find).filter(Boolean);
    if (!items.length) return;
    remember();
    items.forEach(apply);
    changed();
  }
  colourInput.addEventListener("change", function () { restyle(function (i) { i.color = colourInput.value; }); });
  widthInput.addEventListener("change", function () { restyle(function (i) { i.width = +widthInput.value; }); });
  document.addEventListener("keydown", function (event) {
    var tag = event.target.tagName, ctrl = event.ctrlKey || event.metaKey;
    if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || event.target.isContentEditable) return;
    if (document.querySelector(".board-editor")) return;          // a text being written: no tool shortcut
    if (event.key === " ") { space = true; stage.classList.add("panning"); event.preventDefault(); return; }
    if (ctrl && (event.key === "z" || event.key === "Z")) { event.preventDefault(); if (event.shiftKey) restore(redo, undo); else restore(undo, redo); return; }
    if (ctrl && (event.key === "y" || event.key === "Y")) { event.preventDefault(); restore(redo, undo); return; }
    if (ctrl && (event.key === "a" || event.key === "A")) { event.preventDefault(); setTool("select"); select(board.items.map(function (i) { return i.id; })); return; }
    if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); removeSelected(); return; }
    if (event.key === "Escape") { select([]); setTool("select"); return; }
    if (event.shiftKey && event.key === "!") { fit(); return; }
    if (!ctrl && !event.altKey && SHORTCUTS[event.key.toLowerCase()]) setTool(SHORTCUTS[event.key.toLowerCase()]);
  });
  document.addEventListener("keyup", function (event) { if (event.key === " ") { space = false; stage.classList.remove("panning"); } });
  root.addEventListener("resize", place);

  setTool("select");
  render();
  fit();
  buttons();
})(window);
