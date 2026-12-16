// The concept map's page (kinds/conceptmap.py). The kind drew the whole map as SVG; this script lays it out again
// (assets/conceptmap_layout.js) when a branch is folded or the layout changes, with a short animation (none with
// reduced motion), and moves the view: drag or arrows to move, wheel / pinch / + - to zoom, 0 to fit. The ideas are a
// tree for screen readers: one of them is in the tab order, the arrows go through the others (down / up: next /
// previous, right: open or go in, left: close or go out, Home / End), Enter or Space folds a branch.
// Text goes in with textContent only. window.CarlEgidMap is the map's API for the page's other scripts: the search
// and image export (assets/conceptmap_tools.js) and the owner's editor (assets/conceptmap_edit.js), which may take
// over a click or a press on an idea (hooks.click / hooks.press return true).
(function () {
  "use strict";
  var kit = window.CarlEgidKit, layoutOf = window.CarlEgidMapLayout && window.CarlEgidMapLayout.layout;
  var shell = document.querySelector(".cm"), island = document.getElementById("cm-data");
  if (!kit || !layoutOf || !shell || !island) return;
  var data;
  try { data = JSON.parse(island.textContent || "{}"); } catch (error) { return; }
  if (!data || !data.root) return;
  var NS = "http://www.w3.org/2000/svg", PALETTE = 8, MIN_K = 0.08, MAX_K = 4, READABLE = 0.6, NARROW = 560;
  var stage = shell.querySelector(".cm-stage"), svg = stage.querySelector("svg"), live = shell.querySelector(".cm-live");
  var tools = shell.querySelector(".cm-tools");
  // a map left to the kind's choice reads better as a tree on a phone
  var mode = data.auto && stage.clientWidth && stage.clientWidth < NARROW ? "tree" : data.mode === "radial" ? "radial" : "tree";
  var folded = {}, placed = null, active = "0", touched = false, ready = false, whole = false;
  var view = { x: 0, y: 0, k: 1 };
  var nodes = {}, edges = {}, byId = {}, order = [];
  var hooks = {}, after = [];

  svg.textContent = "";
  svg.removeAttribute("viewBox");
  svg.setAttribute("role", "presentation");
  var viewport = el("g", { "class": "cm-view" });
  var edgeLayer = el("g", { "class": "cm-edges", "aria-hidden": "true" });
  var nodeLayer = el("g", { "class": "cm-nodes", role: "tree", "aria-label": data.title || kit.t("Concept map") });
  viewport.appendChild(edgeLayer);
  viewport.appendChild(nodeLayer);
  svg.appendChild(viewport);
  tools.hidden = false;
  shell.classList.add("cm-js");

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    return node;
  }
  function source(id) {
    var node = data.root;
    id.split(".").slice(1).forEach(function (index) { node = node.children[Number(index)]; });
    return node;
  }
  function branchClass(item) { return item.depth === 0 ? "cm-root" : "cm-b" + (item.branch % PALETTE + 1); }
  // an idea's own colour (1..8), else its parent's, else its top branch's: {id: palette index} (conceptmap_text.tints)
  function tints() {
    var found = {};
    function walk(node, id, inherited) {
      var index = node.colour ? node.colour - 1 : inherited;
      found[id] = index;
      node.children.forEach(function (child, position) { walk(child, id + "." + position, index); });
    }
    data.root.children.forEach(function (child, position) { walk(child, "0." + position, position % PALETTE); });
    return found;
  }
  function moveTo(node, x, y) {
    node.style.transform = "translate(" + x + "px," + y + "px)";
    node.setAttribute("transform", "translate(" + x + " " + y + ")");
  }

  function drawNode(item) {
    var group = nodes[item.id];
    var fresh = !group;
    if (fresh) {
      group = nodes[item.id] = el("g", { role: "treeitem", tabindex: "-1" });
      group.dataset.id = item.id;
      group.appendChild(el("rect", {}));
      group.appendChild(el("text", { "text-anchor": "middle", "dominant-baseline": "central" }));
      nodeLayer.appendChild(group);
    }
    group.setAttribute("class", "cm-n " + branchClass(item) + " cm-d" + Math.min(item.depth, 3)
      + (item.kids ? " cm-has" : "") + (fresh && ready ? " cm-new" : ""));
    group.setAttribute("aria-level", String(item.depth + 1));
    if (item.kids) group.setAttribute("aria-expanded", String(!item.hidden));
    else group.removeAttribute("aria-expanded");
    group.setAttribute("aria-label", source(item.id).text + (item.hidden ? " (" + kit.t("{n} hidden", { n: item.hidden }) + ")" : ""));
    var rect = group.firstChild, text = rect.nextSibling;
    var radius = Math.min(item.h / 2, item.depth ? 14 : 22);
    [["x", -item.w / 2], ["y", -item.h / 2], ["width", item.w], ["height", item.h], ["rx", radius]].forEach(function (pair) {
      rect.setAttribute(pair[0], String(Math.round(pair[1] * 10) / 10));
    });
    var lineH = item.depth === 0 ? 24 : 19;
    var top = -item.lines.length * lineH / 2;
    text.textContent = "";
    item.lines.forEach(function (line, index) {
      var tspan = el("tspan", { x: "0", y: String(Math.round((top + (index + 0.5) * lineH) * 10) / 10) });
      tspan.textContent = line;
      text.appendChild(tspan);
    });
    var badge = group.querySelector(".cm-badge");
    if (item.hidden) {
      if (!badge) {
        badge = el("g", { "class": "cm-badge", "aria-hidden": "true" });
        badge.appendChild(el("circle", { r: "11" }));
        badge.appendChild(el("text", { "text-anchor": "middle", "dominant-baseline": "central" }));
        group.appendChild(badge);
      }
      var outward = mode === "tree" || item.depth === 0 || item.x >= 0 ? 1 : -1;
      badge.setAttribute("transform", "translate(" + (outward * (item.w / 2 + 4)) + " 0)");
      badge.lastChild.textContent = "+" + item.hidden;
    } else if (badge) badge.remove();
    moveTo(group, item.x, item.y);
  }

  function drawEdge(edge) {
    var path = edges[edge.to];
    if (!path) {
      path = edges[edge.to] = el("path", {});
      edgeLayer.appendChild(path);
    }
    path.setAttribute("class", "cm-e cm-b" + (edge.branch % PALETTE + 1) + (ready ? " cm-new" : ""));
    path.setAttribute("stroke-width", edge.depth === 1 ? "3.2" : edge.depth === 2 ? "2.2" : "1.5");
    path.setAttribute("d", edge.d);
    path.style.d = "path('" + edge.d + "')";
  }

  function draw() {
    placed = layoutOf(data.root, mode, folded);
    var tint = tints();
    placed.nodes.forEach(function (item) { if (item.id in tint) item.branch = tint[item.id]; });
    placed.edges.forEach(function (edge) { if (edge.to in tint) edge.branch = tint[edge.to]; });
    var seen = {};
    byId = {};
    order = placed.nodes.map(function (item) { byId[item.id] = item; seen[item.id] = true; drawNode(item); return item.id; });
    placed.edges.forEach(drawEdge);
    Object.keys(nodes).forEach(function (id) { if (!seen[id]) { nodes[id].remove(); delete nodes[id]; } });
    Object.keys(edges).forEach(function (id) { if (!seen[id]) { edges[id].remove(); delete edges[id]; } });
    var siblings = {};
    placed.nodes.forEach(function (item) { (siblings[item.parent] = siblings[item.parent] || []).push(item.id); });
    placed.nodes.forEach(function (item) {
      var list = siblings[item.parent];
      nodes[item.id].setAttribute("aria-setsize", String(list.length));
      nodes[item.id].setAttribute("aria-posinset", String(list.indexOf(item.id) + 1));
    });
    if (!byId[active]) active = "0";
    roving();
    shell.dataset.mode = mode;
    shell.querySelectorAll(".cm-mode").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
    });
    if (!touched) fit(false, whole);
    after.forEach(function (run) { run(); });
    requestAnimationFrame(function () {
      shell.querySelectorAll(".cm-new").forEach(function (node) { node.classList.remove("cm-new"); });
    });
  }

  function roving() {
    Object.keys(nodes).forEach(function (id) { nodes[id].setAttribute("tabindex", id === active ? "0" : "-1"); });
  }

  // ----- the view: zoom and move ------------------------------------------------------------------------------
  function apply(animate) {
    viewport.classList.toggle("cm-glide", !!animate && !kit.reduced());
    viewport.style.transform = "translate(" + view.x + "px," + view.y + "px) scale(" + view.k + ")";
  }
  function size() { var box = stage.getBoundingClientRect(); return { w: box.width || 800, h: box.height || 500 }; }
  // The whole map in view, with a small margin. The first, automatic view of a map that would shrink below a
  // readable size (a phone) fits one side instead and starts at its top (a tall map) or its left (a wide one): the
  // rest is a drag away. Asked for (`whole`: the Fit button, the key 0), every idea is in view, however small.
  function fit(animate, whole) {
    if (!placed) return;
    var box = placed.box, room = size(), margin = 12;
    var k = Math.max(MIN_K, Math.min(1.4, Math.min((room.w - 2 * margin) / box[2], (room.h - 2 * margin) / box[3])));
    var x = room.w / 2 - (box[0] + box[2] / 2) * k, y = room.h / 2 - (box[1] + box[3] / 2) * k;
    if (k < READABLE && !whole) {
      var tall = box[3] / room.h > box[2] / room.w;
      k = Math.max(k, Math.min(READABLE, tall ? room.w / box[2] : room.h / box[3]));
      x = tall ? room.w / 2 - (box[0] + box[2] / 2) * k : 8 - box[0] * k;
      y = tall ? 8 - box[1] * k : room.h / 2 - (box[1] + box[3] / 2) * k;
    }
    view = { k: k, x: x, y: y };
    apply(animate);
  }
  function zoom(factor, cx, cy, animate) {
    var room = size();
    cx = cx === undefined ? room.w / 2 : cx;
    cy = cy === undefined ? room.h / 2 : cy;
    var k = Math.max(MIN_K, Math.min(MAX_K, view.k * factor));
    view.x = cx - (cx - view.x) * k / view.k;
    view.y = cy - (cy - view.y) * k / view.k;
    view.k = k;
    touched = true;
    apply(animate);
  }
  function pan(dx, dy, animate) { view.x += dx; view.y += dy; touched = true; apply(animate); }
  function show(id) {                                     // the focused idea kept inside the view
    var item = byId[id];
    if (!item) return;
    var room = size(), x = view.x + item.x * view.k, y = view.y + item.y * view.k;
    var half = item.w * view.k / 2 + 24, halfH = item.h * view.k / 2 + 24;
    var dx = x < half ? half - x : x > room.w - half ? room.w - half - x : 0;
    var dy = y < halfH ? halfH - y : y > room.h - halfH ? room.h - halfH - y : 0;
    if (dx || dy) pan(dx, dy, true);
  }

  var pointers = {}, dragFrom = null, pinchFrom = null, moved = false;
  stage.addEventListener("pointerdown", function (event) {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    var pressed = event.target.closest && event.target.closest(".cm-n");
    if (pressed && hooks.press && !Object.keys(pointers).length && hooks.press(pressed.dataset.id, event)) return;
    pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
    var ids = Object.keys(pointers);
    moved = false;
    if (ids.length === 1) dragFrom = { x: event.clientX, y: event.clientY, vx: view.x, vy: view.y };
    if (ids.length === 2) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      pinchFrom = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, k: view.k };
    }
  });
  stage.addEventListener("pointermove", function (event) {
    if (!pointers[event.pointerId]) return;
    pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
    var ids = Object.keys(pointers), box = stage.getBoundingClientRect();
    if (ids.length === 2 && pinchFrom) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      var factor = pinchFrom.k * (Math.hypot(a.x - b.x, a.y - b.y) / pinchFrom.d) / view.k;
      zoom(factor, (a.x + b.x) / 2 - box.left, (a.y + b.y) / 2 - box.top, false);
      moved = true;
    } else if (dragFrom) {
      var dx = event.clientX - dragFrom.x, dy = event.clientY - dragFrom.y;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      if (!moved) stage.setPointerCapture(event.pointerId);
      moved = true;
      stage.classList.add("cm-dragging");
      view.x = dragFrom.vx + dx; view.y = dragFrom.vy + dy; touched = true;
      apply(false);
    }
  });
  function release(event) {
    delete pointers[event.pointerId];
    if (Object.keys(pointers).length < 2) pinchFrom = null;
    if (!Object.keys(pointers).length) { dragFrom = null; stage.classList.remove("cm-dragging"); }
  }
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);
  stage.addEventListener("wheel", function (event) {
    event.preventDefault();
    var box = stage.getBoundingClientRect();
    if (event.ctrlKey || Math.abs(event.deltaY) >= Math.abs(event.deltaX)) {
      zoom(Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0018)), event.clientX - box.left, event.clientY - box.top, false);
    } else pan(-event.deltaX, 0, false);
  }, { passive: false });

  // ----- folding and the keyboard -----------------------------------------------------------------------------
  function toggle(id, open) {
    var item = byId[id];
    if (!item || !item.kids) return;
    var closed = !!folded[id];
    if (open === undefined) open = closed;
    if (open === !closed) return;
    if (open) delete folded[id]; else folded[id] = true;
    draw();
    if (!open) kit.say(live, source(id).text + ": " + kit.t("{n} hidden", { n: byId[id].hidden }));
  }
  function focus(id) {
    if (!nodes[id]) return;
    active = id;
    roving();
    nodes[id].focus({ preventScroll: true });
    show(id);
  }
  nodeLayer.addEventListener("click", function (event) {
    var group = event.target.closest && event.target.closest(".cm-n");
    if (!group || moved) return;
    if (hooks.click && hooks.click(group.dataset.id, event)) return;
    active = group.dataset.id;
    roving();
    toggle(active);
    if (nodes[active]) nodes[active].focus({ preventScroll: true });
  });
  nodeLayer.addEventListener("focusin", function (event) {
    var group = event.target.closest && event.target.closest(".cm-n");
    if (group) { active = group.dataset.id; roving(); }
  });
  shell.addEventListener("keydown", function (event) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target.closest && event.target.closest("input, textarea, select, details")) return;   // typing, menus
    var onNode = event.target.closest && event.target.closest(".cm-n");
    var key = event.key, at = order.indexOf(active), item = byId[active];
    if (key === "+" || key === "=") zoom(1.25, undefined, undefined, true);
    else if (key === "-" || key === "_") zoom(0.8, undefined, undefined, true);
    else if (key === "0") { touched = false; whole = true; fit(true, true); }
    else if (!onNode) {
      if (event.target !== stage) return;
      var step = 60;
      if (key === "ArrowLeft") pan(step, 0, true); else if (key === "ArrowRight") pan(-step, 0, true);
      else if (key === "ArrowUp") pan(0, step, true); else if (key === "ArrowDown") pan(0, -step, true);
      else return;
    } else if (key === "ArrowDown") focus(order[Math.min(order.length - 1, at + 1)]);
    else if (key === "ArrowUp") focus(order[Math.max(0, at - 1)]);
    else if (key === "ArrowRight") {
      if (item.kids && item.hidden) toggle(active, true);
      else if (item.kids) focus(active + ".0");
    } else if (key === "ArrowLeft") {
      if (item.kids && !item.hidden && item.depth > 0) toggle(active, false);
      else if (item.parent !== null) focus(item.parent);
    } else if (key === "Home") focus(order[0]);
    else if (key === "End") focus(order[order.length - 1]);
    else if (key === "Enter" || key === " ") toggle(active);
    else return;
    event.preventDefault();
  });

  // ----- the toolbar ------------------------------------------------------------------------------------------
  function every(node, id, depth, out) {
    if (node.children.length && depth >= 1) out[id] = true;
    node.children.forEach(function (child, index) { every(child, id + "." + index, depth + 1, out); });
    return out;
  }
  tools.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("button");
    if (!button) return;
    if (button.classList.contains("cm-zoom-in")) zoom(1.25, undefined, undefined, true);
    else if (button.classList.contains("cm-zoom-out")) zoom(0.8, undefined, undefined, true);
    else if (button.classList.contains("cm-fit")) { touched = false; whole = true; fit(true, true); }
    else if (button.classList.contains("cm-open-all")) { folded = {}; touched = false; draw(); }
    else if (button.classList.contains("cm-close-all")) { folded = every(data.root, "0", 0, {}); touched = false; draw(); }
    else if (button.dataset.mode && button.dataset.mode !== mode) { mode = button.dataset.mode; touched = false; draw(); }
  });
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(function () { if (!touched) fit(false, whole); }).observe(stage);
  }
  stage.setAttribute("tabindex", "0");
  stage.setAttribute("data-t-label", "Concept map");
  stage.setAttribute("aria-label", data.title || kit.t("Concept map"));
  // ----- the API for the page's other scripts ------------------------------------------------------------------
  window.CarlEgidMap = {
    data: data, shell: shell, stage: stage, svg: svg, hooks: hooks, live: live,
    draw: draw, focus: focus, toggle: toggle, source: source, zoom: zoom, show: show,
    after: function (run) { after.push(run); },
    mode: function () { return mode; },
    zoomLevel: function () { return view.k; },
    active: function () { return active; },
    setActive: function (id) { active = id; roving(); },
    item: function (id) { return byId[id]; },
    node: function (id) { return nodes[id]; },
    order: function () { return order.slice(); },
    folded: function (value) { if (value) folded = value; return folded; },
    centre: function (id) {                               // the idea in the middle of the view
      var item = byId[id];
      if (!item) return;
      var room = size();
      view.x = room.w / 2 - item.x * view.k;
      view.y = room.h / 2 - item.y * view.k;
      touched = true;
      apply(true);
    },
    tints: tints
  };
  draw();
  requestAnimationFrame(function () { ready = true; shell.classList.add("cm-ready"); });
})();
