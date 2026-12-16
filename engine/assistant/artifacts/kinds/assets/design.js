// The design kind, editor: select, drag, resize (corner handle), edit text (double-click: two presses on the same
// text, found on pointerdown, since a press that selects redraws the canvas), add, delete, colour, bring to front,
// nudge with the arrows, undo / redo (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y and the toolbar's buttons; the last MAX_UNDO
// edits); token colours from the swatches (assets/design_tokens.js); Save (Ctrl+S) publishes a new version through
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
  var selected = null, drag = null, counter = design.shapes.length, textBox = null, press = null, editAfterUp = null;
  var MAX_UNDO = 100, DOUBLE_MS = 500, DOUBLE_PX = 6;
  var undo = [], redo = [], last = JSON.stringify(design), merging = null;
  var t = window.CarlEgidOffice.t;
  var tokens = window.CarlEgidDesignTokens.attach(design, {
    selected: function () { return selected && find(selected); },
    changed: function (note) { changed(note); }
  });
  var editor = window.CarlEgidOffice.editor({
    files: function () { return { "design.json": JSON.stringify(tokens.saved(), null, 2) }; },
    label: t("Edited in the design"), status: status, dot: document.querySelector(".toolbar .office-dot")
  });

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }
  function find(id) { return design.shapes.filter(function (s) { return s.id === id; })[0] || null; }
  function bounds(s) {
    return { x: Math.min(s.x, s.x + s.w), y: Math.min(s.y, s.y + s.h), w: Math.abs(s.w), h: Math.abs(s.h) };
  }
  function say(text) { status.textContent = text; }

  function draw(s) {
    var common = { "data-id": s.id, stroke: s.stroke, "stroke-width": s.stroke_width };
    if (s.type === "rect") {
      return el("rect", Object.assign(common, { x: s.x, y: s.y, width: s.w, height: s.h, rx: s.radius || 0, fill: s.fill }));
    }
    if (s.type === "ellipse") {
      return el("ellipse", Object.assign(common, { cx: s.x + s.w / 2, cy: s.y + s.h / 2, rx: s.w / 2, ry: s.h / 2, fill: s.fill }));
    }
    if (s.type === "line") {
      return el("line", Object.assign(common, { x1: s.x, y1: s.y, x2: s.x + s.w, y2: s.y + s.h, "stroke-linecap": "round" }));
    }
    var attrs = { "data-id": s.id, x: s.x, y: s.y + s.size, "font-size": s.size, "font-weight": s.weight, fill: s.color };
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
    svg.setAttribute("viewBox", "0 0 " + design.width + " " + design.height);
    svg.appendChild(el("rect", { "class": "canvas-bg", width: design.width, height: design.height, fill: design.background }));
    design.shapes.forEach(function (s) { svg.appendChild(draw(s)); });
    var s = selected && find(selected);
    if (!s) return;
    var node = svg.querySelector('[data-id="' + CSS.escape(s.id) + '"]');
    if (s.type === "text" && node && node.getBBox) {
      var text = node.getBBox();
      s.w = Math.max(Math.round(text.width), 10);
      s.h = Math.max(Math.round(text.height), 10);
    }
    var b = bounds(s);
    svg.appendChild(el("rect", { "class": "selection", x: b.x - 4, y: b.y - 4, width: b.w + 8, height: b.h + 8 }));
    svg.appendChild(el("rect", { "class": "handle", "data-handle": "resize", x: b.x + b.w - 7, y: b.y + b.h - 7, width: 14, height: 14, rx: 3 }));
  }

  function point(event) {
    var p = svg.createSVGPoint();
    p.x = event.clientX; p.y = event.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  }
  // every edit goes through changed(): the design as it was joins the undo list (a run of edits of one kind on one
  // shape, `merge`, within a second, is one step: the colour picker's input events, the arrows' nudges)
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
    buttons();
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
    if (selected && !find(selected)) selected = null;
    tokens.refresh();
    editor.changed();
    render();
    buttons();
  }
  function buttons() {
    var back = document.querySelector('[data-tool="undo"]'), again = document.querySelector('[data-tool="redo"]');
    if (back) back.disabled = !undo.length;
    if (again) again.disabled = !redo.length;
  }

  svg.addEventListener("pointerdown", function (event) {
    var target = event.target;
    var at = point(event);
    if (target.getAttribute("data-handle") === "resize" && selected) {
      var s = find(selected);
      drag = { mode: "resize", shape: s, from: at, w: s.w, h: s.h, size: s.size };
    } else {
      var owner = target.closest("[data-id]"), id = owner ? owner.getAttribute("data-id") : null, now = Date.now();
      var twice = id && press && press.id === id && now - press.at < DOUBLE_MS &&
        Math.hypot(event.clientX - press.x, event.clientY - press.y) < DOUBLE_PX;
      press = twice ? null : { id: id, at: now, x: event.clientX, y: event.clientY };
      var picked = id && find(id);
      if (twice && picked && picked.type === "text") { editAfterUp = id; return; }   // opened on pointerup: focus stays
      if (id !== selected) { selected = id; render(); }      // the same shape keeps its nodes (a dblclick reaches it)
      if (picked) {
        drag = { mode: "move", shape: picked, from: at, x: picked.x, y: picked.y };
        if (picked.fill && /^#[0-9a-fA-F]{6}$/.test(picked.fill)) fillInput.value = picked.fill;
      }
    }
    if (drag) svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove", function (event) {
    if (!drag) return;
    var at = point(event), dx = at.x - drag.from.x, dy = at.y - drag.from.y, s = drag.shape;
    if (drag.mode === "move") { s.x = Math.round(drag.x + dx); s.y = Math.round(drag.y + dy); }
    else if (s.type === "text") { s.size = Math.max(4, Math.round(drag.size * Math.max(0.1, (drag.h + dy) / drag.h))); }
    else {
      s.w = Math.round(s.type === "line" ? drag.w + dx : Math.max(4, drag.w + dx));
      s.h = Math.round(s.type === "line" ? drag.h + dy : Math.max(4, drag.h + dy));
    }
    drag.moved = true;
    render();
  });
  svg.addEventListener("pointerup", function () {
    if (drag && drag.moved) changed();
    drag = null;
    if (editAfterUp) { var id = editAfterUp; editAfterUp = null; editText(find(id)); }
  });
  svg.addEventListener("dblclick", function (event) {         // a double-click the presses did not catch
    var owner = event.target.closest("[data-id]");
    if (!textBox && owner) editText(find(owner.getAttribute("data-id")));
  });

  function editText(s) {
    if (!s || s.type !== "text" || textBox) return;
    selected = s.id;
    render();
    var node = svg.querySelector('[data-id="' + CSS.escape(s.id) + '"]');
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

  function add(type) {
    counter += 1;
    var id = "s" + counter + "-" + Date.now().toString(36);
    var cx = design.width / 2, cy = design.height / 2, fill = COLOUR.test(fillInput.value) ? fillInput.value : "#2a78d6";
    var shape = { id: id, type: type, x: Math.round(cx - 80), y: Math.round(cy - 50), w: 160, h: 100, stroke: "none", stroke_width: 2 };
    if (type === "rect" || type === "ellipse") { shape.fill = fill; shape.radius = type === "rect" ? 8 : 0; }
    if (type === "line") { shape.stroke = fill; shape.h = 0; shape.stroke_width = 4; }
    if (type === "text") { shape.text = "Text"; shape.size = 32; shape.color = "#0b0b0b"; shape.weight = "normal"; shape.h = 40; }
    design.shapes.push(shape);
    selected = id;
    changed(t("Added {type}", { type: t({ rect: "Rectangle", ellipse: "Ellipse", line: "Line", text: "Text" }[type]) }));
  }

  document.querySelector(".toolbar").addEventListener("click", function (event) {
    var button = event.target.closest("[data-tool]");
    if (!button) return;
    var tool = button.getAttribute("data-tool"), s = selected && find(selected);
    if (tool === "save") editor.save();
    else if (tool === "undo") restore(undo, redo);
    else if (tool === "redo") restore(redo, undo);
    else if (tool === "delete" && s) { design.shapes.splice(design.shapes.indexOf(s), 1); selected = null; changed(); }
    else if (tool === "front" && s) { design.shapes.splice(design.shapes.indexOf(s), 1); design.shapes.push(s); changed(); }
    else if (tool === "rect" || tool === "ellipse" || tool === "line" || tool === "text") add(tool);
  });
  fillInput.addEventListener("input", function () {
    var s = selected && find(selected);
    if (!s || !COLOUR.test(fillInput.value)) return;
    var field = s.type === "text" ? "color" : s.type === "line" ? "stroke" : "fill";
    s[field] = fillInput.value;
    if (s.refs) delete s.refs[field];             // a colour of its own: no longer the token's
    changed("", "fill:" + s.id);
  });
  document.addEventListener("keydown", function (event) {
    var s = selected && find(selected), key = String(event.key).toLowerCase();
    if (event.target.tagName === "TEXTAREA" || event.target.tagName === "INPUT") return;
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (key === "z" || key === "y")) {
      event.preventDefault();
      if (key === "y" || event.shiftKey) restore(redo, undo); else restore(undo, redo);
      return;
    }
    if (!s) return;
    var step = event.shiftKey ? 10 : 1, moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (event.key === "Delete" || event.key === "Backspace") { design.shapes.splice(design.shapes.indexOf(s), 1); selected = null; }
    else if (moves[event.key]) { s.x += moves[event.key][0]; s.y += moves[event.key][1]; }
    else if (event.key === "Escape") { selected = null; render(); return; }
    else return;
    event.preventDefault();
    changed("", moves[event.key] ? "nudge:" + s.id : "");
  });
  render();
  buttons();
})();
