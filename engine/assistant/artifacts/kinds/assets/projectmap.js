// The project map's page (kinds/projectmap.py). The kind listed every folder and file (the outline); this script
// draws the diagram: the shown nodes are files and folded folders (a large project starts folded so that about
// MAX_SHOWN nodes show), laid out by assets/projectmap_layout.js, the imports as arrows (a folded folder carries the
// imports of its files). A click or Enter on a file opens its details (path, language, size, lines, its imports,
// who imports it, its packages) and lights up its arrows; on a folder it unfolds it. Drag, arrows on the empty
// map, wheel, pinch and + - 0 move and zoom; / searches (Enter goes to the next file that matches, unfolding its
// folder). The nodes are buttons in one tab stop: the arrows go from node to node, column by column.
// Text goes in with textContent only.
(function () {
  "use strict";
  var kit = window.CarlEgidKit, layoutOf = window.CarlEgidProjectLayout && window.CarlEgidProjectLayout.layout;
  var shell = document.querySelector(".pm"), island = document.getElementById("pm-data");
  if (!kit || !layoutOf || !shell || !island) return;
  var data;
  try { data = JSON.parse(island.textContent || "{}"); } catch (error) { return; }
  var files = (data && data.files) || [];
  var stage = shell.querySelector(".pm-stage");
  if (!files.length || !stage) return;
  var NS = "http://www.w3.org/2000/svg", PALETTE = 8, MAX_SHOWN = 60, NODE_W = 210, NODE_H = 48, NAME_CHARS = 26;
  var MIN_K = 0.04, MAX_K = 3, NAME_PX = 14, READABLE = window.CarlEgidReadableView.READABLE / NAME_PX;   // .pm-name
  var svg = stage.querySelector("svg"), panel = shell.querySelector(".pm-panel"), live = shell.querySelector(".pm-live");
  var tools = shell.querySelector(".pm-tools"), search = tools.querySelector("input"), count = tools.querySelector(".pm-count");

  // ----- folders, colours, who imports whom -------------------------------------------------------------------
  function parentOf(path) { var cut = path.lastIndexOf("/"); return cut < 0 ? "" : path.slice(0, cut); }
  function baseName(path) { return path.slice(path.lastIndexOf("/") + 1); }
  var folders = {}, importers = files.map(function () { return []; }), tops = [];
  function folder(path) {
    if (folders[path]) return folders[path];
    var made = folders[path] = { path: path, depth: path ? path.split("/").length : 0, files: [], kids: [], total: 0 };
    if (path) folder(parentOf(path)).kids.push(path);
    else made.depth = 0;
    return made;
  }
  folder("");
  files.forEach(function (item, index) {
    var home = folder(parentOf(item.p));
    home.files.push(index);
    for (var at = home.path; ; at = parentOf(at)) { folders[at].total++; if (!at) break; }
    item.i.forEach(function (other) { if (importers[other]) importers[other].push(index); });
  });
  folders[""].kids.forEach(function (path) { tops.push(path); });
  tops.sort();
  function colour(path) {
    var top = path.split("/")[0], at = tops.indexOf(top);
    return path.indexOf("/") < 0 && !folders[path] ? 0 : at < 0 ? 0 : at % PALETTE + 1;
  }

  // ----- which nodes show: a folder is open or folded -----------------------------------------------------------
  var open = {};
  function openAll() { Object.keys(folders).forEach(function (path) { open[path] = true; }); }
  function unitOf(index) {
    var home = parentOf(files[index].p), parts = home ? home.split("/") : [];
    for (var k = 1; k <= parts.length; k++) {
      var path = parts.slice(0, k).join("/");
      if (!open[path]) return "d:" + path;
    }
    return "f:" + index;
  }
  function shown() { var seen = {}; files.forEach(function (_, index) { seen[unitOf(index)] = true; }); return Object.keys(seen).length; }
  function startFolded() {
    openAll();
    if (shown() <= MAX_SHOWN) return;
    var deepest = Math.max.apply(null, Object.keys(folders).map(function (path) { return folders[path].depth; }));
    for (var depth = deepest - 1; depth >= 0; depth--) {
      Object.keys(folders).forEach(function (path) { open[path] = folders[path].depth <= depth; });
      if (shown() <= MAX_SHOWN || depth === 0) return;
    }
  }

  // ----- the drawing ----------------------------------------------------------------------------------------------
  svg.textContent = "";
  var defs = el("defs", {});
  ["", "pm-ah-out", "pm-ah-in"].forEach(function (kind) {
    var marker = el("marker", { id: "pm-ah" + (kind ? "-" + kind.slice(6) : ""), viewBox: "0 0 10 10", refX: "9", refY: "5",
      markerUnits: "userSpaceOnUse",
      markerWidth: "9", markerHeight: "9", orient: "auto-start-reverse" });
    marker.appendChild(el("path", { d: "M0 0L10 5L0 10z", "class": "pm-ah " + kind }));
    defs.appendChild(marker);
  });
  svg.appendChild(defs);
  var viewport = el("g", { "class": "pm-view" }), edgeLayer = el("g", { "aria-hidden": "true" });
  var nodeLayer = el("g", { role: "list", "aria-label": data.title || kit.t("Project map") });
  viewport.appendChild(edgeLayer); viewport.appendChild(nodeLayer); svg.appendChild(viewport);
  tools.hidden = false;
  shell.querySelector(".pm-keys").hidden = false;
  shell.classList.add("pm-js");

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    return node;
  }
  function short(text, size) { return text.length > size ? "…" + text.slice(text.length - size + 1) : text; }

  var units = [], byId = {}, links = [], placed = null, order = [], active = null, selected = null, matches = [];
  var view = { x: 0, y: 0, k: 1 }, touched = false, whole = false;

  function build() {
    units = []; byId = {}; links = [];
    files.forEach(function (item, index) {
      var id = unitOf(index), unit = byId[id];
      if (!unit) {
        unit = byId[id] = { id: id, folder: id.charAt(0) === "d", path: id.charAt(0) === "d" ? id.slice(2) : item.p,
                            members: [], w: NODE_W, h: NODE_H, entry: false };
        units.push(unit);
      }
      unit.members.push(index);
      unit.entry = unit.entry || !!item.e;
    });
    units.sort(function (a, b) { return a.path < b.path ? -1 : a.path > b.path ? 1 : 0; });
    var seen = {};
    files.forEach(function (item, index) {
      var from = unitOf(index);
      item.i.forEach(function (other) {
        var to = unitOf(other), key = from + ">" + to;
        if (from === to) return;
        if (!seen[key]) { seen[key] = { from: from, to: to, n: 0 }; links.push(seen[key]); }
        seen[key].n++;
      });
    });
  }

  function drawNode(unit) {
    var spot = placed.pos[unit.id], group = el("g", { role: "listitem" }), button = el("g", { role: "button", tabindex: "-1" });
    var kind = unit.folder ? " pm-dir" : "", entry = unit.entry ? " pm-entry" : "";
    group.appendChild(button);
    button.setAttribute("class", "pm-n pm-c" + colour(unit.path) + kind + entry);
    button.dataset.id = unit.id;
    button.setAttribute("transform", "translate(" + spot.x + " " + spot.y + ")");
    if (unit.folder) {
      button.appendChild(el("rect", { "class": "pm-stack", x: "6", y: "-5", width: String(spot.w - 12), height: String(spot.h), rx: "10" }));
    }
    button.appendChild(el("rect", { "class": "pm-box", width: String(spot.w), height: String(spot.h), rx: "10" }));
    button.appendChild(el("rect", { "class": "pm-bar", width: "5", height: String(spot.h - 16), x: "0", y: "8", rx: "2.5" }));
    var name = el("text", { x: "16", y: "20", "class": "pm-name" });
    name.textContent = short(unit.folder ? baseName(unit.path) + "/" : baseName(unit.path), NAME_CHARS);
    var under = el("text", { x: "16", y: "37", "class": "pm-under" });
    var item = files[unit.members[0]];
    under.textContent = unit.folder ? kit.t("{count} files", { count: unit.members.length })
      : short(parentOf(unit.path) ? parentOf(unit.path) + "/" : "", 22) + (item.n ? (parentOf(unit.path) ? " · " : "") + kit.t("{n} lines", { n: item.n }) : "");
    button.appendChild(name); button.appendChild(under);
    if (unit.entry) {
      button.appendChild(el("path", { "class": "pm-play", d: "M" + (spot.w - 24) + " 17l9 7l-9 7z" }));
    }
    var outs = links.filter(function (link) { return link.from === unit.id; }).length;
    var ins = links.filter(function (link) { return link.to === unit.id; }).length;
    button.setAttribute("aria-label", (unit.folder ? unit.path + "/, " + kit.t("{count} files", { count: unit.members.length }) : unit.path)
      + (unit.entry ? ", " + kit.t("Entry point") : "") + ". " + kit.t("Imports") + ": " + outs + ", "
      + kit.t("Imported by") + ": " + ins);
    if (!unit.folder) button.setAttribute("aria-haspopup", "dialog");
    else button.setAttribute("aria-expanded", "false");
    nodeLayer.appendChild(group);
    unit.node = button;
  }

  function drawLink(link) {
    var a = placed.pos[link.from], b = placed.pos[link.to], d;
    var isBack = !!placed.back[link.from + ">" + link.to];
    if (!isBack && b.x > a.x) {
      var x1 = a.x + a.w, y1 = a.y + a.h / 2, x2 = b.x - 2, y2 = b.y + b.h / 2, bend = Math.max(40, (x2 - x1) / 2);
      d = "M" + x1 + " " + y1 + "C" + (x1 + bend) + " " + y1 + " " + (x2 - bend) + " " + y2 + " " + x2 + " " + y2;
    } else {
      var sx = a.x + a.w / 2, sy = a.y + a.h, tx = b.x + b.w / 2, ty = b.y + b.h + 2;
      var drop = Math.max(sy, ty) + 34 + Math.min(120, Math.abs(tx - sx) * 0.12);
      d = "M" + sx + " " + sy + "C" + sx + " " + drop + " " + tx + " " + drop + " " + tx + " " + ty;
    }
    link.path = el("path", { d: d, "class": "pm-e" + (isBack ? " pm-back" : ""), "stroke-width": String(Math.min(5, 1.2 + Math.log2(link.n) * 0.8)),
      "marker-end": "url(#pm-ah)" });
    edgeLayer.appendChild(link.path);
  }

  function draw() {
    build();
    placed = layoutOf(units, links);
    nodeLayer.textContent = ""; edgeLayer.textContent = "";
    links.forEach(drawLink);
    units.forEach(drawNode);
    order = units.slice().sort(function (a, b) {
      var p = placed.pos[a.id], q = placed.pos[b.id];
      return p.x - q.x || p.y - q.y;
    });
    if (selected && !byId[selected]) selected = null;
    if (!active || !byId[active]) active = order.length ? order[0].id : null;
    roving(); paint();
    if (!touched) fit(false);
  }

  function roving() { units.forEach(function (unit) { unit.node.setAttribute("tabindex", unit.id === active ? "0" : "-1"); }); }

  // the lit arrows of the selected node, the matches of the search, the rest dimmed
  function paint() {
    var near = {};
    if (selected) {
      near[selected] = true;
      links.forEach(function (link) {
        var out = link.from === selected, into = link.to === selected;
        link.path.classList.toggle("pm-out", out); link.path.classList.toggle("pm-in", into);
        link.path.classList.toggle("pm-dim", !out && !into);
        link.path.setAttribute("marker-end", out ? "url(#pm-ah-out)" : into ? "url(#pm-ah-in)" : "url(#pm-ah)");
        if (out) near[link.to] = true;
        if (into) near[link.from] = true;
      });
    } else {
      links.forEach(function (link) {
        link.path.classList.remove("pm-out", "pm-in");
        link.path.classList.toggle("pm-dim", !!search.value.trim());
        link.path.setAttribute("marker-end", "url(#pm-ah)");
      });
    }
    var hits = {};
    matches.forEach(function (index) { hits[unitOf(index)] = true; });
    var query = !!search.value.trim();
    units.forEach(function (unit) {
      unit.node.classList.toggle("pm-sel", unit.id === selected);
      unit.node.classList.toggle("pm-hit", !!hits[unit.id]);
      unit.node.classList.toggle("pm-dim", selected ? !near[unit.id] : query && !hits[unit.id]);
    });
  }

  // ----- the details panel ----------------------------------------------------------------------------------------
  function tag(name, text, cls) { var node = document.createElement(name); if (text !== undefined) node.textContent = text; if (cls) node.className = cls; return node; }
  function fileButton(index) {
    var button = tag("button", baseName(files[index].p), "pm-link");
    button.type = "button";
    button.title = files[index].p;
    button.dataset.file = String(index);
    return button;
  }
  function section(title, list, make) {
    if (!list.length) return null;
    var box = tag("section", undefined, "pm-sec");
    box.appendChild(tag("h3", title + " · " + list.length));
    var ul = tag("ul", undefined, "pm-links");
    list.slice(0, 200).forEach(function (value) { var li = tag("li"); li.appendChild(make(value)); ul.appendChild(li); });
    box.appendChild(ul);
    return box;
  }
  function sizeText(bytes) {
    var fmt = new Intl.NumberFormat(kit.lang(), { maximumFractionDigits: 1 });
    return bytes >= 1048576 ? fmt.format(bytes / 1048576) + " MB" : bytes >= 1024 ? fmt.format(bytes / 1024) + " KB" : fmt.format(bytes) + " B";
  }
  function showPanel(unit) {
    panel.textContent = "";
    var head = tag("div", undefined, "pm-p-head"), close = tag("button", "×", "pm-close");
    close.type = "button"; close.setAttribute("aria-label", kit.t("Close")); close.title = kit.t("Close");
    var title = tag("h2", unit.folder ? baseName(unit.path) + "/" : baseName(unit.path));
    head.appendChild(title); head.appendChild(close); panel.appendChild(head);
    panel.appendChild(tag("p", unit.path + (unit.folder ? "/" : ""), "pm-path"));
    if (unit.folder) {
      panel.appendChild(tag("p", kit.t("{count} files", { count: unit.members.length }), "pm-meta"));
      var openIt = tag("button", kit.t("Open the folder"), "pm-act"); openIt.type = "button"; openIt.dataset.open = unit.path;
      panel.appendChild(openIt);
      panel.appendChild(section(kit.t("Files"), unit.members, fileButton) || tag("span"));
    } else {
      var index = unit.members[0], item = files[index];
      var meta = [item.l === "python" ? "Python" : item.l === "ts" ? "TypeScript" : "JavaScript", sizeText(item.s)];
      if (item.n) meta.push(kit.t("{n} lines", { n: item.n }));
      panel.appendChild(tag("p", meta.join(" · "), "pm-meta"));
      if (item.e) panel.appendChild(tag("p", "▶ " + kit.t("Entry point"), "pm-badge"));
      if (item.a) panel.appendChild(tag("p", item.a, "pm-about"));
      if (item.h) {                                        // the file's first lines (secrets masked by the scan)
        var lines = tag("details", undefined, "pm-lines"), code = tag("pre");
        lines.open = true;
        lines.appendChild(tag("summary", kit.t("First lines")));
        code.appendChild(tag("code", item.h));
        lines.appendChild(code);
        panel.appendChild(lines);
      }
      [section(kit.t("Imports"), item.i, fileButton), section(kit.t("Imported by"), importers[index], fileButton),
       section(kit.t("Packages"), item.x, function (name) { return tag("code", name); }),
       section(kit.t("Standard library"), item.d, function (name) { return tag("code", name, "pm-std"); })]
        .forEach(function (box) { if (box) panel.appendChild(box); });
      var home = parentOf(item.p);
      if (home && open[home]) {
        var fold = tag("button", kit.t("Fold the folder") + " " + baseName(home) + "/", "pm-act pm-quiet");
        fold.type = "button"; fold.dataset.fold = home;
        panel.appendChild(fold);
      }
    }
    panel.hidden = false;
    shell.classList.add("pm-open");
  }
  function hidePanel() { panel.hidden = true; shell.classList.remove("pm-open"); }

  function select(id, announce) {
    selected = id;
    if (id) { active = id; showPanel(byId[id]); } else hidePanel();
    roving(); paint();
    if (id && announce) {
      var unit = byId[id];
      kit.say(live, (unit.folder ? unit.path + "/" : unit.path) + ": " + kit.t("Imports") + " "
        + links.filter(function (link) { return link.from === id; }).length + ", " + kit.t("Imported by") + " "
        + links.filter(function (link) { return link.to === id; }).length);
    }
  }
  function reveal(index) {                                   // a file's folders opened, the file selected and in view
    var parts = parentOf(files[index].p).split("/");
    for (var k = 1; k <= parts.length; k++) if (parts[0]) open[parts.slice(0, k).join("/")] = true;
    draw();
    var id = unitOf(index);
    select(id, true);
    focusNode(id);
  }
  function unfold(path) {
    open[path] = true;
    selected = null; hidePanel();
    draw();
    var first = units.filter(function (unit) { return unit.path.indexOf(path + "/") === 0; })[0];
    if (first) { active = first.id; roving(); show(first.id); }
    kit.say(live, path + "/: " + kit.t("{count} files", { count: folders[path].total }));
  }

  // ----- the view: zoom and move ----------------------------------------------------------------------------------
  function apply(animate) {
    viewport.classList.toggle("pm-glide", !!animate && !kit.reduced());
    viewport.style.transform = "translate(" + view.x + "px," + view.y + "px) scale(" + view.k + ")";
  }
  function room() { var box = stage.getBoundingClientRect(); return { w: box.width || 800, h: box.height || 500 }; }
  // the first, automatic view by assets/readable_view.js: the whole map when the names can be read so, else the names
  // at a readable size from the first file of the left column; `whole` (the Fit button, the key 0): every node in view
  function fit(animate) {
    var box = placed.box, first = order.length ? placed.pos[order[0].id] : null;
    var made = window.CarlEgidReadableView.view({ x: box[0], y: box[1], w: box[2], h: box[3] }, room(), {
      text: NAME_PX, pad: 12, min: MIN_K, max: 1.2, limit: MAX_K, whole: whole,
      anchor: first ? { x: first.x + first.w / 2, y: first.y + first.h / 2 } : null });
    view = { k: made.z, x: made.x, y: made.y };
    apply(animate);
  }
  function zoom(factor, cx, cy, animate) {
    var size = room();
    cx = cx === undefined ? size.w / 2 : cx; cy = cy === undefined ? size.h / 2 : cy;
    var k = Math.max(MIN_K, Math.min(MAX_K, view.k * factor));
    view.x = cx - (cx - view.x) * k / view.k; view.y = cy - (cy - view.y) * k / view.k; view.k = k;
    touched = true; apply(animate);
  }
  function pan(dx, dy, animate) { view.x += dx; view.y += dy; touched = true; apply(animate); }
  function show(id) {
    var spot = placed.pos[id];
    if (!spot) return;
    var size = room(), x = view.x + (spot.x + spot.w / 2) * view.k, y = view.y + (spot.y + spot.h / 2) * view.k;
    if (view.k < READABLE) { zoom(READABLE / view.k, x, y, true); x = view.x + (spot.x + spot.w / 2) * view.k; y = view.y + (spot.y + spot.h / 2) * view.k; }
    var half = spot.w * view.k / 2 + 30, halfH = spot.h * view.k / 2 + 30;
    var dx = x < half ? half - x : x > size.w - half ? size.w - half - x : 0;
    var dy = y < halfH ? halfH - y : y > size.h - halfH ? size.h - halfH - y : 0;
    if (dx || dy) pan(dx, dy, true);
  }
  function focusNode(id) {
    if (!byId[id]) return;
    active = id; roving();
    byId[id].node.focus({ preventScroll: true });
    show(id);
  }

  var pointers = {}, dragFrom = null, pinchFrom = null, moved = false;
  stage.addEventListener("pointerdown", function (event) {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
    var ids = Object.keys(pointers);
    moved = false;
    if (ids.length === 1) dragFrom = { x: event.clientX, y: event.clientY, vx: view.x, vy: view.y };
    if (ids.length === 2) { var a = pointers[ids[0]], b = pointers[ids[1]]; pinchFrom = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, k: view.k }; }
  });
  stage.addEventListener("pointermove", function (event) {
    if (!pointers[event.pointerId]) return;
    pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
    var ids = Object.keys(pointers), box = stage.getBoundingClientRect();
    if (ids.length === 2 && pinchFrom) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      zoom(pinchFrom.k * (Math.hypot(a.x - b.x, a.y - b.y) / pinchFrom.d) / view.k, (a.x + b.x) / 2 - box.left, (a.y + b.y) / 2 - box.top, false);
      moved = true;
    } else if (dragFrom) {
      var dx = event.clientX - dragFrom.x, dy = event.clientY - dragFrom.y;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      if (!moved) stage.setPointerCapture(event.pointerId);
      moved = true; stage.classList.add("pm-dragging");
      view.x = dragFrom.vx + dx; view.y = dragFrom.vy + dy; touched = true; apply(false);
    }
  });
  function release(event) {
    delete pointers[event.pointerId];
    if (Object.keys(pointers).length < 2) pinchFrom = null;
    if (!Object.keys(pointers).length) { dragFrom = null; stage.classList.remove("pm-dragging"); }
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

  // ----- clicks, keys, search -------------------------------------------------------------------------------------
  function activate(id) {
    var unit = byId[id];
    if (!unit) return;
    if (unit.folder) unfold(unit.path);
    else select(selected === id ? null : id, true);
  }
  nodeLayer.addEventListener("click", function (event) {
    var node = event.target.closest && event.target.closest(".pm-n");
    if (!node || moved) return;
    activate(node.dataset.id);
    if (byId[active]) byId[active].node.focus({ preventScroll: true });
  });
  stage.addEventListener("click", function (event) {
    if (!moved && !(event.target.closest && event.target.closest(".pm-n")) && selected) select(null);
  });
  nodeLayer.addEventListener("focusin", function (event) {
    var node = event.target.closest && event.target.closest(".pm-n");
    if (node) { active = node.dataset.id; roving(); }
  });
  panel.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("button");
    if (!button) return;
    if (button.classList.contains("pm-close")) { var back = selected; select(null); focusNode(back); }
    else if (button.dataset.file) reveal(Number(button.dataset.file));
    else if (button.dataset.open) unfold(button.dataset.open);
    else if (button.dataset.fold) {
      var path = button.dataset.fold;
      Object.keys(folders).forEach(function (other) { if (other === path || other.indexOf(path + "/") === 0) open[other] = false; });
      select(null); draw(); focusNode("d:" + path);
    }
  });
  function neighbour(step) {                                // up / down in the column, left / right the nearest in the next
    var spot = placed.pos[active];
    if (!spot) return null;
    if (step === "up" || step === "down") {
      var column = order.filter(function (unit) { return placed.pos[unit.id].x === spot.x; });
      var at = column.findIndex(function (unit) { return unit.id === active; });
      var next = column[at + (step === "down" ? 1 : -1)];
      return next ? next.id : null;
    }
    var xs = order.map(function (unit) { return placed.pos[unit.id].x; }).filter(function (x, index, all) { return all.indexOf(x) === index; });
    var target = xs[xs.indexOf(spot.x) + (step === "right" ? 1 : -1)];
    if (target === undefined) return null;
    var best = null, gap = Infinity;
    order.forEach(function (unit) {
      var other = placed.pos[unit.id];
      if (other.x === target && Math.abs(other.y - spot.y) < gap) { gap = Math.abs(other.y - spot.y); best = unit.id; }
    });
    return best;
  }
  shell.addEventListener("keydown", function (event) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    var key = event.key, onNode = event.target.closest && event.target.closest(".pm-n");
    if (event.target === search) {
      if (key === "Enter") { event.preventDefault(); nextMatch(); }
      else if (key === "Escape") { search.value = ""; find(); }
      return;
    }
    if (event.target.tagName === "BUTTON" && (key === "Enter" || key === " ")) return;
    if (key === "/") { search.focus(); search.select(); }
    else if (key === "+" || key === "=") zoom(1.25, undefined, undefined, true);
    else if (key === "-" || key === "_") zoom(0.8, undefined, undefined, true);
    else if (key === "0") { touched = false; whole = true; fit(true); }
    else if (key === "Escape") { if (selected) { var back = selected; select(null); focusNode(back); } else return; }
    else if (onNode && /^Arrow/.test(key)) { var next = neighbour(key.slice(5).toLowerCase()); if (next) focusNode(next); }
    else if (onNode && (key === "Enter" || key === " ")) activate(active);
    else if (onNode && key === "Home") focusNode(order[0].id);
    else if (onNode && key === "End") focusNode(order[order.length - 1].id);
    else if (event.target === stage && /^Arrow/.test(key)) {
      var step = 70;
      pan(key === "ArrowLeft" ? step : key === "ArrowRight" ? -step : 0, key === "ArrowUp" ? step : key === "ArrowDown" ? -step : 0, true);
    } else return;
    event.preventDefault();
  });

  var matchAt = -1;
  function find() {
    var words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    matches = words.length ? files.map(function (item, index) { return index; }).filter(function (index) {
      var path = files[index].p.toLowerCase();
      return words.every(function (word) { return path.indexOf(word) >= 0; });
    }) : [];
    matchAt = -1;
    count.textContent = words.length ? (matches.length ? kit.t("{n} matches", { n: matches.length }) : kit.t("No match")) : "";
    paint();
  }
  function nextMatch() {
    if (!matches.length) return;
    matchAt = (matchAt + 1) % matches.length;
    reveal(matches[matchAt]);
    search.focus();
  }
  search.setAttribute("placeholder", kit.t("Search files"));
  search.addEventListener("input", find);

  tools.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("button");
    if (!button) return;
    if (button.classList.contains("pm-zoom-in")) zoom(1.25, undefined, undefined, true);
    else if (button.classList.contains("pm-zoom-out")) zoom(0.8, undefined, undefined, true);
    else if (button.classList.contains("pm-fit")) { touched = false; whole = true; fit(true); }
    else if (button.classList.contains("pm-open-all")) { openAll(); touched = false; draw(); }
    else if (button.classList.contains("pm-close-all")) {
      Object.keys(folders).forEach(function (path) { open[path] = !path; });
      selected = null; hidePanel(); touched = false; draw();
    }
  });
  var when = shell.querySelector(".pm-when");
  if (when && when.dataset.iso) {
    try {
      var day = new Date(when.dataset.iso);
      if (!isNaN(day)) when.textContent = kit.t("Read on {date}", { date: new Intl.DateTimeFormat(kit.lang(), { dateStyle: "medium" }).format(day) });
    } catch (error) { /* the date as written */ }
  }
  if (typeof ResizeObserver === "function") new ResizeObserver(function () { if (!touched && placed) fit(false); }).observe(stage);
  stage.setAttribute("tabindex", "0");
  stage.setAttribute("role", "group");
  stage.setAttribute("aria-label", (data.title || kit.t("Project map")) + ". " + kit.t("Keys") + ": / " + kit.t("search"));
  startFolded();
  draw();
})();
