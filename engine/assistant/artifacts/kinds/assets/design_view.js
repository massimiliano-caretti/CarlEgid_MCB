// The design kind, the view of the canvas: zoom (Ctrl+wheel or a trackpad pinch at the pointer, two fingers, the
// toolbar's buttons, the keys + - 0) and pan (the wheel, Space+drag, the middle button, two fingers). The canvas sits
// on a pasteboard; the view is the SVG's viewBox, so design.js keeps reading points with getScreenCTM.
//
//   CarlEgidDesignView.attach(svg, design, hooks{cancel(), changed()}) -> {apply(), fit(whole), reset(), zoom(factor),
//                                                    scale(), busy(), panning()}
//   scale()   screen px per design unit (handles and outlines are drawn at a steady size with it)
//   busy()    two fingers are on the canvas (design.js drops its own drag meanwhile)
(function (root) {
  "use strict";
  var MIN = 0.05, MAX = 16, MARGIN = 0.92;

  function attach(svg, design, hooks) {
    var view = { x: 0, y: 0, z: 1 }, space = false, pan = null, touches = {}, pinch = null, fitted = "first";
    var level = document.querySelector(".design-bar .zoom-level");

    function size() { return { w: svg.clientWidth || 1, h: svg.clientHeight || 1 }; }
    function apply() {
      var s = size();
      svg.setAttribute("viewBox", [view.x, view.y, s.w / view.z, s.h / view.z].map(function (n) { return Math.round(n * 100) / 100; }).join(" "));
      if (level) level.textContent = Math.round(view.z * 100) + "%";
      hooks.changed();
    }
    // the first view by readable_view.js: the whole canvas when its text can be read so, else the text at a readable
    // size from the canvas's top-left corner; `whole` (the Fit button, the key 0): the whole canvas, however small
    function fit(whole) {
      var s = size(), Readable = root.CarlEgidReadableView;
      var text = Readable.mainText(design.shapes.map(function (shape) {
        return { size: shape.type === "text" ? shape.size : 0, chars: String(shape.text || "").length };
      }));
      var made = Readable.view({ x: 0, y: 0, w: design.width, h: design.height }, s, {
        text: text, pad: Math.min(s.w, s.h) * (1 - MARGIN) / 2, min: MIN, max: MAX, limit: MAX, whole: whole });
      view = { z: made.z, x: -made.x / made.z, y: -made.y / made.z };
      fitted = whole ? "whole" : "first";
      apply();
    }
    // the factor about a point of the screen (the centre when none): that point stays where it is
    function zoom(factor, clientX, clientY) {
      var r = svg.getBoundingClientRect(), z = Math.max(MIN, Math.min(MAX, view.z * factor));
      var px = (clientX === undefined ? r.left + r.width / 2 : clientX) - r.left, py = (clientY === undefined ? r.top + r.height / 2 : clientY) - r.top;
      var wx = view.x + px / view.z, wy = view.y + py / view.z;
      view = { z: z, x: wx - px / z, y: wy - py / z };
      fitted = false;
      apply();
    }
    function reset() { zoom(1 / view.z); }

    svg.addEventListener("wheel", function (event) {
      event.preventDefault();
      if (event.ctrlKey || event.metaKey) zoom(Math.exp(-event.deltaY * 0.0025), event.clientX, event.clientY);
      else { view.x += event.deltaX / view.z; view.y += event.deltaY / view.z; fitted = false; apply(); }
    }, { passive: false });

    // pointers first (capture): a pan or a pinch takes the event before design.js sees it
    function twoFingers(event, phase) {
      if (event.pointerType !== "touch") return false;
      if (phase === "down") touches[event.pointerId] = { x: event.clientX, y: event.clientY };
      else if (phase === "move" && touches[event.pointerId]) touches[event.pointerId] = { x: event.clientX, y: event.clientY };
      else if (phase === "up") delete touches[event.pointerId];
      var ids = Object.keys(touches);
      if (ids.length < 2) { var was = Boolean(pinch); pinch = null; return was; }
      var a = touches[ids[0]], b = touches[ids[1]], mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, span = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      if (!pinch) { hooks.cancel(); pinch = { mid: mid, span: span }; return true; }
      view.x -= (mid.x - pinch.mid.x) / view.z;
      view.y -= (mid.y - pinch.mid.y) / view.z;
      zoom(span / pinch.span, mid.x, mid.y);
      pinch = { mid: mid, span: span };
      return true;
    }
    svg.addEventListener("pointerdown", function (event) {
      if (twoFingers(event, "down")) { event.stopImmediatePropagation(); return; }
      if (event.button === 1 || space) {
        event.preventDefault();
        event.stopImmediatePropagation();
        pan = { sx: event.clientX, sy: event.clientY, x: view.x, y: view.y };
        svg.classList.add("panning");
        try { svg.setPointerCapture(event.pointerId); } catch (error) { /* a synthetic pointer */ }
      }
    }, true);
    svg.addEventListener("pointermove", function (event) {
      if (twoFingers(event, "move")) { event.stopImmediatePropagation(); return; }
      if (!pan) return;
      event.stopImmediatePropagation();
      view.x = pan.x - (event.clientX - pan.sx) / view.z;
      view.y = pan.y - (event.clientY - pan.sy) / view.z;
      fitted = false;
      apply();
    }, true);
    function up(event) {
      if (twoFingers(event, "up")) { event.stopImmediatePropagation(); return; }
      if (!pan) return;
      event.stopImmediatePropagation();
      pan = null;
      svg.classList.remove("panning");
    }
    svg.addEventListener("pointerup", up, true);
    svg.addEventListener("pointercancel", up, true);
    // Space held pans: over the canvas whatever has the focus (a toolbar button just clicked lets it go), elsewhere
    // only when no control has it
    var over = false;
    svg.addEventListener("pointerenter", function () { over = true; });
    svg.addEventListener("pointerleave", function () { over = false; });
    document.addEventListener("keydown", function (event) {
      var tag = event.target.tagName;
      if (event.key !== " " || tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
      if (tag === "BUTTON" && !over) return;
      if (tag === "BUTTON") event.target.blur();
      space = true;
      svg.classList.add("pan-ready");
      event.preventDefault();
    });
    document.addEventListener("keyup", function (event) { if (event.key === " ") { space = false; svg.classList.remove("pan-ready"); } });
    root.addEventListener("resize", function () { if (fitted) fit(fitted === "whole"); else apply(); });
    // a print shows the whole canvas, as the static page does
    root.addEventListener("beforeprint", function () { svg.setAttribute("viewBox", "0 0 " + design.width + " " + design.height); });
    root.addEventListener("afterprint", apply);

    return { apply: apply, fit: fit, reset: reset, zoom: zoom, scale: function () { return view.z; },
             busy: function () { return Boolean(pinch); }, panning: function () { return Boolean(pan) || space; } };
  }

  root.CarlEgidDesignView = { attach: attach };
})(window);
