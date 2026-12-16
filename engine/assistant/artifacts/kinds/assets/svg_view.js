// The svg kind's viewer (kinds/svg.py inlines it after applice_kit.js). It only moves and sizes the frame around the
// drawing's box (div.svg-view): it never changes the drawing nor that box, the part a live version changes in place
// (live_pages.MORPH_SCOPES), and follows such a change (a MutationObserver: the new size, fitted again when it was).
//   zoom     the buttons, + and -, Ctrl+wheel or a pinch (at the pointer), 0 fits the drawing, 1 shows it at 100%,
//            the level button shows it at 100% too, a double-click switches between fitted and 100% at the pointer
//   pan      a drag (mouse, pen or one finger), the wheel, the arrow keys (Shift: further)
//   behind   a transparent checkerboard, white or dark, behind the drawing's own area
(function () {
  "use strict";
  var Kit = window.CarlEgidKit;
  var MIN = 0.02, MAX = 64, STEP = 1.25, PAD = 24, KEY_PAN = 40;
  var PX = { "": 1, px: 1, pt: 96 / 72, pc: 16, mm: 96 / 25.4, cm: 96 / 2.54, "in": 96 };
  var LENGTH = /^\s*([0-9]*\.?[0-9]+(?:e[+-]?[0-9]+)?)\s*(px|pt|pc|mm|cm|in)?\s*$/i;
  var stage = document.querySelector(".svg-viewer"), frame = stage && stage.querySelector(".svg-frame");
  var box = frame && frame.querySelector(".svg-view"), tools = document.querySelector(".svg-tools");
  if (!box || !box.querySelector("svg") || !tools) return;
  var level = tools.querySelector(".zoom-level"), shown = tools.querySelector(".svg-size");
  Kit.translate(document);

  function length(value) {
    var found = LENGTH.exec(value || "");
    return found ? Number(found[1]) * PX[(found[2] || "").toLowerCase()] : 0;
  }
  // the drawing's own size in CSS px: its width and height, else its viewBox's, else as the browser lays it out;
  // `given` when it has a width and a height of its own (never blown up to fit)
  function measure() {
    var svg = box.querySelector("svg");
    if (!svg) return { w: 300, h: 150, given: false };
    var w = length(svg.getAttribute("width")), h = length(svg.getAttribute("height")), view = null;
    try { view = svg.viewBox && svg.viewBox.baseVal; } catch (error) { view = null; }
    var vw = view && view.width > 0 ? view.width : 0, vh = view && view.height > 0 ? view.height : 0;
    var out = { w: w || vw, h: h || vh, given: w > 0 && h > 0 };
    if (!(out.w > 0 && out.h > 0)) {
      frame.classList.add("measuring");
      var rect = svg.getBoundingClientRect();
      frame.classList.remove("measuring");
      out = { w: Math.max(1, rect.width || 300), h: Math.max(1, rect.height || 150), given: false };
    }
    if (shown) {
      shown.setAttribute("data-width", String(Math.round(out.w * 100) / 100));
      shown.setAttribute("data-height", String(Math.round(out.h * 100) / 100));
      Kit.translate(tools);
    }
    return out;
  }
  var size = measure();
  var view = { x: 0, y: 0, z: 1 }, fitted = true, drag = null, touches = {}, pinch = null;

  function place() {
    frame.style.width = size.w * view.z + "px";
    frame.style.height = size.h * view.z + "px";
    frame.style.transform = "translate(" + view.x + "px," + view.y + "px)";
    if (level) level.textContent = Math.round(view.z * 100) + "%";
  }
  function area() { return { w: stage.clientWidth, h: stage.clientHeight }; }
  function fitScale() {
    var room = area();
    var scale = Math.min((room.w - 2 * PAD) / size.w, (room.h - 2 * PAD) / size.h);
    if (size.given) scale = Math.min(1, scale);   // a drawing with its own width and height is never blown up
    return Math.max(MIN, Math.min(MAX, scale > 0 ? scale : 1));
  }
  function centre(z) {
    var room = area();
    view = { z: z, x: (room.w - size.w * z) / 2, y: (room.h - size.h * z) / 2 };
    place();
  }
  function fit() { fitted = true; centre(fitScale()); }
  function actual(at) { if (at) zoomAt(1 / view.z, at); else { fitted = false; centre(1); } }
  // the zoom by `factor`, the point `at` (stage coordinates, default its centre) staying where it is
  function zoomAt(factor, at) {
    var z = Math.min(MAX, Math.max(MIN, view.z * factor));
    var room = area(), point = at || { x: room.w / 2, y: room.h / 2 };
    view.x = point.x - (point.x - view.x) * z / view.z;
    view.y = point.y - (point.y - view.y) * z / view.z;
    view.z = z;
    fitted = false;
    place();
  }
  function pan(dx, dy) { view.x += dx; view.y += dy; fitted = false; place(); }
  function local(event) {
    var box = stage.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  }

  function background(name) {
    stage.classList.remove("bg-check", "bg-white", "bg-dark");
    stage.classList.add("bg-" + name);
    tools.querySelectorAll(".bg-swatch").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-action") === "bg-" + name));
    });
  }

  tools.addEventListener("click", function (event) {
    var button = event.target.closest("[data-action]"), action = button && button.getAttribute("data-action");
    if (action === "zoom-in") zoomAt(STEP);
    else if (action === "zoom-out") zoomAt(1 / STEP);
    else if (action === "zoom-actual") actual();
    else if (action === "fit") fit();
    else if (action && action.indexOf("bg-") === 0) background(action.slice(3));
  });

  stage.addEventListener("wheel", function (event) {
    event.preventDefault();
    var unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? area().h : 1;
    if (event.ctrlKey || event.metaKey) zoomAt(Math.exp(-event.deltaY * unit * 0.0025), local(event));
    else if (event.shiftKey && !event.deltaX) pan(-event.deltaY * unit, 0);
    else pan(-event.deltaX * unit, -event.deltaY * unit);
  }, { passive: false });

  stage.addEventListener("dblclick", function (event) {
    if (Math.abs(view.z - 1) < 0.001) fit(); else actual(local(event));
  });

  // one pointer drags, two pinch (and pan by their middle)
  function pair() {
    var ids = Object.keys(touches);
    if (ids.length < 2) return null;
    var a = touches[ids[0]], b = touches[ids[1]];
    return { gap: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }
  stage.addEventListener("pointerdown", function (event) {
    if (event.pointerType === "mouse" && event.button !== 0 && event.button !== 1) return;
    touches[event.pointerId] = local(event);
    try { stage.setPointerCapture(event.pointerId); } catch (error) { /* a synthetic pointer */ }
    var both = pair();
    if (both) { drag = null; pinch = both; stage.classList.remove("dragging"); return; }
    drag = { x: touches[event.pointerId].x, y: touches[event.pointerId].y, id: event.pointerId };
    stage.classList.add("dragging");
    if (event.button === 1) event.preventDefault();
  });
  stage.addEventListener("pointermove", function (event) {
    if (!touches[event.pointerId]) return;
    var point = local(event);
    touches[event.pointerId] = point;
    if (pinch) {
      var now = pair();
      if (!now) return;
      pan(now.x - pinch.x, now.y - pinch.y);
      zoomAt(now.gap / pinch.gap, now);
      pinch = now;
    } else if (drag && drag.id === event.pointerId) {
      pan(point.x - drag.x, point.y - drag.y);
      drag.x = point.x;
      drag.y = point.y;
    }
  });
  function lift(event) {
    delete touches[event.pointerId];
    if (pinch && !pair()) pinch = null;
    if (drag && drag.id === event.pointerId) drag = null;
    if (!drag) stage.classList.remove("dragging");
  }
  stage.addEventListener("pointerup", lift);
  stage.addEventListener("pointercancel", lift);

  document.addEventListener("keydown", function (event) {
    var tag = event.target && event.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.altKey) return;
    var command = event.ctrlKey || event.metaKey, step = event.shiftKey ? KEY_PAN * 5 : KEY_PAN, done = true;
    if (event.key === "+" || event.key === "=") zoomAt(STEP);
    else if (event.key === "-" || event.key === "_") zoomAt(1 / STEP);
    else if (command) done = false;                              // Ctrl+0 / Ctrl+1 stay the browser's
    else if (event.key === "0") fit();
    else if (event.key === "1") actual();
    else if (event.key === "ArrowLeft") pan(step, 0);
    else if (event.key === "ArrowRight") pan(-step, 0);
    else if (event.key === "ArrowUp") pan(0, step);
    else if (event.key === "ArrowDown") pan(0, -step);
    else done = false;
    if (done) event.preventDefault();
  });

  window.addEventListener("resize", function () { if (fitted) fit(); });
  if (window.MutationObserver) {                   // a live version changed the drawing in place
    new MutationObserver(function () {
      var now = measure();
      if (now.w === size.w && now.h === size.h && now.given === size.given) return;
      size = now;
      if (fitted) fit(); else place();
    }).observe(box, { childList: true, subtree: true, attributes: true, attributeFilter: ["width", "height", "viewBox"] });
  }
  fit();
})();
