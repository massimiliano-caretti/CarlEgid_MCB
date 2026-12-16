// The timeline kind's editor (kinds/timeline.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js and assets/timeline_dates.js): the title, the subtitle and the events — a date or a period
// checked as it is typed (the page's own reading of dates), a title, a text, a category and tags — added, written,
// duplicated and deleted in a panel beside the timeline, which is drawn again as you type (assets/timeline.js). A
// click on an event of the timeline opens it in the panel. Saved as timeline.md (timeline_text.py reads it back the
// same): '## Category' groups and 'date | title | text #tag' lines.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, D = root.CarlEgidDates, t = E.t, el = E.el, given = E.data || {};
  if (!document.querySelector(".tl") || !D) return;
  var MAX_TITLE = 160, MAX_TEXT = 1200, PALETTE = 8, GAP_FACTOR = 4;
  var DATE_HELP = "Write a date such as 1969-07-20, 07/1969, 1969 or 44 BC, or a period such as 1914 – 1918";

  function clean(text, limit) { return String(text || "").split(/\s+/).join(" ").trim().slice(0, limit || MAX_TEXT); }
  // what the source format cannot hold as such: '|' splits a line, ' #word' makes a tag
  function safe(text) { return text.replace(/\|/g, "｜").replace(/(^|\s)#(?=[^\s#,;|])/g, "$1＃"); }
  function tagsOf(text) {
    var seen = {};
    return String(text || "").toLowerCase().split(/[\s,;#|]+/).filter(function (tag) {
      tag = tag.slice(0, 32);
      if (!tag || seen[tag]) return false;
      seen[tag] = true;
      return true;
    }).map(function (tag) { return tag.slice(0, 32); });
  }
  var start = { title: "", subtitle: "", events: [] }, first = given.timeline || {};
  start.title = first.title || "";
  start.subtitle = first.subtitle || "";
  start.events = (first.events || []).map(function (event) {
    return { when: event.when, title: event.title, text: event.text, category: event.category,
             tags: (event.tags || []).join(" "), was: event.when, known: { start: event.start, end: event.end, approx: event.approx } };
  });

  // ----- dates and the data the page draws -------------------------------------------------------------------------
  function parsed(event) {
    var found = D.when(event.when);
    if (found) return found;
    return event.was !== undefined && clean(event.when, 60) === event.was ? event.known : null;   // as the page read it
  }
  function problem(event) {
    if (!clean(event.when)) return "Write the date";
    return parsed(event) ? "" : DATE_HELP;
  }
  function data(model) {
    var events = [];
    model.events.forEach(function (event, index) {
      var found = parsed(event);
      if (!found) return;
      var title = clean(event.title, MAX_TITLE), text = clean(event.text);
      if (!title && text) { title = text.slice(0, MAX_TITLE); text = text.slice(MAX_TITLE); }
      events.push({ at: index, when: clean(event.when, 60).replace(/^[ :–—-]+|[ :–—-]+$/g, ""), start: found.start,
                    end: found.end, approx: !!found.approx, title: title, text: text,
                    category: clean(event.category, 60).replace(/:+$/, ""), tags: tagsOf(event.tags) });
    });
    events.sort(function (a, b) {
      var x = D.key(a.start).concat(D.key(a.end || a.start)), y = D.key(b.start).concat(D.key(b.end || b.start));
      for (var i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] - y[i];
      return a.title < b.title ? -1 : a.title > b.title ? 1 : 0;
    });
    var categories = [];
    events.forEach(function (event) { if (event.category && categories.indexOf(event.category) < 0) categories.push(event.category); });
    return { title: clean(model.title, MAX_TITLE), subtitle: clean(model.subtitle, MAX_TITLE), categories: categories, events: events };
  }
  function markdown(d) {
    var lines = d.title ? ["# " + d.title] : [];
    if (d.subtitle) lines.push(d.subtitle);
    [""].concat(d.categories).forEach(function (group) {
      var chosen = d.events.filter(function (event) { return event.category === group; });
      if (!chosen.length) return;
      if (group) lines.push("", "## " + group);
      chosen.forEach(function (event) {
        var tags = event.tags.map(function (tag) { return " #" + tag; }).join("");
        lines.push(event.when + " | " + safe(event.title) + (event.text ? " | " + safe(event.text) : "") + tags);
      });
    });
    return lines.join("\n").trim() + "\n";
  }
  function files(model) { return { "timeline.md": markdown(data(model)) }; }

  // ----- the live view: the page's own markup (kinds/timeline.py), drawn again by assets/timeline.js ---------------
  function slot(index, count) { return count > PALETTE ? Math.min(index, PALETTE - 1) + 1 : index + 1; }
  function gaps(events) {
    var times = events.map(function (event) { return D.value(event.start); }), steps = [];
    for (var i = 1; i < times.length; i++) if (times[i] > times[i - 1]) steps.push(times[i] - times[i - 1]);
    steps.sort(function (a, b) { return a - b; });
    if (steps.length < 3) return {};
    var usual = steps[Math.floor(steps.length / 2)], out = {};
    for (var j = 1; j < times.length; j++) if (times[j] - times[j - 1] > Math.max(GAP_FACTOR * usual, 1)) out[j] = true;
    return out;
  }
  var mapping = [], pending = 0;
  function update(model) {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(function () { draw(model); });
  }
  function draw(model) {
    var old = document.querySelector(".tl"), island = document.getElementById("tl-data");
    if (!old || !island) return;
    var d = data(model), name = d.title || given.title || t("Timeline");
    var colour = function (event) { return event.category ? slot(d.categories.indexOf(event.category), d.categories.length) : 0; };
    var shell = el("div", "tl"), head = el("header", "tl-head"), titles = el("div", "tl-titles");
    titles.appendChild(el("h1", "", name));
    if (d.subtitle) titles.appendChild(el("p", "tl-sub", d.subtitle));
    head.appendChild(titles);
    var tools = old.querySelector(".tl-tools");
    if (tools) head.appendChild(tools.cloneNode(true));
    shell.appendChild(head);
    var tags = [];
    d.events.forEach(function (event) { event.tags.forEach(function (tag) { if (tags.indexOf(tag) < 0) tags.push(tag); }); });
    if (d.categories.length + tags.length >= 2) {
      var chips = el("div", "tl-filters");
      chips.setAttribute("role", "group");
      chips.setAttribute("aria-label", t("Filter"));
      chips.hidden = true;
      var all = el("button", "tl-chip tl-all", t("All"));
      all.type = "button";
      all.setAttribute("aria-pressed", "true");
      chips.appendChild(all);
      d.categories.forEach(function (category, index) {
        var chip = el("button", "tl-chip tl-c" + slot(index, d.categories.length));
        chip.type = "button";
        chip.setAttribute("data-cat", category);
        chip.setAttribute("aria-pressed", "false");
        var swatch = el("span", "tl-swatch");
        swatch.setAttribute("aria-hidden", "true");
        chip.appendChild(swatch);
        chip.appendChild(document.createTextNode(category));
        chips.appendChild(chip);
      });
      tags.forEach(function (tag) {
        var chip = el("button", "tl-chip tl-chip-tag", "#" + tag);
        chip.type = "button";
        chip.setAttribute("data-tag", tag);
        chip.setAttribute("aria-pressed", "false");
        chips.appendChild(chip);
      });
      shell.appendChild(chips);
    }
    var count = el("p", "tl-count");
    count.setAttribute("aria-live", "polite");
    shell.appendChild(count);
    var axis = el("div", "tl-axis");
    axis.hidden = true;
    shell.appendChild(axis);
    var detail = el("div", "tl-detail");
    detail.setAttribute("aria-live", "polite");
    detail.hidden = true;
    shell.appendChild(detail);
    var list = el("ol", "tl-list"), breaks = gaps(d.events);
    mapping = [];
    d.events.forEach(function (event, index) {
      mapping.push(event.at);
      if (breaks[index]) { var gap = el("li", "tl-gap"); gap.setAttribute("aria-hidden", "true"); list.appendChild(gap); }
      var item = el("li", "tl-ev tl-c" + colour(event) + (event.end ? " tl-period" : ""));
      item.setAttribute("data-i", String(index));
      var dot = el("span", "tl-dot");
      dot.setAttribute("aria-hidden", "true");
      var card = el("div", "tl-card"), when = (event.approx ? "≈ " : "") + event.when;
      card.appendChild(el("time", "", when));
      card.appendChild(el("h2", "", event.title || when));
      if (event.text) card.appendChild(el("p", "tl-text", event.text));
      if (event.category || event.tags.length) {
        var meta = el("p", "tl-meta");
        if (event.category) meta.appendChild(el("span", "tl-cat", event.category));
        event.tags.forEach(function (tag) { meta.appendChild(el("span", "tl-tag", "#" + tag)); });
        card.appendChild(meta);
      }
      item.appendChild(dot);
      item.appendChild(card);
      list.appendChild(item);
    });
    shell.appendChild(list);
    if (!d.events.length) shell.appendChild(el("p", "tl-empty", t("This timeline has no events yet.")));
    var keys = old.querySelector(".tl-keys");
    if (keys) shell.appendChild(keys.cloneNode(true));
    function ymd(point) { return [point.y, point.m || null, point.d || null]; }     // timeline.py _ymd
    island.textContent = JSON.stringify({ title: name, events: d.events.map(function (event, index) {
      return { i: index, t0: D.value(event.start), t1: event.end ? D.value(event.end) : null, y0: event.start.y,
               y1: event.end ? event.end.y : null, p0: ymd(event.start), p1: event.end ? ymd(event.end) : null,
               when: (event.approx ? "≈ " : "") + event.when,
               title: event.title || event.when, text: event.text, cat: event.category, c: colour(event), tags: event.tags };
    }) });
    old.parentNode.replaceChild(shell, old);
    if (root.CarlEgidTimeline) root.CarlEgidTimeline.start();
  }
  // a click on an event of the view opens it in the panel
  document.addEventListener("click", function (event) {
    var hit = editor && editor.isEditing() && event.target.closest && event.target.closest(".tl [data-i]");
    if (!hit) return;
    var at = mapping[Number(hit.getAttribute("data-i"))];
    var input = at === undefined ? null : document.querySelector('[data-k="e' + at + '-title"]');
    if (!input) return;
    input.scrollIntoView({ block: "center" });
    input.focus({ preventScroll: true });
  });

  // ----- the panel -------------------------------------------------------------------------------------------------
  function draw_(host, model, ed) {
    host.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: MAX_TITLE,
                                onInput: function (v) { model.title = v; ed.changed("title"); } }));
    host.appendChild(ed.field({ label: t("Subtitle"), value: model.subtitle, key: "subtitle", max: MAX_TITLE,
                                onInput: function (v) { model.subtitle = v; ed.changed("subtitle"); } }));
    var add = el("div", "ce-add");
    var button = ed.button("+ " + t("Add an event"), model.events.length ? "" : "ce-primary", function () {
      model.events.unshift({ when: "", title: "", text: "", category: "", tags: "" });
      ed.changed();
      ed.redraw("e0-when");
    });
    if (!model.events.length) {
      button.setAttribute("data-first", "");
      var empty = el("div", "ce-empty");
      empty.appendChild(el("p", "", t("This timeline has no events yet.")));
      add.appendChild(button);
      empty.appendChild(add);
      host.appendChild(empty);
    } else {
      add.appendChild(button);
      host.appendChild(add);
    }
    var names = el("datalist");
    names.id = "te-categories";
    data(model).categories.forEach(function (name) { var option = el("option"); option.value = name; names.appendChild(option); });
    host.appendChild(names);
    var list = el("ol", "te-list");
    model.events.forEach(function (event, index) { list.appendChild(card(ed, model, event, index)); });
    host.appendChild(list);
  }
  function card(ed, model, event, index) {
    var node = el("li", "ce-card te-card"), key = "e" + index;
    var head = el("div", "ce-card-head");
    var when = ed.field({ label: t("Date or period"), value: event.when, key: key + "-when", max: 60, cls: "ce-grow",
                          placeholder: "1969-07-20", onInput: function (v) { event.when = v; ed.changed(key + "when"); check(); } });
    head.appendChild(when);
    var name = clean(event.title || event.when, 60) || String(index + 1);
    head.appendChild(ed.tools({
      copy: function () { model.events.splice(index + 1, 0, JSON.parse(JSON.stringify(event))); ed.changed(); ed.redraw("e" + (index + 1) + "-when"); },
      remove: function () {
        model.events.splice(index, 1);
        ed.changed();
        ed.say(t("Deleted: {name}", { name: name }));
        ed.redraw(model.events.length ? "e" + Math.min(index, model.events.length - 1) + "-when" : "title");
      }
    }));
    node.appendChild(head);
    var warn = el("p", "ce-warn");
    warn.setAttribute("aria-live", "polite");
    node.appendChild(warn);
    node.appendChild(ed.field({ label: t("Title"), value: event.title, key: key + "-title", max: MAX_TITLE,
                                onInput: function (v) { event.title = v; ed.changed(key + "title"); } }));
    node.appendChild(ed.area({ label: t("Text"), value: event.text, key: key + "-text", max: MAX_TEXT,
                               onInput: function (v) { event.text = v; ed.changed(key + "text"); } }));
    var row = el("div", "ce-cols");
    var category = ed.field({ label: t("Category"), value: event.category, key: key + "-cat", max: 60,
                              onInput: function (v) { event.category = v; ed.changed(key + "cat"); check(); } });
    category.querySelector("input").setAttribute("list", "te-categories");
    row.appendChild(category);
    row.appendChild(ed.field({ label: t("Tags (separated by spaces)"), value: event.tags, key: key + "-tags", max: 300,
                               onInput: function (v) { event.tags = v; ed.changed(key + "tags"); } }));
    node.appendChild(row);
    var input = when.querySelector("input");
    function check() {
      var found = problem(event), wrong = !found && clean(event.category) && D.when(event.category);
      input.setAttribute("aria-invalid", String(!!found));
      warn.textContent = found ? t(found) : wrong ? t("A category cannot be a date") : "";
      warn.hidden = !warn.textContent;
    }
    check();
    return node;
  }

  var editor = E.mount({
    name: "timeline", model: start, view: [], live: true, empty: !start.events.length, files: files, draw: draw_,
    update: update,
    check: function (model) {
      for (var i = 0; i < model.events.length; i++) {
        var found = problem(model.events[i]);
        if (found) return { key: "e" + i + "-when", message: t(found) };
      }
      return null;
    }
  });
})(window);
