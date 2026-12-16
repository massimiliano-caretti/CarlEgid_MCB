// The infographic kind's editor (kinds/infographic.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js and assets/infographic_view.js): the title, the subtitle, the colour, the source and the
// blocks — big numbers, bar charts, a 100% bar, pies, donuts, a line chart, pictograms, steps, facts, a quote, text —
// added, written, reordered (buttons or Alt+arrows), duplicated and deleted in a panel beside the infographic, which is
// drawn again as you type. A click on a block of the infographic opens it in the panel. A chart's kind changes in
// place (its rows kept). Saved as infographic.json, cleaned as the engine reads it (infographic_text.normalize), so
// the page drawn after the save is the one shown while typing; an infographic.md it was made from is removed.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, V = root.CarlEgidInfographic, t = E.t, el = E.el, given = E.data || {};
  if (!document.querySelector(".ig") || !V) return;
  var NAMES = { stats: "Big numbers", bars: "Bar chart", share: "100% bar", pie: "Pie chart", donut: "Donut chart",
                line: "Line chart", pictogram: "Pictogram", steps: "Steps", facts: "List of facts", quote: "Quote",
                text: "Text" };
  var CHARTS = ["bars", "share", "pie", "donut", "line"];
  var COLOURS = { blue: "Blue", green: "Green", orange: "Orange", violet: "Violet", pink: "Pink", teal: "Teal",
                  red: "Red", amber: "Amber" };
  var ICON_NAMES = { person: "Person", drop: "Drop", leaf: "Leaf", house: "House", car: "Car", heart: "Heart",
                     star: "Star", circle: "Circle" };
  var first = V.clean(given.infographic || {});
  var article = document.querySelector(".ig");
  var checked = article.style.getPropertyValue("--ig-accent").trim();     // the colour the engine drew (a checked #hex)
  var custom = first.accent.charAt(0) === "#" ? first.accent : "";

  // the model: the cleaned data, with every number as typed (a text) so a field keeps what is being written
  function typed(value) { return value === null || value === undefined ? "" : String(value); }
  function itemOf(type, item) {
    if (type === "stats") return { value: item.value || "", label: item.label || "", note: item.note || "" };
    if (type === "pictogram") return { value: typed(item.value), total: typed(item.total), label: item.label || "", icon: item.icon || "person" };
    if (type === "steps") return { title: item.title || "", text: item.text || "" };
    if (type === "facts") return { text: item.text || "" };
    return { label: item.label || "", value: typed(item.value) };
  }
  function blockOf(b) {
    if (b.type === "quote" || b.type === "text") return { type: b.type, title: b.title || "", text: b.text || "", by: b.by || "" };
    return { type: b.type, title: b.title || "", unit: b.unit || "", items: (b.items || []).map(function (item) { return itemOf(b.type, item); }) };
  }
  var start = { title: first.title, subtitle: first.subtitle, accent: first.accent, source: first.source,
                blocks: first.blocks.map(blockOf) };

  // ----- what is saved and drawn ---------------------------------------------------------------------------------
  function raw(model) {
    return { title: model.title, subtitle: model.subtitle, accent: model.accent, source: model.source,
             blocks: model.blocks.map(function (b) {
               if (b.type === "quote" || b.type === "text") return { type: b.type, title: b.title, text: b.text, by: b.type === "quote" ? b.by : "" };
               return { type: b.type, title: b.title, unit: b.unit, items: b.items.map(function (item) {
                 var out = {};
                 Object.keys(item).forEach(function (key) {
                   out[key] = (key === "value" && b.type !== "stats") || key === "total" ? V.number(item[key]) : item[key];
                 });
                 if (b.type === "pictogram" && String(item.total).trim() === "") out.total = 10;
                 return out;
               }) };
             }) };
  }
  function data(model) { return V.clean(raw(model)); }
  function files(model) {
    return { "infographic.json": JSON.stringify(data(model), null, 1) + "\n", "infographic.md": null };
  }

  // ----- the live view -------------------------------------------------------------------------------------------
  var symbols = null, pending = 0, mapping = [];
  if (given.symbols && !document.getElementById("ig-icon-person")) {        // every icon, for a pictogram added now
    var parsed = new DOMParser().parseFromString(given.symbols, "image/svg+xml").documentElement;
    if (parsed && parsed.nodeName === "svg") { symbols = document.importNode(parsed, true); document.body.insertBefore(symbols, document.body.firstChild); }
  }
  function update(model) {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(function () { draw(model); });
  }
  function draw(model) {
    var old = document.querySelector(".ig");
    if (!old) return;
    var d = data(model);
    mapping = [];                                          // the view's blocks -> the panel's (empty ones are not drawn)
    model.blocks.forEach(function (b, index) { if (V.clean(raw({ blocks: [b] })).blocks.length) mapping.push(index); });
    var drawn = V.draw(d, d.accent === custom && checked ? checked : V.colourOf(d, ""), given.title || t("Infographic"));
    old.parentNode.replaceChild(drawn, old);
  }
  document.addEventListener("click", function (event) {     // a block of the view opens in the panel
    var hit = editor && editor.isEditing() && event.target.closest && event.target.closest(".ig [data-b]");
    if (!hit) return;
    var at = mapping[Number(hit.getAttribute("data-b"))];
    if (at === undefined) return;
    var target = document.querySelector('[data-k="b' + at + '-title"]');
    if (!target) return;
    target.scrollIntoView({ block: "center" });
    target.focus({ preventScroll: true });
  });

  // ----- the panel ---------------------------------------------------------------------------------------------------
  function blank(type) {
    if (type === "quote" || type === "text") return { type: type, title: "", text: "", by: "" };
    return { type: type, title: "", unit: "", items: [itemOf(type, type === "pictogram" ? { total: 10 } : {})] };
  }
  function firstKey(index, b) {
    return "b" + index + (b.type === "quote" || b.type === "text" ? "-text" : "-i0-" + Object.keys(b.items[0] || { label: "" })[0]);
  }
  function addBar(ed, model, at, primary) {
    var box = el("div", "ce-add ige-add");
    Object.keys(NAMES).forEach(function (type, index) {
      var b = ed.button("+ " + t(NAMES[type]), primary && index === 0 ? "ce-primary" : "", function () {
        var made = blank(type);
        model.blocks.splice(at, 0, made);
        ed.changed();
        ed.redraw(firstKey(at, made));
      });
      if (primary && index === 0) b.setAttribute("data-first", "");
      box.appendChild(b);
    });
    return box;
  }
  function drawPanel(host, model, ed) {
    host.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: V.MAX_SHORT,
                                onInput: function (v) { model.title = v; ed.changed("title"); } }));
    host.appendChild(ed.area({ label: t("Subtitle"), value: model.subtitle, key: "subtitle", max: V.MAX_TEXT,
                               onInput: function (v) { model.subtitle = v; ed.changed("subtitle"); } }));
    host.appendChild(colours(ed, model));
    var heading = el("h2", "ige-heading", t("Blocks"));
    host.appendChild(heading);
    if (!model.blocks.length) {
      var empty = el("div", "ce-empty");
      empty.appendChild(el("p", "", t("This infographic has no blocks yet.")));
      empty.appendChild(addBar(ed, model, 0, true));
      host.appendChild(empty);
    }
    var list = el("ol", "ige-list");
    model.blocks.forEach(function (b, index) { list.appendChild(card(ed, model, b, index)); });
    host.appendChild(list);
    if (model.blocks.length) {
      host.appendChild(el("p", "ce-label", t("Add a block")));
      host.appendChild(addBar(ed, model, model.blocks.length, false));
    }
    host.appendChild(ed.area({ label: t("Source"), value: model.source, key: "source", max: V.MAX_TEXT,
                               onInput: function (v) { model.source = v; ed.changed("source"); } }));
  }
  function colours(ed, model) {
    var box = el("div", "ce-field ige-colours"), row = el("div", "ige-swatches");
    box.appendChild(el("span", "ce-label", t("Colour")));
    row.setAttribute("role", "radiogroup");
    row.setAttribute("aria-label", t("Colour"));
    var names = Object.keys(COLOURS).concat(custom ? [custom] : []);
    names.forEach(function (name) {
      var label = COLOURS[name] ? t(COLOURS[name]) : t("Custom colour") + " " + name;
      var swatch = ed.button("", "ige-swatch", function () { model.accent = name; ed.changed(); ed.redraw("accent-" + name); }, label);
      swatch.setAttribute("role", "radio");
      swatch.setAttribute("aria-checked", String(model.accent === name));
      swatch.setAttribute("data-k", "accent-" + name);
      swatch.style.setProperty("--sw", V.NAMED[name] || checked || name);
      row.appendChild(swatch);
    });
    row.addEventListener("keydown", function (event) {             // arrows move the choice, as in a radio group
      var step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
      if (!step || event.altKey) return;
      event.preventDefault();
      var at = names.indexOf(model.accent), next = names[(Math.max(at, 0) + step + names.length) % names.length];
      model.accent = next;
      ed.changed();
      ed.redraw("accent-" + next);
    });
    box.appendChild(row);
    return box;
  }
  function move(ed, model, index, by) {
    var to = index + by;
    if (to < 0 || to >= model.blocks.length) return;
    var b = model.blocks.splice(index, 1)[0];
    model.blocks.splice(to, 0, b);
    ed.changed();
    ed.redraw("b" + to + "-title");
  }
  function card(ed, model, b, index) {
    var node = el("li", "ce-card ige-card"), key = "b" + index;
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (by) { move(ed, model, index, by); };
    var head = el("div", "ce-card-head");
    head.appendChild(el("span", "ce-num", String(index + 1)));
    if (CHARTS.indexOf(b.type) >= 0) {                     // a chart's kind changes in place, its rows kept
      var select = el("select", "ige-kind");
      select.setAttribute("aria-label", t("Chart"));
      select.setAttribute("data-k", key + "-kind");
      CHARTS.forEach(function (type) {
        var option = el("option", "", t(NAMES[type]));
        option.value = type;
        option.selected = type === b.type;
        select.appendChild(option);
      });
      select.addEventListener("change", function () { b.type = select.value; ed.changed(); ed.redraw(key + "-kind"); });
      head.appendChild(select);
    } else head.appendChild(el("strong", "ige-kind-name", t(NAMES[b.type])));
    head.appendChild(el("span", "ce-grow"));
    head.appendChild(ed.tools({
      first: index === 0, last: index === model.blocks.length - 1,
      up: function () { move(ed, model, index, -1); }, down: function () { move(ed, model, index, 1); },
      copy: function () { model.blocks.splice(index + 1, 0, JSON.parse(JSON.stringify(b))); ed.changed(); ed.redraw("b" + (index + 1) + "-title"); },
      remove: function () {
        model.blocks.splice(index, 1);
        ed.changed();
        ed.say(t("Deleted: {name}", { name: b.title || t(NAMES[b.type]) }));
        ed.redraw(model.blocks.length ? "b" + Math.min(index, model.blocks.length - 1) + "-title" : "title");
      }
    }));
    node.appendChild(head);
    var top = el("div", b.items && b.type !== "stats" && b.type !== "steps" && b.type !== "facts" ? "ige-top" : "");
    top.appendChild(ed.field({ label: t("Title"), value: b.title, key: key + "-title", max: V.MAX_SHORT, cls: "ce-grow",
                               onInput: function (v) { b.title = v; ed.changed(key + "title"); } }));
    if (CHARTS.indexOf(b.type) >= 0 || b.type === "pictogram") {
      top.appendChild(ed.field({ label: t("Unit"), value: b.unit, key: key + "-unit", max: 12, cls: "ige-unit", placeholder: "%",
                                 onInput: function (v) { b.unit = v; ed.changed(key + "unit"); } }));
    }
    node.appendChild(top);
    if (b.type === "quote" || b.type === "text") {
      node.appendChild(ed.area({ label: t(b.type === "quote" ? "Quote" : "Text"), value: b.text, key: key + "-text", max: V.MAX_TEXT, rows: 3,
                                 onInput: function (v) { b.text = v; ed.changed(key + "text"); } }));
      if (b.type === "quote") {
        node.appendChild(ed.field({ label: t("Who said it"), value: b.by, key: key + "-by", max: V.MAX_SHORT,
                                    onInput: function (v) { b.by = v; ed.changed(key + "by"); } }));
      }
      return node;
    }
    var rows = el("ol", "ige-rows ige-rows-" + (CHARTS.indexOf(b.type) >= 0 ? "parts" : b.type));
    b.items.forEach(function (item, at) { rows.appendChild(row(ed, model, b, item, index, at)); });
    node.appendChild(rows);
    var more = ed.button("+ " + t("Add a row"), "ige-more", function () { addRow(ed, b, index, b.items.length); });
    more.disabled = b.items.length >= V.MAX_ITEMS;
    node.appendChild(more);
    return node;
  }
  function addRow(ed, b, index, at) {
    if (b.items.length >= V.MAX_ITEMS) return;
    b.items.splice(at, 0, itemOf(b.type, b.type === "pictogram" ? { total: 10 } : {}));
    ed.changed();
    ed.redraw("b" + index + "-i" + at + "-" + Object.keys(b.items[at])[0]);
  }
  // the fields of one row, by kind: [key, label, size, number?]
  var FIELDS = {
    stats: [["value", "Value", "s"], ["label", "Label", "l"], ["note", "Note", "l"]],
    parts: [["label", "Label", "l"], ["value", "Value", "s", true]],
    pictogram: [["value", "Value", "s", true], ["total", "Out of", "s", true], ["label", "Label", "l"]],
    steps: [["title", "Step", "l"], ["text", "Text", "l"]],
    facts: [["text", "Fact", "l"]]
  };
  function row(ed, model, b, item, index, at) {
    var node = el("li", "ige-row"), key = "b" + index + "-i" + at, fields = FIELDS[b.type] || FIELDS.parts;
    var warn = el("p", "ce-warn");
    warn.hidden = true;
    fields.forEach(function (spec, position) {
      var input = ed.field({ label: t(spec[1]), value: item[spec[0]], key: key + "-" + spec[0], cls: "ige-f ige-" + spec[2],
                             max: spec[0] === "value" && b.type === "stats" ? 24 : spec[0] === "text" ? V.MAX_TEXT : spec[3] ? 40 : V.MAX_SHORT,
                             onInput: function (v, box) { item[spec[0]] = v; ed.changed(key + spec[0]); check(box, spec); } });
      var box = input.querySelector("input");
      if (spec[3]) box.setAttribute("inputmode", "decimal");
      if (position === fields.length - 1) {
        box.addEventListener("keydown", function (event) {          // Enter in a row's last field: the next row
          if (event.key !== "Enter" || event.shiftKey) return;
          event.preventDefault();
          addRow(ed, b, index, at + 1);
        });
      }
      node.appendChild(input);
      if (spec[3]) check(box, spec);
    });
    if (b.type === "pictogram") {
      var icon = el("label", "ce-field ige-f ige-s"), select = el("select");
      icon.appendChild(el("span", "ce-label", t("Icon")));
      select.setAttribute("data-k", key + "-icon");
      V.ICONS.forEach(function (name) {
        var option = el("option", "", t(ICON_NAMES[name]));
        option.value = name;
        option.selected = item.icon === name;
        select.appendChild(option);
      });
      select.addEventListener("change", function () { item.icon = select.value; ed.changed(); });
      icon.appendChild(select);
      node.appendChild(icon);
    }
    node.appendChild(ed.tools({
      first: at === 0, last: at === b.items.length - 1,
      up: function () { b.items.splice(at - 1, 0, b.items.splice(at, 1)[0]); ed.changed(); ed.redraw("b" + index + "-i" + (at - 1) + "-" + fields[0][0]); },
      down: function () { b.items.splice(at + 1, 0, b.items.splice(at, 1)[0]); ed.changed(); ed.redraw("b" + index + "-i" + (at + 1) + "-" + fields[0][0]); },
      remove: function () {
        b.items.splice(at, 1);
        ed.changed();
        ed.redraw(b.items.length ? "b" + index + "-i" + Math.min(at, b.items.length - 1) + "-" + fields[0][0] : "b" + index + "-title");
      }
    }));
    node.lastChild.querySelectorAll("button").forEach(function (button, n) {
      if (n === node.lastChild.querySelectorAll("button").length - 1) { button.title = t("Remove the row"); button.setAttribute("aria-label", t("Remove the row")); }
    });
    node.appendChild(warn);
    function check(box, spec) {
      var value = String(item[spec[0]]).trim(), bad = value !== "" && V.number(value) === null;
      if (spec[0] === "value" && b.type !== "line" && b.type !== "pictogram" && !bad && value !== "" && V.number(value) < 0) bad = true;
      box.setAttribute("aria-invalid", String(bad));
      warn.textContent = !bad ? "" : V.number(value) === null ? t("Not a number") : t("Only numbers of 0 or more");
      warn.hidden = !bad;
    }
    return node;
  }

  var editor = E.mount({
    name: "infographic", model: start, view: [], live: true, empty: !start.blocks.length, files: files, draw: drawPanel,
    update: update
  });
})(window);
