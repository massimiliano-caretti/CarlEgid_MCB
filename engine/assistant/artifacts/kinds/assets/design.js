// The design kind, editor: select (a click; Shift+click adds or removes; a drag on empty space selects by area; a
// shape of a group selects the group), drag (only the moved nodes shift until the drop), resize (corner handle, one
// element), edit text (double-click: two presses on the same text, found on pointerdown), add shapes and pictures
// (picked, pasted or dropped: picture_files.js), delete, colour, bring to front, nudge with the arrows, duplicate
// (Ctrl+D), group / ungroup (Ctrl+G / Ctrl+Shift+G), align and distribute (design_inspect.js), zoom and pan
// (design_view.js), undo / redo (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y and the toolbar's buttons; the last MAX_UNDO edits);
// token colours from the swatches (assets/design_tokens.js); Save (Ctrl+S) publishes a new version through
// assets/office.js (window.carlegid.publish; the unsaved dot, the newer-version notice), else downloads design.json.
// Every text goes in as textContent / attribute values.
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var COLOUR = /^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgba?\([\d\s.,%]+\)|var\(--[a-z0-9-]{1,20}\))$/;
  var island = document.getElementById("carlegid-source");
  var design = JSON.parse(island.textContent || "{}");
  design.shapes = design.shapes || [];
  var stage = document.querySelector(".stage");
  var svg = stage.querySelector("svg");
  var status = document.querySelector(".toolbar .status");
  var fillInput = document.querySelector('[data-prop="fill"]');
  var chosen = [], drag = null, counter = design.shapes.length, textBox = null, press = null, editAfterUp = null;
  var MAX_UNDO = 100, MAX_SHAPES = 2000, DOUBLE_MS = 500, DOUBLE_PX = 6, PLACED = 0.4;
  var undo = [], redo = [], last = JSON.stringify(design), merging = null, overlay = null;
  var t = window.CarlEgidOffice.t;
  var tokens = window.CarlEgidDesignTokens.attach(design, {
    selected: function () { return one(); },
    selection: function () { return shapes(); },
    changed: function (note) { changed(note); }
  });
  var editor = window.CarlEgidOffice.editor({
    files: function () { return { "design.json": JSON.stringify(tokens.saved(), null, 2) }; },
    label: t("Edited in the design"), status: status, dot: document.querySelector(".toolbar .office-dot")
  });
  var view = window.CarlEgidDesignView.attach(svg, design, { cancel: cancel, changed: function () { marks(); } });
  var inspect = window.CarlEgidDesignInspect.attach(design, {
    chosen: function () { return shapes(); }, changed: changed, say: say,
    nextGroup: function () { counter += 1; return "g" + counter + "-" + Date.now().toString(36); }
  }, t);

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }
  function find(id) { return design.shapes.filter(function (s) { return s.id === id; })[0] || null; }
  function shapes() { return design.shapes.filter(function (s) { return chosen.indexOf(s.id) >= 0; }); }
  function one() { var list = shapes(); return list.length === 1 ? list[0] : null; }
  function nodeOf(id) { return svg.querySelector('[data-id="' + CSS.escape(id) + '"]'); }
  function say(text) { status.textContent = text; }
  // a shape's group comes with it
  function members(id) {
    var s = find(id);
    if (!s) return [];
    return s.group ? design.shapes.filter(function (o) { return o.group === s.group; }).map(function (o) { return o.id; }) : [id];
  }
  function choose(ids) { chosen = ids.filter(function (id, i) { return ids.indexOf(id) === i && find(id); }); marks(); }

  function draw(s) {
    var common = { "data-id": s.id, stroke: s.stroke, "stroke-width": s.stroke_width };
    if (s.opacity !== undefined && s.opacity < 1) common.opacity = s.opacity;
    if (s.type === "rect") {
      return el("rect", Object.assign(common, { x: s.x, y: s.y, width: s.w, height: s.h, rx: s.radius || 0, fill: s.fill }));
    }
    if (s.type === "ellipse") {
      return el("ellipse", Object.assign(common, { cx: s.x + s.w / 2, cy: s.y + s.h / 2, rx: s.w / 2, ry: s.h / 2, fill: s.fill }));
    }
    if (s.type === "line") {
      return el("line", Object.assign(common, { x1: s.x, y1: s.y, x2: s.x + s.w, y2: s.y + s.h, "stroke-linecap": "round" }));
    }
    if (s.type === "image") {
      var picture = el("image", { "data-id": s.id, x: s.x, y: s.y, width: s.w, height: s.h, preserveAspectRatio: "none" });
      if (common.opacity !== undefined) picture.setAttribute("opacity", common.opacity);
      picture.setAttribute("href", window.CarlEgidAssets.shown(s.src));
      return picture;
    }
    var attrs = { "data-id": s.id, x: s.x, y: s.y + s.size, "font-size": s.size, "font-weight": s.weight, fill: s.color };
    if (common.opacity !== undefined) attrs.opacity = common.opacity;
    if (s.font) attrs["font-family"] = s.font;
    var text = el("text", attrs);
    String(s.text).split("\n").forEach(function (line, i) {
      var span = el("tspan", { x: s.x, dy: i ? "1.2em" : 0 });
      span.textContent = line;
      text.appendChild(span);
    });
    return text;
  }

  function render() {
    svg.textContent = "";
    svg.appendChild(el("rect", { "class": "canvas-bg", width: design.width, height: design.height, fill: design.background }));
    design.shapes.forEach(function (s) { svg.appendChild(draw(s)); });
    overlay = el("g", { "class": "overlay" });
    svg.appendChild(overlay);
    marks();
  }
  // the selection's outlines and handle (drawn again alone when only the selection changes: the shapes keep their nodes)
  function marks() {
    if (!overlay) return;
    overlay.textContent = "";
    overlay.removeAttribute("transform");
    var list = shapes(), unit = 1 / view.scale();
    list.forEach(function (s) {
      var node = nodeOf(s.id);
      if (s.type === "text" && node && node.getBBox) {
        var text = node.getBBox();
        s.w = Math.max(Math.round(text.width), 10);
        s.h = Math.max(Math.round(text.height), 10);
      }
    });
    if (list.length) {
      var boxes = list.map(inspect.box), all = inspect.units(list).length > 1 || list.length > 1;
      if (all) boxes.forEach(function (b) { overlay.appendChild(el("rect", { "class": "selection one", x: b.x, y: b.y, width: b.w, height: b.h })); });
      var x1 = Math.min.apply(null, boxes.map(function (b) { return b.x; })), y1 = Math.min.apply(null, boxes.map(function (b) { return b.y; }));
      var x2 = Math.max.apply(null, boxes.map(function (b) { return b.x + b.w; })), y2 = Math.max.apply(null, boxes.map(function (b) { return b.y + b.h; }));
      var pad = 4 * unit, size = 14 * unit;
      overlay.appendChild(el("rect", { "class": "selection", x: x1 - pad, y: y1 - pad, width: x2 - x1 + 2 * pad, height: y2 - y1 + 2 * pad }));
      if (list.length === 1) overlay.appendChild(el("rect", { "class": "handle", "data-handle": "resize", x: x2 - size / 2, y: y2 - size / 2, width: size, height: size, rx: 3 * unit }));
    }
    if (drag && drag.mode === "marquee" && drag.rect) {
      var r = drag.rect;
      overlay.appendChild(el("rect", { "class": "marquee", x: r.x, y: r.y, width: r.w, height: r.h }));
    }
    inspect.update();
    buttons();
  }

  function point(event) {
    var p = svg.createSVGPoint();
    p.x = event.clientX; p.y = event.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  }
  // every edit goes through changed(): the design as it was joins the undo list (a run of edits of one kind on one
  // selection, `merge`, within a second, is one step: the colour picker's input events, the arrows' nudges, a field)
  function changed(note, merge) {
    var now = JSON.stringify(design), at = Date.now();
    if (now !== last) {
      var same = merge && merging && merging.key === merge && at - merging.at < 1000;
      if (!same) { undo.push(last); if (undo.length > MAX_UNDO) undo.shift(); }
      redo = [];
      last = now;
      merging = merge ? { key: merge, at: at } : null;
      editor.changed();
    }
    if (note) say(note);
    render();
  }
  function restore(from, to) {
    if (textBox) textBox.blur();                  // a text being edited is an edit first
    if (!from.length) return;
    to.push(last);
    var state = JSON.parse(from.pop());
    Object.keys(design).forEach(function (key) { delete design[key]; });
    Object.assign(design, state);
    last = JSON.stringify(design);
    merging = null;
    chosen = chosen.filter(find);
    tokens.refresh();
    editor.changed();
    render();
  }
  function buttons() {
    var back = document.querySelector('[data-tool="undo"]'), again = document.querySelector('[data-tool="redo"]');
    if (back) back.disabled = !undo.length;
    if (again) again.disabled = !redo.length;
  }
  function cancel() {                                // a second finger: the first one's drag is undone
    if (!drag) return;
    if (drag.mode === "move" || drag.mode === "resize") {
      var state = JSON.parse(last);
      design.shapes = state.shapes;
    }
    drag = null;
    render();
  }

  // ----- pointer -------------------------------------------------------------------------------------------------
  svg.addEventListener("pointerdown", function (event) {
    if (event.button !== 0) return;
    var target = event.target, at = point(event);
    if (target.getAttribute("data-handle") === "resize" && one()) {
      var s = one();
      drag = { mode: "resize", shape: s, from: at, w: s.w, h: s.h, size: s.size };
    } else {
      var owner = target.closest("[data-id]"), id = owner ? owner.getAttribute("data-id") : null, now = Date.now();
      var twice = id && press && press.id === id && now - press.at < DOUBLE_MS &&
        Math.hypot(event.clientX - press.x, event.clientY - press.y) < DOUBLE_PX;
      press = twice ? null : { id: id, at: now, x: event.clientX, y: event.clientY };
      var picked = id && find(id);
      if (twice && picked && picked.type === "text") { editAfterUp = id; return; }   // opened on pointerup: focus stays
      if (!picked) {                                 // empty space: a selection by area
        drag = { mode: "marquee", from: at, add: event.shiftKey ? chosen.slice() : [] };
        if (!event.shiftKey) choose([]);
      } else {
        var group = members(id);
        if (event.shiftKey) {
          var inside = chosen.indexOf(id) >= 0;
          choose(inside ? chosen.filter(function (c) { return group.indexOf(c) < 0; }) : chosen.concat(group));
          if (inside) return;
        } else if (chosen.indexOf(id) < 0) choose(group);
        var moving = shapes();
        drag = { mode: "move", from: at, shapes: moving, start: moving.map(function (m) { return { x: m.x, y: m.y }; }),
                 nodes: moving.map(function (m) { return nodeOf(m.id); }) };
        if (picked.fill && /^#[0-9a-fA-F]{6}$/.test(picked.fill)) fillInput.value = picked.fill;
      }
    }
    if (drag) svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove", function (event) {
    if (!drag || view.busy()) return;
    var at = point(event), dx = at.x - drag.from.x, dy = at.y - drag.from.y;
    if (drag.mode === "marquee") {
      var r = { x: Math.min(at.x, drag.from.x), y: Math.min(at.y, drag.from.y), w: Math.abs(dx), h: Math.abs(dy) };
      drag.rect = r;
      chosen = drag.add.concat(design.shapes.filter(function (s) {
        var b = inspect.box(s);
        return b.x >= r.x && b.y >= r.y && b.x + b.w <= r.x + r.w && b.y + b.h <= r.y + r.h && drag.add.indexOf(s.id) < 0;
      }).map(function (s) { return s.id; }));
      chosen = chosen.reduce(function (all, id) { return all.concat(members(id)); }, []).filter(function (id, i, all) { return all.indexOf(id) === i; });
      marks();
      return;
    }
    if (drag.mode === "move") {                      // the model follows; the nodes only shift until the drop
      dx = Math.round(dx); dy = Math.round(dy);
      var shift = "translate(" + dx + " " + dy + ")";
      drag.shapes.forEach(function (s, i) {
        s.x = drag.start[i].x + dx; s.y = drag.start[i].y + dy;
        if (drag.nodes[i]) drag.nodes[i].setAttribute("transform", shift);
      });
      if (overlay) overlay.setAttribute("transform", shift);
      drag.moved = drag.moved || dx !== 0 || dy !== 0;
      return;
    }
    var s = drag.shape;
    if (s.type === "text") { s.size = Math.max(4, Math.round(drag.size * Math.max(0.1, (drag.h + dy) / drag.h))); }
    else {
      s.w = Math.round(s.type === "line" ? drag.w + dx : Math.max(4, drag.w + dx));
      s.h = Math.round(s.type === "line" ? drag.h + dy : Math.max(4, drag.h + dy));
    }
    drag.moved = true;
    var node = nodeOf(s.id);
    if (node) node.replaceWith(draw(s));
    marks();
  });
  svg.addEventListener("pointerup", function () {
    var done = drag;
    drag = null;
    if (done && done.mode === "marquee") marks();
    else if (done && done.moved) changed();
    else if (done && done.mode === "move" && overlay) overlay.removeAttribute("transform");
    if (editAfterUp) { var id = editAfterUp; editAfterUp = null; editText(find(id)); }
  });
  svg.addEventListener("dblclick", function (event) {         // a double-click the presses did not catch
    var owner = event.target.closest("[data-id]");
    if (!textBox && owner) editText(find(owner.getAttribute("data-id")));
  });

  function editText(s) {
    if (!s || s.type !== "text" || textBox) return;
    chosen = [s.id];
    render();
    var node = nodeOf(s.id);
    var box = node.getBoundingClientRect(), area = stage.getBoundingClientRect();
    var field = textBox = document.createElement("textarea");
    field.className = "text-editor";
    field.value = s.text;
    field.setAttribute("aria-label", t("Text"));
    field.style.left = (box.left - area.left + stage.scrollLeft) + "px";
    field.style.top = (box.top - area.top + stage.scrollTop) + "px";
    stage.appendChild(field);
    field.focus();
    field.select();
    field.addEventListener("blur", function () {
      textBox = null;
      s.text = field.value.slice(0, 5000);
      field.remove();
      changed();
    });
    field.addEventListener("keydown", function (e) {
      if (e.key === "Escape" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) { e.preventDefault(); field.blur(); }
      e.stopPropagation();
    });
  }

  function nextId() { counter += 1; return "s" + counter + "-" + Date.now().toString(36); }
  function add(type) {
    var id = nextId();
    var cx = design.width / 2, cy = design.height / 2, fill = COLOUR.test(fillInput.value) ? fillInput.value : "#2a78d6";
    var shape = { id: id, type: type, x: Math.round(cx - 80), y: Math.round(cy - 50), w: 160, h: 100, stroke: "none", stroke_width: 2 };
    if (type === "rect" || type === "ellipse") { shape.fill = fill; shape.radius = type === "rect" ? 8 : 0; }
    if (type === "line") { shape.stroke = fill; shape.h = 0; shape.stroke_width = 4; }
    if (type === "text") { shape.text = "Text"; shape.size = 32; shape.color = "#0b0b0b"; shape.weight = "normal"; shape.h = 40; }
    design.shapes.push(shape);
    chosen = [id];
    changed(t("Added {type}", { type: t({ rect: "Rectangle", ellipse: "Ellipse", line: "Line", text: "Text" }[type]) }));
  }
  // a picture (picked, pasted or dropped) placed at `at` (the canvas's centre by default), at most PLACED of it wide
  function addPicture(file, at) {
    if (design.shapes.length >= MAX_SHAPES) return;
    window.CarlEgidPictures.read(file, t).then(function (picture) {
      var scale = Math.min(1, design.width * PLACED / picture.width, design.height * PLACED / picture.height);
      var w = Math.max(4, Math.round(picture.width * scale)), h = Math.max(4, Math.round(picture.height * scale));
      var centre = at || { x: design.width / 2, y: design.height / 2 }, id = nextId();
      design.shapes.push({ id: id, type: "image", x: Math.round(centre.x - w / 2), y: Math.round(centre.y - h / 2), w: w, h: h,
                           stroke: "none", stroke_width: 0, src: picture.src });
      chosen = [id];
      changed(t("Added {type}", { type: t("Picture") }));
    }).catch(function (error) { say((error && error.message) || t("Not an image")); });
  }
  var picker = document.querySelector(".design-file");
  picker.addEventListener("change", function () {
    var file = picker.files && picker.files[0];
    picker.value = "";
    if (file) addPicture(file);
  });
  stage.addEventListener("dragover", function (event) {
    if (!event.dataTransfer || Array.prototype.indexOf.call(event.dataTransfer.types || [], "Files") < 0) return;
    event.preventDefault();
    stage.classList.add("dropping");
  });
  stage.addEventListener("dragleave", function () { stage.classList.remove("dropping"); });
  stage.addEventListener("drop", function (event) {
    stage.classList.remove("dropping");
    var file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (!file) return;
    event.preventDefault();
    addPicture(file, point(event));
  });
  document.addEventListener("paste", function (event) {
    var tag = event.target && event.target.tagName, data = event.clipboardData;
    if (tag === "TEXTAREA" || tag === "INPUT" || !data) return;
    var file = Array.prototype.filter.call(data.files || [], function (f) { return window.CarlEgidPictures.TYPES.test(f.type); })[0];
    if (file) { event.preventDefault(); addPicture(file); }
  });
  function duplicate() {
    var list = shapes(), groups = {};
    if (!list.length || design.shapes.length + list.length > MAX_SHAPES) return;
    var copies = list.map(function (s) {
      var copy = JSON.parse(JSON.stringify(s));
      copy.id = nextId();
      copy.x += 20; copy.y += 20;
      if (s.group) copy.group = groups[s.group] = groups[s.group] || "g" + copy.id;
      return copy;
    });
    copies.forEach(function (c) { design.shapes.push(c); });
    chosen = copies.map(function (c) { return c.id; });
    changed();
  }
  function remove() {
    var list = shapes();
    if (!list.length) return;
    design.shapes = design.shapes.filter(function (s) { return chosen.indexOf(s.id) < 0; });
    chosen = [];
    changed();
  }
  function front() {
    var list = shapes();
    if (!list.length) return;
    design.shapes = design.shapes.filter(function (s) { return chosen.indexOf(s.id) < 0; }).concat(list);
    changed();
  }

  document.querySelector(".toolbar").addEventListener("click", function (event) {
    var button = event.target.closest("[data-tool]");
    if (!button) return;
    var tool = button.getAttribute("data-tool");
    if (tool === "save") editor.save();
    else if (tool === "undo") restore(undo, redo);
    else if (tool === "redo") restore(redo, undo);
    else if (tool === "delete") remove();
    else if (tool === "front") front();
    else if (tool === "image") picker.click();
    else if (tool === "zoom-in") view.zoom(1.25);
    else if (tool === "zoom-out") view.zoom(0.8);
    else if (tool === "zoom-reset") view.reset();
    else if (tool === "fit") view.fit(true);
    else if (tool === "rect" || tool === "ellipse" || tool === "line" || tool === "text") add(tool);
  });
  fillInput.addEventListener("input", function () {
    var list = shapes();
    if (!list.length || !COLOUR.test(fillInput.value)) return;
    list.forEach(function (s) {
      if (s.type === "image") return;
      var field = s.type === "text" ? "color" : s.type === "line" ? "stroke" : "fill";
      s[field] = fillInput.value;
      if (s.refs) delete s.refs[field];             // a colour of its own: no longer the token's
    });
    changed("", "fill:" + chosen.join(","));
  });
  var MOVES = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  document.addEventListener("keydown", function (event) {
    var key = String(event.key).toLowerCase(), ctrl = (event.ctrlKey || event.metaKey) && !event.altKey;
    var tag = event.target.tagName;
    if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
    if (ctrl && (key === "z" || key === "y")) {
      event.preventDefault();
      if (key === "y" || event.shiftKey) restore(redo, undo); else restore(undo, redo);
      return;
    }
    if (ctrl && key === "g") { event.preventDefault(); if (event.shiftKey) inspect.ungroup(); else inspect.group(); return; }
    if (ctrl && key === "a") { event.preventDefault(); choose(design.shapes.map(function (s) { return s.id; })); return; }
    if (ctrl && key === "d") { event.preventDefault(); duplicate(); return; }
    if (ctrl) return;
    if (!event.altKey && (key === "+" || key === "=")) { view.zoom(1.25); return; }
    if (!event.altKey && (key === "-" || key === "_")) { view.zoom(0.8); return; }
    if (!event.altKey && event.code === "Digit0") { if (event.shiftKey) view.reset(); else view.fit(true); return; }
    if (!event.altKey && event.shiftKey && event.code === "Digit1") { view.fit(true); return; }
    if (event.key === "Escape") { choose([]); return; }
    var list = shapes();
    if (!list.length) return;
    var step = event.shiftKey ? 10 : 1;
    if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); remove(); return; }
    if (!MOVES[event.key]) return;
    event.preventDefault();
    list.forEach(function (s) { s.x += MOVES[event.key][0] * step; s.y += MOVES[event.key][1] * step; });
    changed("", "nudge:" + chosen.join(","));
  });
  render();
  view.fit();
})();
