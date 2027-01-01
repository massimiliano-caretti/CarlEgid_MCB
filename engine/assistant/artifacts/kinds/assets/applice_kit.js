// The small toolkit the pages of the concept map, timeline, form and board kinds share (kinds/conceptmap.py,
// timeline.py, form.py, board.py inline it before their own script). It never builds markup from text.
//   CarlEgidKit.t(text, params)       a label in the page's language (the #carlegid-texts island), {name} filled in
//   CarlEgidKit.translate(scope)      every [data-t] / [data-t-label] / [data-t-title] under scope, translated
//   CarlEgidKit.lang()                the language for numbers and dates (the page's, else the browser's)
//   CarlEgidKit.reduced()             true when the viewer asked for reduced motion
//   CarlEgidKit.serial(write)         a save function that runs one write at a time, the newest value last
//   CarlEgidKit.say(node, text)       a polite announcement for screen readers (a live region)
//   CarlEgidKit.found(answer)         the value of a storage / db answer ({found, value} or {found, document})
//   CarlEgidKit.hash(text)            a short, stable hash (ids of the cards and nodes)
//   CarlEgidKit.downloadable()        false in a frame whose sandbox starts no download (the interface says so:
//                                     #carlegid-downloads=off, runtime/bridge.py); the page then says so, never "downloaded"
//   CarlEgidKit.download(name, blob)  the file saved by the browser; false (nothing done) where downloadable() is false
(function (root) {
  "use strict";
  var texts = {};
  try {
    var island = document.getElementById("carlegid-texts");
    var all = island ? JSON.parse(island.textContent || "{}") : {};
    var code = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
    texts = all[code] || {};
  } catch (error) { texts = {}; }

  function t(text, params) {
    var out = texts[text] || text;
    return out.replace(/\{(\w+)\}/g, function (whole, name) {
      return params && Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole;
    });
  }

  function translate(scope) {
    (scope || document).querySelectorAll("[data-t],[data-t-label],[data-t-title]").forEach(function (node) {
      if (node.hasAttribute("data-t")) node.textContent = t(node.getAttribute("data-t"), node.dataset);
      if (node.hasAttribute("data-t-label")) node.setAttribute("aria-label", t(node.getAttribute("data-t-label")));
      if (node.hasAttribute("data-t-title")) node.title = t(node.getAttribute("data-t-title"));
    });
  }

  function lang() {
    var given = document.documentElement.getAttribute("data-lang") || navigator.language || "en";
    try { return Intl.NumberFormat.supportedLocalesOf([given]).length ? given : "en"; } catch (error) { return "en"; }
  }

  function reduced() {
    return !!(root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  // One write at a time and the newest value last: two writes at once could land in either order
  function serial(write) {
    var busy = false, waiting = null;
    function run(value) {
      busy = true;
      Promise.resolve().then(function () { return write(value); }).then(null, function () { return null; }).then(function () {
        busy = false;
        if (waiting) { var next = waiting.value; waiting = null; run(next); }
      });
    }
    return function (value) { if (busy) waiting = { value: value }; else run(value); };
  }

  function say(node, text) {
    if (!node) return;
    node.textContent = "";
    setTimeout(function () { node.textContent = text; }, 30);
  }

  function found(answer) {
    if (!answer || typeof answer !== "object") return answer === undefined ? null : answer;
    if ("document" in answer) return answer.found === false || !answer.document ? null : answer.document;
    if ("found" in answer) return answer.found ? answer.value : null;
    return answer;
  }

  function hash(text) {
    var h = 2166136261;
    var s = String(text);
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return h.toString(36);
  }

  function downloadable() {
    var g = root.carlegid;
    if (g && g.downloads === false) return false;
    return !/(^#|&)carlegid-downloads=off(?=&|$)/.test(root.location.hash || "");
  }

  function download(name, blob) {
    if (!downloadable()) return false;
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
    return true;
  }

  translate(document);
  root.CarlEgidKit = { t: t, translate: translate, lang: lang, reduced: reduced, serial: serial, say: say,
                       found: found, hash: hash, downloadable: downloadable, download: download };
})(window);
