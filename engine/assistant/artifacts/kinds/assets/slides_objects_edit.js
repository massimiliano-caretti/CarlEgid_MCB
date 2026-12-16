// The slides kind, the editor's charts and shapes (loaded only for the owner or an editor, kinds/edit_kit.py, after
// assets/slides_objects.js and assets/slides_chart_grid.js; through window.CarlEgidSlideEditor):
//   insert     the toolbar's Insert button (next to Image): a popover of the charts and the shapes; the new one
//              in the slide's middle, selected
//   select     a click (or Tab) on an object; a frame with handles (two ends for a line or an arrow)
//   move       drag the object, or its handles to resize (a line's ends); arrows nudge it by 1 px, Shift by 10 px,
//              Alt+arrows resize; Delete removes it, Enter goes to its panel, Escape lets it go
//   panel      at the editor's right: a chart's type, title and data grid (assets/slides_chart_grid.js), a shape's
//              kind, fill, outline and text; Duplicate, Bring to front, Send to back, Delete
// Every change is one step of the editor's undo (E.edit); an edited object is drawn again by slides_objects.js.
(function (root) {
  "use strict";
  var E = root.CarlEgidSlideEditor, Draw = root.CarlEgidSlideObjects, Office = root.CarlEgidOffice;
  var Grid = root.CarlEgidSlideChartGrid;
  if (!E || !Draw || !Office || !Grid) return;
  var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
  var own = (root.CarlEgidEditTexts || {})[lang] || {};
  function t(text, params) {
    var out = own[text] || Office.t(text);
    return out.replace(/\{(\w+)\}/g, function (all, name) { return params && name in params ? String(params[name]) : all; });
  }
  var MAX_OBJECTS = 40, DRAG_PX = 3;
  var CHART_NAMES = { column: "Column chart", bar: "Bar chart", line: "Line chart", pie: "Pie chart", donut: "Doughnut chart" };
  var SHAPE_NAMES = { rect: "Rectangle", rounded: "Rounded rectangle", ellipse: "Ellipse", line: "Line", arrow: "Arrow" };
  var PAINTS = [["accent", "Accent colour", "var(--sl-accent)"], ["ink", "Text colour", "var(--sl-ink)"], ["muted", "Soft text colour", "var(--sl-ink-2)"],
                ["surface", "Surface colour", "var(--sl-surface)"], ["none", "No colour", ""]];
  var COLOURS = [["#1a1714", "Black"], ["#ffffff", "White"], ["#b91c1c", "Red"], ["#c2410c", "Orange"], ["#15803d", "Green"],
                 ["#1d4ed8", "Blue"], ["#7e22ce", "Purple"], ["#6b7280", "Grey"]];
  var BOX_HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
  var ICONS = { insert: "M4 20V12M9 20V7M14 20v-5M3 20h12M14 3h7v7h-7z",
                "chart:column": "M5 20v-8M10 20V6M15 20v-9M20 20V9M3 20h18", "chart:bar": "M4 4v16M4 6h10M4 11h15M4 16h7",
                "chart:line": "M3 18l5-6 4 3 8-9M3 21h18", "chart:pie": "M12 3a9 9 0 1 0 9 9h-9z",
                "chart:donut": "M12 3a9 9 0 1 0 9 9h-5a4 4 0 1 1-4-4z",
                "shape:rect": "M4 6h16v12H4z", "shape:rounded": "M8 6h8a4 4 0 0 1 4 4v4a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4v-4a4 4 0 0 1 4-4z",
                "shape:ellipse": "M3 12a9 6 0 1 0 18 0a9 6 0 1 0-18 0", "shape:line": "M4 19L20 5", "shape:arrow": "M4 19L20 5M12 5h8v8" };
  var work = E.canvas.closest(".sl-work"), sel = -1, selSlide = -1, focusHit = false, panel = null, shown = "", drag = null;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(label, onClick, cls, key) {
    var made = el("button", cls || "", label);
    made.type = "button";
    if (key) made.setAttribute("data-k", key);
    made.addEventListener("click", onClick);
    return made;
  }
  function objects() { return E.current().objects || []; }
  function plain(item) { var copy = JSON.parse(JSON.stringify(item)); delete copy.html; return copy; }
  function checked(item) { return item.chart ? Draw.chart(item.chart, item) : Draw.shape(item.shape, item); }
  function nameOf(item) {
    if (!item) return "";
    var kind = t(item.chart ? CHART_NAMES[item.chart] : SHAPE_NAMES[item.shape]);
    var words = item.chart ? item.title : item.text;
    return words ? kind + ": " + words : kind;
  }
  function section() { return E.canvas.querySelector(".slide"); }

  // ----- changes: one undo step each, the selection and the focus kept ---------------------------------------------
  function commit(change, toHit) {
    focusHit = !!toHit;
    E.edit(function () { var slide = E.current(); slide.objects = slide.objects || []; change(slide.objects); });
  }
  function replace(index, item, toHit, typed) {       // typed: the panel already shows it (the focus moves on)
    var made = checked(item);
    if (!made) return;
    if (typed) shown = index + ":" + JSON.stringify(made);
    commit(function (list) { list[index] = made; }, toHit);
  }
  function insert(item) {
    if (objects().length >= MAX_OBJECTS) { E.say(t("At most {count} objects on a slide", { count: MAX_OBJECTS })); return; }
    var made = checked(item);
    if (!made) return;
    selSlide = E.at();
    sel = objects().length;
    commit(function (list) { list.push(made); }, true);
    E.say(nameOf(made));
  }
  function remove(index) {
    var name = nameOf(objects()[index]);
    sel = -1;
    commit(function (list) { list.splice(index, 1); });
    E.say(t("Deleted: {name}", { name: name }));
    var thumb = document.querySelector(".sl-thumbs").children[E.at()];
    if (thumb) thumb.focus();
  }
  function reorder(index, to) {
    if (to === index) return;
    sel = to;
    commit(function (list) { var item = list.splice(index, 1)[0]; list.splice(to, 0, item); });
  }
  function duplicate(index) {
    var copy = plain(objects()[index]);
    copy.x += 3; copy.y += 3;
    insert(copy);
  }

  // ----- the toolbar: one Insert button (next to Image), a popover of the charts and the shapes -----------------------
  function icon(path) {
    return '<svg class="ic" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + path + '"/></svg>';
  }
  var insertButton = el("button");
  insertButton.type = "button";
  insertButton.setAttribute("data-act", "insert-object");
  insertButton.setAttribute("aria-haspopup", "dialog");
  insertButton.title = t("Insert a chart or a shape");
  insertButton.setAttribute("aria-label", insertButton.title);
  insertButton.className = "sl-obj-tools";
  insertButton.innerHTML = icon(ICONS.insert);
  var imageButton = E.bar.querySelector('[data-act="image"]');
  if (imageButton) imageButton.after(insertButton); else E.bar.appendChild(insertButton);
  function choices(box, title, names, family, make) {
    box.appendChild(el("p", "sl-pop-head", t(title)));
    var row = el("div", "sl-obj-choices");
    Object.keys(names).forEach(function (kind) {
      var choice = button("", function () { E.closePop(); insert(make(kind)); }, "sl-obj-choice", "");
      choice.setAttribute("data-kind", family + ":" + kind);
      choice.innerHTML = icon(ICONS[family + ":" + kind]);
      choice.appendChild(el("span", "", t(names[kind])));
      row.appendChild(choice);
    });
    box.appendChild(row);
  }
  insertButton.addEventListener("click", function () {
    E.popover(insertButton, function (box) {
      box.classList.add("sl-obj-menu");
      choices(box, "Chart", CHART_NAMES, "chart", function (kind) {
        return { chart: kind, data: [["", t("Value")], ["A", "3"], ["B", "5"], ["C", "4"]] };
      });
      choices(box, "Shape", SHAPE_NAMES, "shape", function (kind) { return { shape: kind }; });
    });
  });

  // ----- the frames over the objects (on the slide being edited only) ---------------------------------------------
  function placeHit(hit, item) {
    if (Draw.LINES[item.shape]) {
      var dx = item.w * 16, dy = item.h * 9;
      hit.style.cssText = "left:" + item.x + "%;top:" + item.y + "%;width:" + (Math.sqrt(dx * dx + dy * dy) / 16) +
        "cqw;transform:translateY(-50%) rotate(" + Math.atan2(dy, dx) + "rad)";
    } else {
      hit.style.cssText = "left:" + item.x + "%;top:" + item.y + "%;width:" + item.w + "%;height:" + item.h + "%";
    }
  }
  function frame(hit, item, on) {
    hit.classList.toggle("is-sel", on);
    hit.setAttribute("aria-pressed", on ? "true" : "false");
    hit.textContent = "";
    if (!on) return;
    (Draw.LINES[item.shape] ? ["a", "b"] : BOX_HANDLES).forEach(function (h) {
      var handle = el("span", "sl-handle");
      handle.setAttribute("data-h", h);
      hit.appendChild(handle);
    });
  }
  function decorate() {
    if (selSlide !== E.at()) { sel = -1; selSlide = E.at(); }
    var slide = section(), list = objects();
    if (sel >= list.length) sel = -1;
    if (!slide) return;
    var old = slide.querySelector(".sl-obj-edit");
    if (old) old.remove();
    if (list.length) {
      var layer = el("div", "sl-obj-edit");
      list.forEach(function (item, index) {
        var hit = el("div", "sl-hit" + (Draw.LINES[item.shape] ? " is-line" : ""));
        hit.tabIndex = 0;
        hit.setAttribute("role", "button");
        hit.setAttribute("data-i", String(index));
        hit.setAttribute("aria-label", nameOf(item));
        hit.setAttribute("aria-roledescription", t(item.chart ? "Chart" : "Shape"));
        placeHit(hit, item);
        frame(hit, item, index === sel);
        layer.appendChild(hit);
      });
      slide.appendChild(layer);
      if (focusHit && sel >= 0) layer.children[sel].focus();
    }
    focusHit = false;
    paintPanel();
  }
  function choose(index, focus) {
    sel = index;
    selSlide = E.at();
    var layer = section() && section().querySelector(".sl-obj-edit");
    if (layer) Array.prototype.forEach.call(layer.children, function (hit, at) { frame(hit, objects()[at], at === sel); });
    if (focus && layer && layer.children[sel]) layer.children[sel].focus();
    paintPanel();
  }
  new MutationObserver(decorate).observe(E.canvas, { childList: true });

  // ----- drag: move, resize, a line's ends ------------------------------------------------------------------------
  function bounded(value, low, high) { return Math.min(Math.max(value, low), high); }
  function moved(start, mode, dx, dy) {
    var item = plain(start), line = !!Draw.LINES[item.shape];
    if (mode === "move") {
      var left = line ? Math.min(item.x, item.x + item.w) : item.x, right = line ? Math.max(item.x, item.x + item.w) : item.x + item.w;
      var top = line ? Math.min(item.y, item.y + item.h) : item.y, bottom = line ? Math.max(item.y, item.y + item.h) : item.y + item.h;
      item.x += bounded(dx, -left, 100 - right);
      item.y += bounded(dy, -top, 100 - bottom);
    } else if (line) {
      if (mode === "a") { item.x += dx; item.y += dy; item.w -= dx; item.h -= dy; } else { item.w += dx; item.h += dy; }
    } else {
      if (mode.indexOf("e") >= 0) item.w = Math.max(2, start.w + dx);
      if (mode.indexOf("w") >= 0) { var w = Math.max(2, start.w - dx); item.x = start.x + start.w - w; item.w = w; }
      if (mode.indexOf("s") >= 0) item.h = Math.max(2, start.h + dy);
      if (mode.indexOf("n") >= 0) { var h = Math.max(2, start.h - dy); item.y = start.y + start.h - h; item.h = h; }
    }
    return checked(item);
  }
  function preview(index, item) {
    var slide = section(), layer = slide && slide.querySelector(".sl-objects"), hit = slide && slide.querySelector('.sl-hit[data-i="' + index + '"]');
    if (!layer || !layer.children[index] || !hit) return;
    var holder = el("div");
    holder.innerHTML = Draw.html(item);
    layer.replaceChild(holder.firstChild, layer.children[index]);
    placeHit(hit, item);
  }
  E.canvas.addEventListener("pointerdown", function (event) {
    var hit = event.target.closest(".sl-hit");
    if (!hit) {
      if (sel >= 0) choose(-1);
      return;
    }
    if (event.button !== 0) return;
    event.preventDefault();
    var index = +hit.getAttribute("data-i"), handle = event.target.closest(".sl-handle");
    if (index !== sel) choose(index);
    hit.focus();
    var box = section().getBoundingClientRect();
    drag = { index: index, start: plain(objects()[index]), mode: handle ? handle.getAttribute("data-h") : "move",
             x: event.clientX, y: event.clientY, sx: 100 / box.width, sy: 100 / box.height, item: null };
  });
  document.addEventListener("pointermove", function (event) {
    if (!drag) return;
    var dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.item && Math.abs(dx) < DRAG_PX && Math.abs(dy) < DRAG_PX) return;
    drag.item = moved(drag.start, drag.mode, dx * drag.sx, dy * drag.sy);
    preview(drag.index, drag.item);
  });
  function drop() {
    var done = drag;
    drag = null;
    if (done && done.item) replace(done.index, done.item, true);
  }
  document.addEventListener("pointerup", drop);
  document.addEventListener("pointercancel", drop);

  // ----- keys on a selected object ----------------------------------------------------------------------------------
  var STEPS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  E.canvas.addEventListener("keydown", function (event) {
    var hit = event.target.closest(".sl-hit");
    if (!hit) return;
    var index = +hit.getAttribute("data-i"), item = objects()[index], step = STEPS[event.key];
    if (!item) return;
    if (step) {
      event.preventDefault();
      var box = section().getBoundingClientRect(), px = event.shiftKey ? 10 : 1;
      var dx = step[0] * px * 100 / box.width, dy = step[1] * px * 100 / box.height;
      var mode = event.altKey ? (Draw.LINES[item.shape] ? "b" : "se") : "move";
      if (index !== sel) choose(index);
      replace(index, moved(plain(item), mode, dx, dy), true);
    } else if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      remove(index);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (index !== sel) choose(index);
      var first = panel && panel.querySelector("select, input, textarea");
      if (first) first.focus();
    } else if (event.key === "Escape") {
      choose(-1);
      var thumb = document.querySelector(".sl-thumbs").children[E.at()];
      if (thumb) thumb.focus();
    }
  });
  E.canvas.addEventListener("focusin", function (event) {
    var hit = event.target.closest && event.target.closest(".sl-hit");
    if (hit && +hit.getAttribute("data-i") !== sel && !drag) choose(+hit.getAttribute("data-i"));
  });

  // ----- the panel ----------------------------------------------------------------------------------------------
  function field(label, control) {
    var row = el("label", "sl-obj-field");
    row.appendChild(el("span", "", label));
    row.appendChild(control);
    return row;
  }
  function select(key, names, chosen, onChange) {
    var made = el("select");
    made.setAttribute("data-k", key);
    Object.keys(names).forEach(function (value) {
      var option = el("option", "", t(names[value]));
      option.value = value;
      option.selected = value === chosen;
      made.appendChild(option);
    });
    made.addEventListener("change", function () { onChange(made.value); });
    return made;
  }
  function swatches(label, key, chosen, onPick) {
    var box = el("div", "sl-obj-swatches");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", label);
    box.appendChild(el("span", "sl-obj-sub", label));
    PAINTS.concat(COLOURS.map(function (pair) { return [pair[0], pair[1], pair[0]]; })).forEach(function (paint) {
      var swatch = button("", function () { onPick(paint[0]); }, "sl-swatch" + (paint[0] === "none" ? " sl-swatch-none" : ""), key + "-" + paint[0]);
      if (paint[2]) swatch.style.background = paint[2];
      swatch.title = t(paint[1]);
      swatch.setAttribute("aria-label", t(paint[1]));
      swatch.setAttribute("aria-pressed", chosen === paint[0] ? "true" : "false");
      box.appendChild(swatch);
    });
    return box;
  }
  function textField(key, value, area, onChange) {
    var made = el(area ? "textarea" : "input");
    if (!area) made.type = "text";
    else made.rows = 3;
    made.value = value || "";
    made.setAttribute("data-k", key);
    made.addEventListener("change", function () { onChange(made.value); });
    return made;
  }
  function reshape(item, kind) {
    var copy = plain(item), line = !!Draw.LINES[kind];
    if (line && !Draw.LINES[item.shape]) {
      copy.y += copy.h / 2; copy.h = 0;
      if (copy.stroke === "none") copy.stroke = "ink";
    } else if (!line && Draw.LINES[item.shape]) {
      copy.x = Math.min(item.x, item.x + item.w); copy.y = Math.min(item.y, item.y + item.h);
      copy.w = Math.max(5, Math.abs(item.w)); copy.h = Math.max(10, Math.abs(item.h));
      copy.fill = "accent";
    }
    copy.shape = kind;
    return copy;
  }
  function paintPanel() {
    var item = sel >= 0 ? objects()[sel] : null, state = item ? sel + ":" + JSON.stringify(plain(item)) : "";
    if (!item) {
      if (panel) { panel.remove(); panel = null; work.classList.remove("sl-has-panel"); }
      shown = "";
      return;
    }
    if (panel && state === shown) return;
    var active = document.activeElement, key = panel && panel.contains(active) ? active.getAttribute("data-k") : "";
    if (!panel) {
      panel = el("aside", "sl-obj-panel");
      work.appendChild(panel);
      work.classList.add("sl-has-panel");
    }
    shown = state;
    panel.textContent = "";
    panel.setAttribute("aria-label", nameOf(item));
    var index = sel, head = el("p", "sl-obj-head", t(item.chart ? CHART_NAMES[item.chart] : SHAPE_NAMES[item.shape]));
    panel.appendChild(head);
    function change(mutate, typed) {         // from the object as it is now (a typed change keeps this panel)
      var copy = plain(objects()[index]);
      mutate(copy);
      replace(index, copy, false, typed);
    }
    if (item.chart) {
      panel.appendChild(field(t("Chart type"), select("chart", CHART_NAMES, item.chart, function (kind) { change(function (c) { c.chart = kind; }); })));
      panel.appendChild(field(t("Title"), textField("title", item.title, false, function (text) { change(function (c) { c.title = text; }, true); })));
      panel.appendChild(Grid.make(item, { t: t, el: el, button: button, maxRows: Draw.MAX_ROWS, maxSeries: Draw.MAX_SERIES,
                                          commit: function (data, typed) { change(function (c) { c.data = data; }, typed); } }));
    } else {
      panel.appendChild(field(t("Shape type"), select("shape", SHAPE_NAMES, item.shape, function (kind) { replace(index, reshape(objects()[index], kind)); })));
      if (!Draw.LINES[item.shape]) {
        panel.appendChild(swatches(t("Fill colour"), "fill", item.fill, function (paint) { change(function (c) { c.fill = paint; }); }));
      }
      panel.appendChild(swatches(t(Draw.LINES[item.shape] ? "Line colour" : "Outline colour"), "stroke", item.stroke, function (paint) { change(function (c) { c.stroke = paint; }); }));
      if (!Draw.LINES[item.shape]) {
        panel.appendChild(field(t("Text"), textField("text", item.text, true, function (text) { change(function (c) { c.text = text; }, true); })));
      }
    }
    var actions = el("div", "sl-obj-actions"), last = objects().length - 1;
    actions.append(button(t("Duplicate"), function () { duplicate(index); }, "", "dup"),
                   button(t("Bring to front"), function () { reorder(index, last); }, "", "front"),
                   button(t("Send to back"), function () { reorder(index, 0); }, "", "back"),
                   button(t("Delete"), function () { remove(index); }, "sl-obj-delete", "delete"));
    actions.children[1].disabled = index === last;
    actions.children[2].disabled = index === 0;
    panel.appendChild(actions);
    panel.appendChild(el("p", "sl-obj-hint", t("Arrows move it (Shift: faster), Alt+arrows resize it, Delete removes it")));
    var back = key && panel.querySelector('[data-k="' + key + '"]');
    if (back) back.focus();
  }
  decorate();
})(window);
