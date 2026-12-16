// The slides kind, more of the editor (after slides_editor.js, through window.CarlEgidSlideEditor):
//   colours      the toolbar's "Colours and size" popover: the colour (presets) and size (80% .. 152%) of the text box
//                last clicked on the slide (the slide's styles {region: {color, size}}, written as
//                <!-- style: title color=#b91c1c size=2 -->, slides_model) and the slide's own background colour (its
//                text turns light or dark to stay readable; "Theme background" gives the theme's back)
//   sorter       (the button under the strip) every slide in a grid over the editor: drag one (a mouse from anywhere, a finger from its grip) to
//                move it, arrows choose, Alt+arrows move the chosen one, Enter (or a click on the chosen one) opens
//                it, Escape goes back. Every change is one step of the editor's undo.
(function () {
  "use strict";
  var E = window.CarlEgidSlideEditor, Model = window.CarlEgidSlideModel, Office = window.CarlEgidOffice;
  if (!E || !Model || !Office) return;
  var t = Office.t, bar = E.bar, canvas = E.canvas, region = "";
  var COLOURS = [["", "Default colour"], ["#1a1714", "Black"], ["#ffffff", "White"], ["#b91c1c", "Red"], ["#c2410c", "Orange"],
                 ["#15803d", "Green"], ["#1d4ed8", "Blue"], ["#7e22ce", "Purple"], ["#6b7280", "Grey"]];
  var SIZES = [[-2, "80%"], [-1, "90%"], [0, "Default size"], [1, "115%"], [2, "132%"], [3, "152%"]];
  var styleButton = bar.querySelector('[data-act="style"]');

  // ----- a text box's colour and size, the slide's background: one popover from the toolbar ------------------------
  canvas.addEventListener("focusin", function (event) {
    var box = event.target.closest && event.target.closest("[data-region]");
    if (box && box.getAttribute("data-region") !== "image") region = box.getAttribute("data-region");
  });
  function restyle(change) {
    var name = region;
    E.edit(function () {
      var slide = E.current(), styles = slide.styles = slide.styles || {}, style = styles[name] = styles[name] || {};
      change(style);
      if (!style.color) delete style.color;
      if (!style.size) delete style.size;
      if (!Object.keys(style).length) delete styles[name];
    });
  }
  function full(hex) { return hex.length === 4 ? "#" + hex.slice(1).replace(/./g, function (c) { return c + c; }) : hex; }
  function stylePop() {
    var slide = E.current(), name = region && (Model.LAYOUTS()[slide.layout] || []).indexOf(region) >= 0 ? region : "";
    var style = (slide.styles || {})[name] || {};
    E.popover(styleButton, function (box) {
      box.classList.add("sl-style-pop");
      function heading(text) { var h = document.createElement("p"); h.className = "sl-pop-head"; h.textContent = text; box.appendChild(h); }
      function row() { var r = document.createElement("div"); r.className = "sl-pop-row"; box.appendChild(r); return r; }
      heading(t("Text box colour"));
      if (!name) { var why = document.createElement("p"); why.className = "sl-pop-note"; why.textContent = t("Click a text box first"); box.appendChild(why); }
      var swatches = row();
      COLOURS.forEach(function (pair) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "sl-swatch" + (pair[0] ? "" : " sl-swatch-none");
        if (pair[0]) b.style.background = pair[0];
        b.title = t(pair[1]);
        b.setAttribute("aria-label", t(pair[1]));
        b.setAttribute("aria-pressed", (style.color || "") === pair[0] ? "true" : "false");
        b.disabled = !name;
        b.addEventListener("click", function () { restyle(function (s) { s.color = pair[0]; }); stylePop(); });
        swatches.appendChild(b);
      });
      heading(t("Text box size"));
      var sizes = row();
      SIZES.forEach(function (pair) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "sl-size";
        b.textContent = t(pair[1]);
        b.setAttribute("aria-pressed", (style.size || 0) === pair[0] ? "true" : "false");
        b.disabled = !name;
        b.addEventListener("click", function () { restyle(function (s) { s.size = pair[0]; }); stylePop(); });
        sizes.appendChild(b);
      });
      heading(t("Slide background"));
      var back = row(), pick = document.createElement("input");
      pick.type = "color";
      pick.className = "sl-bg-pick";
      pick.value = slide.background ? full(slide.background) : "#ffffff";
      pick.setAttribute("aria-label", t("Slide background"));
      pick.addEventListener("change", function () { var value = pick.value.toLowerCase(); E.edit(function () { E.current().background = value; }); stylePop(); });
      var reset = document.createElement("button");
      reset.type = "button";
      reset.textContent = t("Theme background");
      reset.disabled = !slide.background;
      reset.addEventListener("click", function () { E.edit(function () { E.current().background = ""; }); stylePop(); });
      back.append(pick, reset);
    });
    var first = E.bar.ownerDocument.querySelector(".sl-style-pop button:not([disabled]), .sl-style-pop input");
    if (first) first.focus();
  }
  styleButton.addEventListener("mousedown", function (event) { event.preventDefault(); });     // the text box keeps the focus
  styleButton.addEventListener("click", stylePop);

  // ----- the slide sorter ----------------------------------------------------------------------------------------------
  var sorter = null, chosen = 0, drag = null, sortButton = document.querySelector('.sl-work [data-act="sorter"]');
  function gridItems() { return sorter ? Array.prototype.slice.call(sorter.querySelectorAll(".sl-sort-item")) : []; }
  function paintSorter(focus) {
    var grid = sorter.querySelector(".sl-sort-grid");
    grid.textContent = "";
    E.deck().slides.forEach(function (slide, index) {
      var item = document.createElement("li");
      item.className = "sl-sort-item" + (index === chosen ? " chosen" : "");
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", index === chosen ? "true" : "false");
      item.setAttribute("data-index", String(index));
      item.tabIndex = index === chosen ? 0 : -1;
      var frame = document.createElement("div");
      frame.className = "sl-sort-frame";
      var section = Model.element(document, slide, index, { slideLabel: E.slideLabel });
      section.setAttribute("aria-hidden", "true");
      frame.appendChild(section);
      var grip = document.createElement("span");
      grip.className = "sl-sort-grip";
      grip.textContent = "⠿";
      grip.title = t("Move");
      var number = document.createElement("span");
      number.className = "sl-sort-number";
      number.textContent = String(index + 1);
      item.setAttribute("aria-label", section.getAttribute("aria-label"));
      item.append(frame, number, grip);
      grid.appendChild(item);
    });
    if (focus) { var item = gridItems()[chosen]; if (item) item.focus(); }
  }
  function openSorter() {
    if (sorter) { closeSorter(false); return; }
    chosen = E.at();
    sorter = document.createElement("div");
    sorter.className = "sl-sorter";
    sorter.setAttribute("role", "dialog");
    sorter.setAttribute("aria-label", t("Slide sorter"));
    var head = document.createElement("div");
    head.className = "sl-sort-head";
    var hint = document.createElement("p");
    hint.textContent = t("Drag a slide to move it; Alt+arrows move the selected one; Enter opens it");
    var back = document.createElement("button");
    back.type = "button";
    back.className = "sl-sort-back";
    back.textContent = t("Back to the slide");
    back.addEventListener("click", function () { closeSorter(true); });
    head.append(hint, back);
    var grid = document.createElement("ol");
    grid.className = "sl-sort-grid";
    grid.setAttribute("role", "listbox");
    grid.setAttribute("aria-label", t("Slides"));
    sorter.append(head, grid);
    document.querySelector(".sl-root").appendChild(sorter);
    sortButton.setAttribute("aria-pressed", "true");
    wire(grid);
    paintSorter(true);
  }
  function closeSorter(open) {
    if (!sorter) return;
    sorter.remove();
    sorter = null;
    sortButton.setAttribute("aria-pressed", "false");
    if (open) { E.select(chosen, true); } else sortButton.focus();
  }
  function moveTo(from, to) {
    var count = E.deck().slides.length;
    if (to < 0 || to >= count || from === to) return;
    E.move(from, to);
    chosen = to;
    paintSorter(true);
  }
  function wire(grid) {
    grid.addEventListener("keydown", function (event) {
      var key = event.key, columns = Math.max(1, Math.round(grid.clientWidth / (gridItems()[0] ? gridItems()[0].offsetWidth : 1)));
      var step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columns, ArrowDown: columns }[key];
      if (step !== undefined) {
        event.preventDefault();
        var to = Math.max(0, Math.min(E.deck().slides.length - 1, chosen + step));
        if (event.altKey) moveTo(chosen, to); else { chosen = to; paintSorter(true); }
      } else if (key === "Home" || key === "End") { event.preventDefault(); chosen = key === "Home" ? 0 : E.deck().slides.length - 1; paintSorter(true); }
      else if (key === "Enter" || key === " ") { event.preventDefault(); closeSorter(true); }
    });
    grid.addEventListener("pointerdown", function (event) {
      var item = event.target.closest(".sl-sort-item");
      if (!item || event.button > 0) return;
      if (event.pointerType !== "mouse" && !event.target.closest(".sl-sort-grip")) return;   // a finger scrolls the grid
      drag = { from: +item.getAttribute("data-index"), x: event.clientX, y: event.clientY, moved: false, to: -1, id: event.pointerId };
      item.setPointerCapture(event.pointerId);
    });
    grid.addEventListener("pointermove", function (event) {
      if (!drag || event.pointerId !== drag.id) return;
      if (!drag.moved && Math.abs(event.clientX - drag.x) + Math.abs(event.clientY - drag.y) < 8) return;
      drag.moved = true;
      event.preventDefault();
      gridItems().forEach(function (node) { node.classList.remove("drop-before", "drop-after"); });
      gridItems()[drag.from].classList.add("dragging");
      var under = document.elementFromPoint(event.clientX, event.clientY), target = under && under.closest(".sl-sort-item");
      if (!target) return;
      var box = target.getBoundingClientRect(), index = +target.getAttribute("data-index");
      var after = event.clientX > box.left + box.width / 2;
      target.classList.add(after ? "drop-after" : "drop-before");
      var to = index + (after ? 1 : 0);
      drag.to = to > drag.from ? to - 1 : to;
    });
    grid.addEventListener("pointerup", function (event) {
      if (!drag || event.pointerId !== drag.id) return;
      var done = drag;
      drag = null;
      gridItems().forEach(function (node) { node.classList.remove("drop-before", "drop-after", "dragging"); });
      if (done.moved) { if (done.to >= 0) moveTo(done.from, done.to); return; }
      if (done.from === chosen) closeSorter(true);             // a click on the chosen one opens it
      else { chosen = done.from; paintSorter(true); }
    });
    grid.addEventListener("pointercancel", function () { drag = null; paintSorter(false); });
    grid.addEventListener("dblclick", function (event) {
      var item = event.target.closest(".sl-sort-item");
      if (item) { chosen = +item.getAttribute("data-index"); closeSorter(true); }
    });
  }
  sortButton.addEventListener("click", openSorter);
  document.addEventListener("keydown", function (event) {
    if (sorter && event.key === "Escape") { event.preventDefault(); closeSorter(false); }
  });
  window.CarlEgidSlideTools = { sorter: openSorter, closeSorter: closeSorter };
})();
