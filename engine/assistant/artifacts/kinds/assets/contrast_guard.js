/*
 * Readable text, always (kinds/react.py appends this to every React AppliCE page).
 *
 * A model writes fixed colours: a light box (#f5f5f5, #eef2ff, white) whose text it leaves to the page, and the page's
 * dark theme then gives that text its light ink: light on light, unreadable (live 2026-12-14, a slope-intercept page).
 * This guard measures, it does not guess: for every element with text of its own (and every field), the contrast
 * between its colour and the first opaque background behind it (WCAG relative luminance). Below MIN it sets the
 * element's colour to the near-black or near-white that reads best on that background, and nothing else.
 *   - It runs after each render (a MutationObserver, once per frame) and again from scratch when the theme changes
 *     (the viewer's "carlegid-theme" event, the system's prefers-color-scheme): what it changed is put back first.
 *   - SVG (charts: fill, not color), background images and gradients, and colours it cannot read are left alone.
 *   - At most MAX elements a pass: a page that large is not a hand-written component.
 */
(function () {
  "use strict";
  var MIN = 3, MAX = 4000, INK_DARK = "#111111", INK_LIGHT = "#f5f5f5";
  var FIELDS = { INPUT: 1, TEXTAREA: 1, SELECT: 1, BUTTON: 1 };
  var changed = new Map();          // element -> its own inline colour before the guard (""= none)
  var queued = false;

  function rgba(text) {
    var m = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/.exec(String(text || ""));
    if (!m) return null;
    var a = m[4] === undefined ? 1 : (m[4].slice(-1) === "%" ? parseFloat(m[4]) / 100 : parseFloat(m[4]));
    return [+m[1], +m[2], +m[3], a];
  }

  function luminance(c) {
    var v = [c[0], c[1], c[2]].map(function (x) {
      x /= 255;
      return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
  }

  function contrast(a, b) {
    var x = luminance(a), y = luminance(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  }

  /** The first opaque background behind el (null: an image or a gradient is in the way, or nothing readable). */
  function backgroundOf(el) {
    for (var node = el; node && node.nodeType === 1; node = node.parentElement) {
      var style = getComputedStyle(node);
      if (style.backgroundImage && style.backgroundImage !== "none") return null;
      var colour = rgba(style.backgroundColor);
      if (colour && colour[3] >= 0.5) return colour;
    }
    var root = rgba(getComputedStyle(document.documentElement).backgroundColor);
    return root && root[3] >= 0.5 ? root : null;
  }

  function hasOwnText(el) {
    if (FIELDS[el.tagName]) return true;
    for (var child = el.firstChild; child; child = child.nextSibling) {
      if (child.nodeType === 3 && /\S/.test(child.nodeValue)) return true;
    }
    return false;
  }

  function check(el) {
    if (!hasOwnText(el) || (el.closest && el.closest("svg"))) return;
    var back = backgroundOf(el);
    var ink = rgba(getComputedStyle(el).color);
    if (!back || !ink || ink[3] < 0.5) return;
    if (contrast(ink, back) >= MIN) return;
    var dark = [17, 17, 17, 1], light = [245, 245, 245, 1];
    if (!changed.has(el)) changed.set(el, el.style.getPropertyValue("color"));
    el.style.setProperty("color", contrast(dark, back) >= contrast(light, back) ? INK_DARK : INK_LIGHT);
  }

  function pass() {
    queued = false;
    var all = document.body ? document.body.getElementsByTagName("*") : [];
    for (var i = 0; i < all.length && i < MAX; i += 1) check(all[i]);
  }

  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(pass);
  }

  function again() {                 // a new theme: the guard's own colours out, then measured from scratch
    changed.forEach(function (before, el) {
      if (before) el.style.setProperty("color", before); else el.style.removeProperty("color");
    });
    changed.clear();
    schedule();
  }

  function start() {
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["style", "class"] });
    window.addEventListener("carlegid-theme", again);
    var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    if (media && media.addEventListener) media.addEventListener("change", again);
    new MutationObserver(again).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    schedule();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
