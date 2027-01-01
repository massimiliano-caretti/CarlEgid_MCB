// The document kind, find and replace (Ctrl+F, Ctrl+H; the toolbar's magnifier): the matches counted ("2 of 5")
// and painted with the CSS Custom Highlight API (the text itself is never wrapped), match case and whole word,
// Enter / Shift+Enter next / previous, Esc closes. Replace and Replace all only while editing; each replacement is a
// native edit (insertText keeps the formatting around it), and Replace all is undone in one step (the editor's
// group()). A match never crosses a block (a paragraph, a heading, a list item, a table cell). Needs doc_editor.js.
(function (root) {
  "use strict";
  var E = root.CarlEgidDocEditor;
  if (!E) return;
  var t = E.t, doc = E.doc, panel = null, matches = [], at = -1, busy = false, painted = typeof CSS !== "undefined" && CSS.highlights && typeof Highlight === "function";
  var BLOCK = /^(P|H[1-6]|LI|TD|TH|PRE|BLOCKQUOTE|DIV|MAIN|SECTION|NAV|UL|OL|TABLE|TR)$/;

  function blockOf(node) {
    for (var n = node.parentNode; n && n !== doc; n = n.parentNode) if (BLOCK.test(n.nodeName)) return n;
    return doc;
  }
  // the text runs of the document: per block, its text nodes and their text joined
  function runs() {
    var out = [], current = null, walker = document.createTreeWalker(doc, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) { return n.parentNode.closest("script,style,.fn-back") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT; }
    });
    while (walker.nextNode()) {
      var node = walker.currentNode, block = blockOf(node);
      if (!current || current.block !== block) { current = { block: block, nodes: [], starts: [], text: "" }; out.push(current); }
      current.nodes.push(node);
      current.starts.push(current.text.length);
      current.text += node.nodeValue;
    }
    return out;
  }
  function point(run, offset, end) {
    for (var i = run.nodes.length - 1; i >= 0; i--) {
      if (run.starts[i] < offset || (run.starts[i] === offset && !end) || i === 0) return [run.nodes[i], offset - run.starts[i]];
    }
    return [run.nodes[0], 0];
  }
  function pattern(query, options) {
    var body = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (options.word) body = "(?<![\\p{L}\\p{N}_])" + body + "(?![\\p{L}\\p{N}_])";
    return new RegExp(body, "gu" + (options.matchCase ? "" : "i"));
  }
  function search() {
    matches = [];
    var query = panel ? panel.query.value : "";
    if (query) {
      var re = pattern(query, { matchCase: panel.matchCase.checked, word: panel.word.checked });
      runs().forEach(function (run) {
        re.lastIndex = 0;
        var m;
        while ((m = re.exec(run.text))) {
          if (!m[0].length) { re.lastIndex++; continue; }
          var r = document.createRange(), a = point(run, m.index, false), b = point(run, m.index + m[0].length, true);
          r.setStart(a[0], a[1]);
          r.setEnd(b[0], b[1]);
          matches.push(r);
        }
      });
    }
    if (at >= matches.length) at = matches.length - 1;
    if (at < 0 && matches.length) at = 0;
    paint();
  }
  function paint() {
    if (painted) {
      var all = new Highlight();
      matches.forEach(function (r, i) { if (i !== at) all.add(r); });
      CSS.highlights.set("doc-find", all);
      if (matches[at]) CSS.highlights.set("doc-find-current", new Highlight(matches[at])); else CSS.highlights.delete("doc-find-current");
    }
    if (!panel) return;
    panel.count.textContent = !panel.query.value ? "" : matches.length ? t("{current} of {total}", { current: at + 1, total: matches.length }) : t("No matches");
    var none = !matches.length, reading = !E.editing();
    panel.prev.disabled = panel.next.disabled = none;
    panel.one.disabled = panel.all.disabled = none || reading;
  }
  function show(index) {
    if (!matches.length) return;
    at = (index + matches.length) % matches.length;
    paint();
    var r = matches[at], rect = r.getBoundingClientRect();
    if (!painted || E.editing()) { var s = root.getSelection(); s.removeAllRanges(); s.addRange(r); }
    if (rect.top < 80 || rect.bottom > root.innerHeight - 20) root.scrollBy(0, rect.top - root.innerHeight / 3);
  }
  function replaceOne() {
    if (!E.editing() || !matches[at]) return;
    var s = root.getSelection(), keep = at;
    doc.focus();
    s.removeAllRanges();
    s.addRange(matches[at]);
    busy = true;
    document.execCommand("insertText", false, panel.replace.value);
    busy = false;
    E.changed();
    search();
    show(Math.min(keep, matches.length - 1));
  }
  function replaceAll() {
    if (!E.editing() || !matches.length) return;
    var s = root.getSelection(), n = 0, text = panel.replace.value, list = matches.slice();
    doc.focus();
    busy = true;
    for (var i = list.length - 1; i >= 0; i--) {          // from the end: the ranges before stay where they were
      s.removeAllRanges();
      s.addRange(list[i]);
      document.execCommand("insertText", false, text);
      n++;
    }
    busy = false;
    E.changed();
    E.group(n);
    at = -1;
    search();
    panel.count.textContent = t("Replaced {count}", { count: n });
  }

  function control(tag, cls, label) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (label) { el.setAttribute("aria-label", label); el.title = label; }
    return el;
  }
  function toggle(text, label) {
    var wrap = control("label", "find-opt"), box = document.createElement("input"), mark = document.createElement("span");
    box.type = "checkbox";
    mark.textContent = text;
    wrap.title = label;
    box.setAttribute("aria-label", label);
    wrap.append(box, mark);
    box.addEventListener("change", function () { at = 0; search(); });
    return { wrap: wrap, box: box };
  }
  function button(text, label, run) {
    var b = control("button", "", label);
    b.type = "button";
    b.textContent = text;
    b.addEventListener("click", run);
    return b;
  }
  function build() {
    var box = control("div", "doc-find"), row1 = control("div", "find-row"), row2 = control("div", "find-row find-replace");
    box.setAttribute("role", "search");
    box.setAttribute("aria-label", t("Find and replace"));
    var query = control("input", "", t("Find")), replace = control("input", "", t("Replace with"));
    query.type = replace.type = "text";
    query.placeholder = t("Find");
    replace.placeholder = t("Replace with");
    var count = control("span", "find-count");
    count.setAttribute("aria-live", "polite");
    var matchCase = toggle("Aa", t("Match case")), word = toggle("ab|", t("Whole words only"));
    var prev = button("↑", t("Previous match"), function () { show(at - 1); });
    var next = button("↓", t("Next match"), function () { show(at + 1); });
    var close = button("×", t("Close"), hide);
    var one = button(t("Replace"), t("Replace"), replaceOne), all = button(t("Replace all"), t("Replace all"), replaceAll);
    row1.append(query, count, matchCase.wrap, word.wrap, prev, next, close);
    row2.append(replace, one, all);
    box.append(row1, row2);
    document.body.appendChild(box);
    query.addEventListener("input", function () { at = 0; search(); });
    box.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { event.preventDefault(); hide(); }
      else if (event.key === "Enter" && event.target === query) { event.preventDefault(); show(at + (event.shiftKey ? -1 : 1)); }
      else if (event.key === "Enter" && event.target === replace) { event.preventDefault(); if (event.ctrlKey || event.metaKey) replaceAll(); else replaceOne(); }
    });
    return { box: box, query: query, replace: replace, count: count, matchCase: matchCase.box, word: word.box,
             prev: prev, next: next, one: one, all: all, row2: row2 };
  }
  function open(withReplace) {
    if (!panel) panel = build();
    panel.box.hidden = false;
    panel.row2.hidden = !(withReplace || E.editing());
    var s = root.getSelection(), picked = s.rangeCount && !s.isCollapsed && doc.contains(s.anchorNode) ? s.toString() : "";
    if (picked && picked.length < 200 && picked.indexOf("\n") < 0) panel.query.value = picked;
    search();
    (withReplace && panel.query.value ? panel.replace : panel.query).focus();
    panel.query.select();
  }
  function hide() {
    if (!panel || panel.box.hidden) return;
    panel.box.hidden = true;
    matches = [];
    if (painted) { CSS.highlights.delete("doc-find"); CSS.highlights.delete("doc-find-current"); }
    if (E.editing()) doc.focus();
  }
  document.addEventListener("keydown", function (event) {
    var ctrl = event.ctrlKey || event.metaKey, key = event.key.toLowerCase();
    if (!ctrl || event.altKey) return;
    if (key === "f" && !event.shiftKey) { event.preventDefault(); open(false); }
    else if (key === "h" && E.editing()) { event.preventDefault(); open(true); }
  });
  E.act("find", function () { open(E.editing()); });
  E.on("changed", function () { if (panel && !panel.box.hidden && !busy) search(); });
  E.on("editing", function (on) { if (panel && !panel.box.hidden) { panel.row2.hidden = !on; paint(); } });
  root.CarlEgidDocFind = { open: open, hide: hide, count: function () { return matches.length; } };
})(window);
