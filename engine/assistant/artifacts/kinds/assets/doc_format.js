// The document kind, text colour, highlight colour and alignment (needs doc_markup.js and doc_editor.js; in
// _build/document-format.<sha>.js after doc_markup.js and md_convert.js, with doc_format.css and its labels,
// window.CarlEgidDemandTexts, which the editor loads at the first Edit or before a Save / .md download: until then
// the toolbar's colour and alignment buttons are off):
//   colours     "Text colour" and "Highlight colour" open a small menu: the presets (doc_markup.PRESETS, readable in
//               both themes), Automatic / No colour, and a custom colour; arrow keys move between the swatches,
//               Escape goes back to the text. The selection gets the browser's own foreColor / hiliteColor (one
//               native edit: Ctrl+Z undoes it); saved as <span style="color: #.."> (md_convert.js)
//   alignment   left / centre / right / justify on the paragraphs and headings of the selection (Ctrl+Shift+L / E /
//               R / J, Google Docs' keys, or Alt+Shift+L / E / R / J, which Chrome never claims), the button of
//               the caret's alignment pressed; not in a list, a table or a code block (the
//               Markdown keeps a table column's alignment, a list item's has no place)
//   dark theme  every coloured element carries its variants as --tc-light / --tc-dark / --hl-light / --hl-dark
//               (doc_markup.variants, as the engine renders them): the page's CSS shows the one of its theme
// It never builds markup from text.
(function (root) {
  "use strict";
  var E = root.CarlEgidDocEditor, M = root.CarlEgidDocMarkup;
  if (!E || !M) return;
  var doc = E.doc, bar = E.bar;
  var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
  var own = (root.CarlEgidDemandTexts || {})[lang] || {};
  function t(label) { return own[label] || E.t(label); }
  var NAMES = { grey: "Grey", red: "Red", orange: "Orange", yellow: "Yellow", green: "Green", teal: "Teal", blue: "Blue",
                purple: "Purple", pink: "Pink" };
  var COMMANDS = { left: "justifyLeft", center: "justifyCenter", right: "justifyRight", justify: "justifyFull" };
  var KEYS = { l: "left", e: "center", r: "right", j: "justify" };
  var CODES = { KeyL: "left", KeyE: "center", KeyR: "right", KeyJ: "justify" };  // Option+Shift+letter on a Mac
  var last = { text: null, fill: null };

  // ----- the variants each theme shows ----------------------------------------------------------------------------
  function setVar(el, name, value) {
    if ((el.style.getPropertyValue(name) || "").trim() === (value || "")) return;
    if (value) el.style.setProperty(name, value); else el.style.removeProperty(name);
  }
  function decorate() {
    doc.querySelectorAll('[style*="color"]').forEach(function (el) {
      var found = M.style(el.getAttribute("style") || ""), text = /(?:^|; )color: (#[0-9a-f]{6})/.exec(found);
      var fill = /background-color: (#[0-9a-f]{6})/.exec(found);
      var tv = text ? M.variants(text[1], false) : null, fv = fill ? M.variants(fill[1], true) : null;
      setVar(el, "--tc-light", tv && tv[0] !== text[1] ? tv[0] : "");
      setVar(el, "--tc-dark", tv ? tv[1] : "");
      setVar(el, "--hl-light", fv && fv[0] !== fill[1] ? fv[0] : "");
      setVar(el, "--hl-dark", fv ? fv[1] : "");
    });
  }

  // ----- colours --------------------------------------------------------------------------------------------------
  function dark() {
    var theme = document.documentElement.getAttribute("data-theme");
    return theme === "dark" || (theme !== "light" && !!(root.matchMedia && root.matchMedia("(prefers-color-scheme: dark)").matches));
  }
  function paint(kind, hex) {
    var r = E.range();
    if (!r || r.collapsed) return;
    doc.focus();
    E.restoreRange();
    document.execCommand("styleWithCSS", false, true);
    document.execCommand(kind === "text" ? "foreColor" : "hiliteColor", false, hex || (kind === "text" ? "inherit" : "transparent"));
    document.execCommand("styleWithCSS", false, false);
    E.changed();
    if (hex) {
      last[kind] = hex;
      var b = bar.querySelector(kind === "text" ? '[data-act="text-colour"]' : '[data-act="fill-colour"]');
      if (b) b.style.setProperty("--doc-last", M.variants(hex, kind === "fill")[dark() ? 1 : 0]);
    }
  }
  function swatch(kind, hex, label) {
    var b = document.createElement("button"), shown = M.variants(hex, kind === "fill");
    b.type = "button";
    b.className = "doc-swatch";
    b.setAttribute("aria-label", label);
    b.title = label;
    b.style.setProperty("--sw-light", shown[0]);
    b.style.setProperty("--sw-dark", shown[1]);
    if (last[kind] === hex) b.setAttribute("aria-current", "true");
    b.addEventListener("click", function () { E.closePop(); paint(kind, hex); });
    return b;
  }
  function colourPop(kind, anchor) {
    E.popover(anchor, function (p) {
      p.classList.add("doc-colour-pop");
      p.setAttribute("role", "dialog");
      p.setAttribute("aria-label", t(kind === "text" ? "Text colour" : "Highlight colour"));
      var none = document.createElement("button");
      none.type = "button";
      none.className = "doc-colour-none";
      none.textContent = t(kind === "text" ? "Automatic" : "No colour");
      none.addEventListener("click", function () { E.closePop(); paint(kind, null); });
      var grid = document.createElement("div");
      grid.className = "doc-swatches";
      grid.setAttribute("role", "group");
      Object.keys(M.PRESETS).forEach(function (name) {
        grid.appendChild(swatch(kind, M.PRESETS[name][kind === "text" ? 0 : 2], t(NAMES[name] || name)));
      });
      var custom = document.createElement("label"), picker = document.createElement("input");
      custom.className = "doc-colour-custom";
      picker.type = "color";
      picker.value = last[kind] || (kind === "text" ? "#c5221f" : "#fef7c3");
      custom.append(picker, document.createTextNode(t("Custom colour")));
      picker.addEventListener("change", function () { var hex = M.color(picker.value, kind === "fill"); E.closePop(); if (hex) paint(kind, hex); });
      p.append(none, grid, custom);
      p.addEventListener("keydown", function (event) {
        if (event.key === "Escape") { event.preventDefault(); E.closePop(); doc.focus(); E.restoreRange(); return; }
        var all = Array.prototype.slice.call(grid.children), at = all.indexOf(document.activeElement);
        var step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 3, ArrowUp: -3 }[event.key];
        if (at < 0 || !step) return;
        event.preventDefault();
        all[(at + step + all.length) % all.length].focus();
      });
    });
    var grid = document.querySelector(".doc-colour-pop .doc-swatches");             // the current colour, or the first
    if (grid) (grid.querySelector('[aria-current="true"]') || grid.firstChild).focus();
  }

  // ----- alignment ------------------------------------------------------------------------------------------------
  function alignable() {
    var s = root.getSelection(), block = s.rangeCount ? E.blockOf(s.anchorNode) : null;
    return !block || !(block.closest("li, td, th, pre") && doc.contains(block));
  }
  function alignTo(how) {
    if (!alignable()) return;
    E.command(COMMANDS[how]);
    state();
  }
  function state() {
    if (!E.editing()) return;
    var s = root.getSelection(), block = s.rangeCount && doc.contains(s.anchorNode) ? E.blockOf(s.anchorNode) : null;
    var how = block ? getComputedStyle(block).textAlign : "left", ok = alignable();
    how = how === "center" ? "center" : how === "right" || how === "end" ? "right" : how === "justify" ? "justify" : "left";
    bar.querySelectorAll("[data-align]").forEach(function (b) {
      b.setAttribute("aria-pressed", ok && b.getAttribute("data-align") === how ? "true" : "false");
      b.disabled = !ok;
    });
  }

  doc.addEventListener("keydown", function (event) {
    var ctrl = event.ctrlKey || event.metaKey;
    if (!E.editing() || !event.shiftKey || ctrl === event.altKey) return;       // Ctrl+Shift or Alt+Shift, not both
    var how = KEYS[String(event.key || "").toLowerCase()] || (event.altKey && CODES[event.code]);
    if (!how) return;
    event.preventDefault();
    alignTo(how);
  });
  document.addEventListener("selectionchange", function () { if (E.editing()) state(); });
  bar.querySelectorAll("[data-align]").forEach(function (b) {
    E.act(b.getAttribute("data-act"), function () { alignTo(b.getAttribute("data-align")); });
  });
  E.act("text-colour", function (b) { colourPop("text", b); });
  E.act("fill-colour", function (b) { colourPop("fill", b); });
  E.on("changed", decorate);
  E.on("editing", function (on) { if (on) { decorate(); state(); } });
  bar.querySelectorAll('[data-act="text-colour"], [data-act="fill-colour"], [data-align]').forEach(function (b) { b.disabled = false; });
  if (E.editing()) { decorate(); state(); }
  root.CarlEgidDocFormat = { decorate: decorate, align: alignTo, paint: paint };
})(window);
