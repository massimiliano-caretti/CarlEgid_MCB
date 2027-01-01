// The tracker kind's page (kinds/tracker.py). The list is drawn by the kind, already escaped; this script only
// filters it by status (the chips), searches the text, the id and the number (with highlights), keeps the index's
// counts, folds the index on a phone and translates the labels (the #carlegid-texts island, English when missing).
// It never builds markup from text: highlights are made with DOM nodes.
(function () {
  "use strict";
  var texts = {};
  try {
    var island = document.getElementById("carlegid-texts");
    var all = island ? JSON.parse(island.textContent || "{}") : {};
    var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
    texts = all[lang] || {};
  } catch (error) { texts = {}; }

  function t(text, params) {
    var out = texts[text] || text;
    return out.replace(/\{(\w+)\}/g, function (whole, name) { return params && name in params ? String(params[name]) : whole; });
  }
  function translate() {
    document.querySelectorAll("[data-t]").forEach(function (node) { node.textContent = t(node.dataset.t, node.dataset); });
    document.querySelectorAll("[data-t-placeholder]").forEach(function (node) { node.placeholder = t(node.dataset.tPlaceholder); });
    document.querySelectorAll("[data-t-label]").forEach(function (node) { node.setAttribute("aria-label", t(node.dataset.tLabel)); });
  }

  var items = Array.prototype.map.call(document.querySelectorAll(".tr-item"), function (node) {
    var id = node.querySelector(".tr-id");
    var body = node.querySelector(".tr-t");
    var number = node.querySelector(".tr-n");
    return {
      node: node, status: node.dataset.s || "", body: body, id: id, original: body ? body.innerHTML : "",
      originalId: id ? id.textContent : "", number: number ? number.textContent.trim() : "",
      key: ((id ? id.textContent : "") + " " + (body ? body.textContent : "")).toLowerCase(),
    };
  });
  var groups = Array.prototype.slice.call(document.querySelectorAll(".tr-group")).reverse();   // innermost first
  var links = document.querySelectorAll(".tr-toc a");
  var chips = document.querySelectorAll(".tr-chip");
  var search = document.getElementById("tr-q");
  var shown = document.getElementById("tr-shown");
  var empty = document.querySelector(".tr-empty");
  var active = {};
  var query = "";
  var lastMarked = [];

  function highlight(node, words) {
    var walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    var found = [];
    while (walker.nextNode()) found.push(walker.currentNode);
    found.forEach(function (text) {
      var value = text.nodeValue;
      var lower = value.toLowerCase();
      var at = lower.indexOf(words);
      if (at < 0) return;
      var parts = document.createDocumentFragment();
      var from = 0;
      while (at >= 0) {
        parts.appendChild(document.createTextNode(value.slice(from, at)));
        var mark = document.createElement("mark");
        mark.textContent = value.slice(at, at + words.length);
        parts.appendChild(mark);
        from = at + words.length;
        at = lower.indexOf(words, from);
      }
      parts.appendChild(document.createTextNode(value.slice(from)));
      text.parentNode.replaceChild(parts, text);
    });
  }

  function matches(item) {
    if (Object.keys(active).length && !active[item.status]) return false;
    if (!query) return true;
    var bare = query.replace(/^#/, "");
    return item.key.indexOf(query) >= 0 || (/^\d+$/.test(bare) && item.number === bare);
  }

  function apply() {
    lastMarked.forEach(function (item) {
      if (item.body) item.body.innerHTML = item.original;      // the kind's own escaped markup, read at load
      if (item.id) item.id.textContent = item.originalId;
    });
    lastMarked = [];
    var count = 0;
    items.forEach(function (item) {
      var visible = matches(item);
      item.node.hidden = !visible;
      if (!visible) return;
      count += 1;
      if (query && item.key.indexOf(query) >= 0) {
        if (item.body) highlight(item.body, query);
        if (item.id) highlight(item.id, query);
        lastMarked.push(item);
      }
    });
    groups.forEach(function (group) { group.hidden = !group.querySelector(".tr-item:not([hidden])"); });
    links.forEach(function (link) {
      var group = document.getElementById(link.dataset.g);
      var inside = group ? group.querySelectorAll(".tr-item:not([hidden])").length : 0;
      link.hidden = !inside;
      var counter = link.querySelector("em");
      if (counter) counter.textContent = String(inside);
    });
    if (shown) shown.textContent = count === items.length ? "" : t("{shown} of {total} shown", { shown: count, total: items.length });
    if (empty) empty.hidden = count > 0 || !items.length;
  }

  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      var status = chip.dataset.s;
      if (active[status]) delete active[status]; else active[status] = true;
      chip.setAttribute("aria-pressed", active[status] ? "true" : "false");
      apply();
    });
  });
  var timer = null;
  if (search) search.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { query = search.value.trim().toLowerCase(); apply(); }, 120);
  });
  var clear = document.querySelector(".tr-clear");
  if (clear) clear.addEventListener("click", function () {
    active = {};
    chips.forEach(function (chip) { chip.setAttribute("aria-pressed", "false"); });
    if (search) search.value = "";
    query = "";
    apply();
  });
  var nav = document.querySelector(".tr-nav");
  var toggle = document.querySelector(".tr-navt");
  if (nav && toggle) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    nav.addEventListener("click", function (event) {
      if (event.target.closest && event.target.closest("a") && window.matchMedia("(max-width: 900px)").matches) {
        nav.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }
  translate();
  apply();
})();
