// The tracker kind's editor (kinds/tracker.py, the "List" tile; loaded for the owner or an editor by
// assets/edit_boot.js, on assets/edit_core.js): the title, the summary, the sections and the items. An item is ticked
// (done / to do), given a status, an id and a text, added (Enter at the end of a text adds the next one), deleted
// (Backspace in an empty text), moved (the arrows, Alt+Up / Alt+Down); a section is renamed, moved with its items or
// added. Item numbers are kept (a new item takes the next free one). Saved in the form it came in: tracker.md
// (tracker_text.py reads it back the same) or tracker.json (with its legend and source); a Markdown list whose text
// would not read back the same (a text that starts like a status or an id) is saved as tracker.json.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el, given = E.data || {};
  var view = document.querySelector(".tr");
  if (!view) return;
  var MAX_TEXT = 4000, MAX_HEADING = 200, MAX_ID = 40;
  var DEFAULTS = [["open", "To do"], ["verify", "To verify"], ["waiting", "Waiting for you"], ["hold", "On hold"], ["done", "Done"]];
  var BACK = { open: "⬜", verify: "⚠️", waiting: "❓", hold: "🚫", done: "✅" };
  var first = given.tracker || {};
  var start = { title: first.title || "", summary: first.summary || "",
                items: (first.items || []).map(function (item) { return Object.assign({}, item); }) };
  var legend = (first.legend || []).slice();
  DEFAULTS.forEach(function (entry) {
    if (!legend.some(function (known) { return known.key === entry[0]; })) legend.push({ key: entry[0], label: entry[1] });
  });
  var defaultLabels = {};
  DEFAULTS.forEach(function (entry) { defaultLabels[entry[0]] = entry[1]; });
  function labelOf(entry) { return defaultLabels[entry.key] === entry.label ? t(entry.label) : entry.label; }

  function clean(text, limit) { return String(text || "").split(/\s+/).join(" ").trim().slice(0, limit || MAX_TEXT); }
  function cleaned(model) {
    var items = [];
    model.items.forEach(function (item) {
      var text = clean(item.text), id = clean(item.id, MAX_ID);
      if (!text && !id) return;
      items.push({ number: item.number, status: item.status || "", id: id, text: text, part: clean(item.part, MAX_HEADING),
                   phase: clean(item.phase, MAX_HEADING), section: clean(item.section, MAX_HEADING) });
    });
    return { title: clean(model.title, MAX_HEADING), summary: clean(model.summary, 1000), items: items };
  }
  // ----- the source: tracker_text.to_markdown, or the JSON -----------------------------------------------------------
  var LEADS = /^\s*(?:\[|⬜|☐|⚠|❓|🚫|✅|☑|✔|\*\*[^*]{1,40}\*\*)|^\S+(?:\s\S+){0,3}\s(?:—|–|--)\s/;
  var ID_FIRST = /^#?(?:[A-Z][A-Z0-9]*[-./]?\d[\w.\-/]*|[A-Z]{2,}[\w.\-/]*|\d+[A-Za-z][\w.\-/]*)$/;
  var ID_TOKEN = /^(?:[A-Z0-9#(/][\w.\-/#()]*|[a-z]{1,3}|\([\w.]{1,6}\)|\/)$/;
  function looksLikeId(text) {                          // tracker_text.looks_like_id
    var tokens = String(text).trim().replace(/^\*+|\*+$/g, "").split(/\s+/).filter(Boolean);
    return tokens.length > 0 && tokens.length <= 4 && tokens.join(" ").length <= MAX_ID && ID_FIRST.test(tokens[0]) &&
      tokens.slice(1).every(function (token) { return ID_TOKEN.test(token); });
  }
  function heading(text) { return /#\s*$/.test(text); }
  function safe(data) {                                 // every item reads back the same from tracker.md
    if (heading(data.title) || /^[#*_|>-]|^\d+[.)]\s/.test(data.summary)) return false;
    return data.items.every(function (item) {
      if (heading(item.part) || heading(item.phase) || heading(item.section)) return false;
      if (item.status && !/^[a-z][\w-]{0,23}$/.test(item.status)) return false;
      if (item.id) return !!item.text && looksLikeId(item.id) && !/\s(?:—|–|--)\s/.test(item.id);
      return !LEADS.test(item.text);
    });
  }
  function markdown(data) {
    var lines = ["# " + (data.title || "List"), ""], notes = {};
    if (data.summary) lines.push(data.summary, "");
    (first.notes || []).forEach(function (note) { (notes[note.at || ""] = notes[note.at || ""] || []).push(note.text); });
    (notes[""] || []).forEach(function (text) { lines.push("*" + text + "*"); });
    delete notes[""];
    var part = null, phase = null, section = null;
    data.items.forEach(function (item) {
      [[2, "part"], [3, "phase"], [4, "section"]].forEach(function (level) {
        var value = item[level[1]] || "", current = level[0] === 2 ? part : level[0] === 3 ? phase : section;
        if (value === current) return;
        if (value) {
          lines.push("", "#".repeat(level[0]) + " " + value, "");
          (notes[value] || []).forEach(function (text) { lines.push("*" + text + "*"); });
          delete notes[value];
        }
        if (level[0] === 2) { part = value; phase = null; section = null; }
        else if (level[0] === 3) { phase = value; section = null; }
        else section = value;
      });
      var mark = BACK[item.status] || (item.status ? "[" + item.status + "]" : "");
      var body = (item.id ? item.id + " — " : "") + item.text;
      lines.push([item.number + ".", mark, body].filter(Boolean).join(" "));
    });
    return lines.join("\n").trim() + "\n";
  }
  function files(model) {
    var data = cleaned(model);
    if (given.form === "md" && safe(data)) return { "tracker.md": markdown(data) };
    var json = { title: data.title, summary: data.summary, source: first.source || "", legend: first.legend || [],
                 items: data.items, notes: first.notes || [] };
    var out = { "tracker.json": JSON.stringify(json, null, 1) + "\n" };
    if ((given.files || []).indexOf("tracker.md") >= 0) out["tracker.md"] = null;
    return out;
  }

  // ----- groups: runs of items under the same part / phase / section ------------------------------------------------
  function groups(model) {
    var out = [];
    model.items.forEach(function (item, index) {
      var last = out[out.length - 1];
      if (last && last.part === item.part && last.phase === item.phase && last.section === item.section) last.end = index + 1;
      else out.push({ part: item.part, phase: item.phase, section: item.section, start: index, end: index + 1 });
    });
    return out;
  }
  function nextNumber(model) {
    return model.items.reduce(function (most, item) { return Math.max(most, Number(item.number) || 0); }, 0) + 1;
  }
  function blankItem(model, like) {
    return { number: nextNumber(model), status: "open", id: "", text: "", part: like ? like.part : "",
             phase: like ? like.phase : "", section: like ? like.section : "" };
  }

  // ----- the panel -------------------------------------------------------------------------------------------------
  function draw(host, model, ed) {
    host.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: MAX_HEADING,
                                onInput: function (v) { model.title = v; ed.changed("title"); } }));
    host.appendChild(ed.area({ label: t("Summary"), value: model.summary, key: "summary", max: 1000,
                               onInput: function (v) { model.summary = v; ed.changed("summary"); } }));
    if (!model.items.length) {
      var empty = el("div", "ce-empty");
      empty.appendChild(el("p", "", t("This list has no items yet.")));
      var add = el("div", "ce-add"), first = ed.button("+ " + t("Add an item"), "ce-primary", function () {
        model.items.push(blankItem(model));
        ed.changed();
        ed.redraw("t0");
      });
      first.setAttribute("data-first", "");
      add.appendChild(first);
      empty.appendChild(add);
      host.appendChild(empty);
      return;
    }
    var list = groups(model);
    list.forEach(function (group, at) { host.appendChild(block(ed, model, group, at, list)); });
    var more = el("div", "ce-add");
    more.appendChild(ed.button("+ " + t("Add a section"), "", function () {
      var item = blankItem(model);
      item.part = t("New section");
      model.items.push(item);
      ed.changed();
      ed.redraw("g" + (groups(model).length - 1) + "-part");
    }));
    host.appendChild(more);
  }
  function block(ed, model, group, at, list) {
    var node = el("section", "ce-card tre-group"), head = el("div", "ce-card-head");
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { moveGroup(ed, model, list, at, delta); };
    var names = el("div", "ce-cols ce-grow");
    [["part", "Section"], ["phase", "Phase"], ["section", "Subsection"]].forEach(function (level) {
      if (level[0] !== "part" && !group[level[0]]) return;
      names.appendChild(ed.field({ label: t(level[1]), value: group[level[0]], key: "g" + at + "-" + level[0], max: MAX_HEADING,
        onInput: function (v) { rename(model, group, level[0], v); ed.changed("g" + at + level[0]); } }));
    });
    head.appendChild(names);
    head.appendChild(ed.tools({ first: at === 0, last: at === list.length - 1,
      up: function () { moveGroup(ed, model, list, at, -1); }, down: function () { moveGroup(ed, model, list, at, 1); } }));
    node.appendChild(head);
    var rows = el("ol", "tre-items");
    for (var index = group.start; index < group.end; index++) rows.appendChild(row(ed, model, index));
    node.appendChild(rows);
    var add = el("div", "ce-add");
    add.appendChild(ed.button("+ " + t("Add an item"), "", function () {
      model.items.splice(group.end, 0, blankItem(model, model.items[group.end - 1]));
      ed.changed();
      ed.redraw("t" + group.end);
    }));
    node.appendChild(add);
    return node;
  }
  function rename(model, group, level, value) {
    for (var i = group.start; i < group.end; i++) model.items[i][level] = value;
  }
  function moveGroup(ed, model, list, at, delta) {
    var other = list[at + delta];
    if (!other) return;
    var group = list[at], moved = model.items.splice(group.start, group.end - group.start);
    var target = delta < 0 ? other.start : group.start + (other.end - other.start);
    Array.prototype.splice.apply(model.items, [target, 0].concat(moved));
    ed.changed();
    ed.redraw("g" + (at + delta) + "-part");
  }
  function row(ed, model, index) {
    var item = model.items[index], node = el("li", "tre-item" + (item.status === "done" ? " tre-done" : ""));
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { moveItem(ed, model, index, delta); };
    var tick = el("input");
    tick.type = "checkbox";
    tick.checked = item.status === "done";
    tick.setAttribute("aria-label", t("Done") + ": " + (clean(item.text, 60) || item.number));
    tick.setAttribute("data-k", "k" + index);
    tick.addEventListener("change", function () {
      item.status = tick.checked ? "done" : "open";
      ed.changed();
      ed.redraw("k" + index);
    });
    node.appendChild(tick);
    node.appendChild(el("span", "tre-n", String(item.number)));
    var status = el("select", "tre-status");
    status.setAttribute("aria-label", t("Status"));
    status.setAttribute("data-k", "s" + index);
    var none = el("option", "", "—");
    none.value = "";
    status.appendChild(none);
    legend.forEach(function (entry) {
      var option = el("option", "", labelOf(entry));
      option.value = entry.key;
      status.appendChild(option);
    });
    if (item.status && !legend.some(function (entry) { return entry.key === item.status; })) {
      var own = el("option", "", item.status);
      own.value = item.status;
      status.appendChild(own);
    }
    status.value = item.status || "";
    status.addEventListener("change", function () { item.status = status.value; ed.changed(); ed.redraw("s" + index); });
    node.appendChild(status);
    var id = el("input", "tre-id");
    id.type = "text";
    id.value = item.id || "";
    id.maxLength = MAX_ID;
    id.placeholder = t("Id");
    id.setAttribute("aria-label", t("Id"));
    id.setAttribute("data-k", "i" + index);
    id.addEventListener("input", function () { item.id = id.value; ed.changed("i" + index); });
    node.appendChild(id);
    var text = el("input", "tre-text");
    text.type = "text";
    text.value = item.text || "";
    text.maxLength = MAX_TEXT;
    text.setAttribute("aria-label", t("Text"));
    text.setAttribute("data-k", "t" + index);
    text.addEventListener("input", function () { item.text = text.value; ed.changed("t" + index); });
    text.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        model.items.splice(index + 1, 0, blankItem(model, item));
        ed.changed();
        ed.redraw("t" + (index + 1));
      } else if (event.key === "Backspace" && !text.value && !item.id && model.items.length > 1) {
        event.preventDefault();
        model.items.splice(index, 1);
        ed.changed();
        ed.redraw("t" + Math.max(0, index - 1));
      }
    });
    node.appendChild(text);
    var name = clean(item.text, 60) || String(item.number);
    node.appendChild(ed.tools({ first: index === 0, last: index === model.items.length - 1,
      up: function () { moveItem(ed, model, index, -1); }, down: function () { moveItem(ed, model, index, 1); },
      remove: function () {
        model.items.splice(index, 1);
        ed.changed();
        ed.say(t("Deleted: {name}", { name: name }));
        ed.redraw(model.items.length ? "t" + Math.min(index, model.items.length - 1) : "title");
      } }));
    return node;
  }
  // an item moved past the edge of its section joins the next one
  function moveItem(ed, model, index, delta) {
    var to = index + delta;
    if (to < 0 || to >= model.items.length) return;
    var item = model.items[index], other = model.items[to];
    if (item.part !== other.part || item.phase !== other.phase || item.section !== other.section) {
      item.part = other.part; item.phase = other.phase; item.section = other.section;
    } else {
      model.items.splice(index, 1);
      model.items.splice(to, 0, item);
    }
    ed.changed();
    ed.redraw("t" + (model.items.indexOf(item)));
  }

  E.mount({ name: "tracker", model: start, view: [view], empty: !start.items.length, files: files, draw: draw });
})(window);
