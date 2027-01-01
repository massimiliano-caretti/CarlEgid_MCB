// The form kind's editor (kinds/form.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js): the title, the line under it, the fields (label, name, type, default, hint, section; a choice
// list's options, a slider's bounds) and the results (label, name, formula, format), added, written, reordered,
// duplicated and deleted in a panel beside the form, which computes again as you type (assets/form.js). A formula is
// checked as it is typed by the page's own reader (assets/form_eval.js): what it cannot read, a name that is not a
// field or a result, a result that needs itself. Renaming a field or a result renames it in the formulas too.
// A form that collects responses (no result, or "Collects responses") gets its own settings and field types from
// assets/form_edit_collect.js, and its live view is drawn as its page (assets/form_collect.js).
// Saved as form.md (form_text.parse reads it back the same).
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, F = root.CarlEgidFormula, C = root.CarlEgidFormCollect, t = E.t, el = E.el, given = E.data || {};
  if (!document.querySelector(".fm") || !F || !C) return;
  var MAX_TEXT = 120, MAX_FIELDS = 60, MAX_OUTPUTS = 30;
  var TYPES = [["number", "Number"], ["text", "Text"], ["select", "Choice list"], ["slider", "Slider"], ["date", "Date"],
               ["check", "Checkbox"]].concat(C.TYPES);
  var CHOICES = ["select", "radio", "multi"], BOUNDS = { number: 1, slider: 1, text: 2, long: 2, email: 2 };
  var FORMATS = [["number", "Number"], ["integer", "Whole number"], ["percent", "Percent"], ["EUR", "Euro (€)"],
                 ["USD", "US dollar ($)"], ["GBP", "Pound (£)"], ["JPY", "Yen (¥)"], ["CHF", "Swiss franc (CHF)"],
                 ["date", "Date"], ["text", "Text"]];
  var first = given.form || {};
  function text(value) { return value === null || value === undefined ? "" : String(value); }
  var start = { title: first.title || "", subtitle: first.subtitle || "", mode: first.mode || "", message: first.message || "",
    limit: text(first.limit), another: first.another !== false,
    fields: (first.fields || []).map(function (f) {
      return { id: f.id, label: f.label, type: f.type, hint: f.hint || "", section: f.section || "", required: !!f.required,
               pattern: f.pattern || "", accept: (f.accept || []).join(", "),
               def: f.type === "check" ? !!f.default : Array.isArray(f.default) ? f.default.join(", ") : text(f.default),
               min: text(f.min), max: text(f.max), step: text(f.step),
               options: (f.options || []).map(function (o) { return String(o.value) === o.label ? o.label : o.label + "=" + o.value; }).join("\n") };
    }),
    outputs: (first.outputs || []).map(function (o) { return { id: o.id, label: o.label, formula: o.formula, format: o.format }; }) };

  function clean(value, limit) { return text(value).replace(/\*\*/g, "").split(/\s+/).join(" ").trim().slice(0, limit || MAX_TEXT); }
  function slug(value) { return text(value).toLowerCase().replace(/[^\p{L}\p{N}_]+/gu, "_").replace(/^_+|_+$/g, "").slice(0, 40); }
  function cell(value) { return clean(value).replace(/\|/g, "｜"); }                 // '|' splits a line of form.md
  function listed(value) { return clean(value).replace(/,/g, "，").replace(/;/g, "；").replace(/=/g, "＝").replace(/\|/g, "｜"); }
  function number(value) {
    var s = text(value).replace(/\s/g, "").replace(",", ".");
    return s !== "" && isFinite(Number(s)) ? Number(s) : null;
  }
  function options(field) {
    return field.options.split("\n").map(function (line) {
      var at = line.indexOf("="), label = listed(at >= 0 ? line.slice(0, at) : line), value = at >= 0 ? clean(line.slice(at + 1)) : "";
      return label ? { label: label, value: value || label } : null;
    }).filter(Boolean);
  }
  function kindText(field) {
    var star = field.required ? "*" : "", shaped = C.shape(field);
    if (shaped) return shaped;
    if (CHOICES.indexOf(field.type) >= 0) return field.type + "(" + options(field).map(function (o) { return o.value === o.label ? o.label : o.label + "=" + listed(o.value); }).join(", ") + ")" + star;
    var bounds = [number(field.min), number(field.max), number(field.step)];
    if ((field.type === "slider" || field.type === "number") && bounds.some(function (b) { return b !== null; }))
      return field.type + "(" + bounds.map(function (b) { return b === null ? "" : String(b); }).join(", ") + ")" + star;
    return field.type + star;
  }
  function defaultText(field) {
    if (field.type === "check") return field.def ? "yes" : "no";
    if (field.type === "number" || field.type === "slider" || field.type === "rating") { var n = number(field.def); return n === null ? "" : String(n); }
    if (field.type === "file") return "";
    return cell(field.def);
  }
  function markdown(model) {
    var lines = model.title.trim() ? ["# " + clean(model.title)] : [], section = "";
    if (clean(model.subtitle)) lines.push(cell(model.subtitle));
    lines = lines.concat(C.lines(model));
    model.fields.forEach(function (field) {
      if (clean(field.section) !== section) { section = clean(field.section); lines.push(""); if (section) lines.push("## " + cell(section)); }
      var parts = [slug(field.id) || slug(field.label) || "field", cell(field.label) || cell(field.id), kindText(field), defaultText(field)];
      if (clean(field.hint) || clean(field.pattern)) parts.push(cell(field.hint));
      if (clean(field.pattern) && BOUNDS[field.type] === 2) parts.push("pattern: " + clean(field.pattern, 200));
      lines.push("field: " + parts.join(" | "));
    });
    if (model.outputs.length) lines.push("");
    model.outputs.forEach(function (output) {
      var formula = clean(output.formula, 400).replace(/\|\|/g, " or ").replace(/\|/g, "");
      if (!formula) return;
      lines.push("out: " + [slug(output.id) || slug(output.label) || "result", cell(output.label) || cell(output.id), formula, output.format].join(" | "));
    });
    return lines.join("\n").trim() + "\n";
  }
  function files(model) { return { "form.md": markdown(model) }; }

  // ----- formulas: what the page reads -------------------------------------------------------------------------------
  function names(model) {
    var out = {};
    model.fields.forEach(function (field) { out[slug(field.id)] = true; });
    model.outputs.forEach(function (output) { out[slug(output.id)] = true; });
    return out;
  }
  function problemOf(model, output) {
    if (!clean(output.formula)) return t("Write the formula");
    var found = F.compile(clean(output.formula, 400));
    if (found.error) return t("This formula cannot be read: {reason}", { reason: found.error });
    var known = names(model), unknown = found.names.filter(function (name) { return !known[name]; });
    if (unknown.length) return t("Not a field or a result: {name}", { name: unknown.join(", ") });
    var graph = {};
    model.outputs.forEach(function (o) { graph[slug(o.id)] = (F.compile(clean(o.formula, 400)).names || []); });
    var seen = {};
    function loops(name, path) {
      if (path[name]) return true;
      if (seen[name] || !graph[name]) return false;
      path[name] = true;
      var bad = graph[name].some(function (next) { return loops(next, path); });
      delete path[name];
      seen[name] = true;
      return bad;
    }
    return loops(slug(output.id), {}) ? t("This result depends on itself") : "";
  }
  function rename(model, before, after) {
    if (!before || before === after) return;
    var pattern = new RegExp("(?<![\\p{L}\\p{N}_\"'])" + before.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![\\p{L}\\p{N}_\"'(])", "giu");
    model.outputs.forEach(function (output, index) {
      var written = output.formula.replace(pattern, after);
      if (written === output.formula) return;
      output.formula = written;
      var input = document.querySelector('[data-k="o' + index + '-formula"]');
      if (input) input.value = written;
    });
  }

  // ----- the live view: the page's own markup (kinds/form.py), computed by assets/form.js ----------------------------
  var pending = 0;
  function update(model) { cancelAnimationFrame(pending); pending = requestAnimationFrame(function () { draw(model); }); }
  function control(field) {
    var id = slug(field.id), node;
    if (field.type === "select") {
      node = el("select");
      options(field).forEach(function (o) { var option = el("option", "", o.label); option.value = o.value; option.selected = String(o.value) === clean(field.def) || o.label === clean(field.def); node.appendChild(option); });
    } else if (field.type === "check") {
      node = el("input");
      node.type = "checkbox";
      node.checked = !!field.def;
    } else {
      node = el("input");
      node.type = field.type === "slider" ? "range" : field.type === "date" ? "date" : "text";
      if (field.type === "slider") ["min", "max", "step"].forEach(function (key) { if (number(field[key]) !== null) node.setAttribute(key, String(number(field[key]))); });
      if (field.type === "number") node.inputMode = "decimal";
      node.value = field.type === "date" && field.def === "today" ? "" : field.type === "number" || field.type === "slider" ? text(number(field.def) === null ? "" : number(field.def)) : clean(field.def);
    }
    node.id = "f-" + id;
    node.name = id;
    if (field.type === "slider") {
      var range = el("div", "fm-range"), out = el("output", "fm-range-value", node.value);
      out.setAttribute("for", node.id);
      range.appendChild(node);
      range.appendChild(out);
      return range;
    }
    if (field.type === "check") { var sw = el("span", "fm-switch"), knob = el("span", "fm-knob"); knob.setAttribute("aria-hidden", "true"); sw.appendChild(node); sw.appendChild(knob); return sw; }
    return node;
  }
  function draw(model) {
    var old = document.querySelector(".fm"), island = document.getElementById("fm-data");
    if (!old || !island) return;
    if (C.collecting(model)) {
      var made = C.draw(model, given.title, given.limits || {});
      island.textContent = made.island;
      old.parentNode.replaceChild(made.shell, old);
      if (root.CarlEgidCollect) root.CarlEgidCollect.start();
      return;
    }
    var shell = el("div", "fm"), head = el("header", "fm-head");
    head.appendChild(el("h1", "", clean(model.title) || given.title || t("Form")));
    if (clean(model.subtitle)) head.appendChild(el("p", "fm-sub", clean(model.subtitle)));
    shell.appendChild(head);
    var body = el("div", "fm-body" + (!model.fields.length || !model.outputs.length ? " fm-single" : ""));
    if (model.fields.length) {
      var form = el("form", "fm-fields"), group = null, section = null;
      form.noValidate = true;
      form.setAttribute("aria-label", t("Fields"));
      model.fields.forEach(function (field) {
        if (!group || clean(field.section) !== section) {
          section = clean(field.section);
          group = el("fieldset", "fm-group");
          if (section) group.appendChild(el("legend", "", section));
          form.appendChild(group);
        }
        var box = el("div", "fm-field fm-" + field.type), label = el("label", "", clean(field.label) || slug(field.id));
        box.setAttribute("data-id", slug(field.id));
        label.setAttribute("for", "f-" + slug(field.id));
        box.appendChild(label);
        box.appendChild(control(field));
        if (clean(field.hint)) box.appendChild(el("p", "fm-hint", clean(field.hint)));
        group.appendChild(box);
      });
      body.appendChild(form);
    }
    if (model.outputs.length) {
      var results = el("section", "fm-results"), list = el("dl");
      results.setAttribute("aria-label", t("Results"));
      results.appendChild(el("h2", "", t("Results")));
      model.outputs.forEach(function (output, index) {
        var row = el("div", "fm-out" + (index === 0 ? " fm-main" : ""));
        row.setAttribute("data-id", slug(output.id));
        row.appendChild(el("dt", "", clean(output.label) || slug(output.id)));
        row.appendChild(el("dd", "fm-value", "—"));
        list.appendChild(row);
      });
      results.appendChild(list);
      var actions = el("div", "fm-actions"), copy = el("button", "fm-copy", t("Copy the results")), reset = el("button", "fm-reset", t("Reset"));
      copy.type = reset.type = "button";
      actions.hidden = true;
      actions.appendChild(copy);
      actions.appendChild(reset);
      actions.appendChild(el("span", "fm-note"));
      results.appendChild(actions);
      body.appendChild(results);
    }
    shell.appendChild(body);
    if (!model.fields.length && !model.outputs.length) shell.appendChild(el("p", "fm-empty", t("This form has no fields yet.")));
    var live = el("p", "fm-live");
    live.setAttribute("aria-live", "polite");
    shell.appendChild(live);
    var dock = el("div", "fm-dock");
    dock.setAttribute("aria-hidden", "true");
    dock.hidden = true;
    dock.appendChild(el("span"));
    dock.appendChild(el("strong"));
    shell.appendChild(dock);
    var fields = model.fields.map(function (field) {
      var values = field.type === "select" ? options(field).map(function (o) { var n = number(o.value); return n === null ? o.value : n; }) : [];
      var def = field.type === "check" ? !!field.def : field.type === "number" || field.type === "slider" ? number(field.def) : clean(field.def);
      return { id: slug(field.id), type: field.type, "default": def, min: number(field.min), max: number(field.max), step: number(field.step), options: values };
    });
    var outputs = model.outputs.map(function (o) { return { id: slug(o.id), label: clean(o.label), formula: clean(o.formula, 400), format: o.format }; });
    island.textContent = JSON.stringify({ sig: E.hash(JSON.stringify(fields)), fields: fields, outputs: outputs });
    old.parentNode.replaceChild(shell, old);
    if (root.CarlEgidForm) root.CarlEgidForm.start();
  }

  // ----- the panel -------------------------------------------------------------------------------------------------
  function panel(host, model, ed) {
    host.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: MAX_TEXT, onInput: function (v) { model.title = v; ed.changed("title"); } }));
    host.appendChild(ed.field({ label: t("Subtitle"), value: model.subtitle, key: "subtitle", max: MAX_TEXT, onInput: function (v) { model.subtitle = v; ed.changed("subtitle"); } }));
    C.settings(host, model, ed);
    if (!model.fields.length && !model.outputs.length) {
      var empty = el("div", "ce-empty");
      empty.appendChild(el("p", "", t("This form has no fields yet.")));
      empty.appendChild(adders(ed, model, true));
      host.appendChild(empty);
      return;
    }
    host.appendChild(el("h2", "fe-head", t("Fields")));
    var list = el("ol", "fe-list");
    model.fields.forEach(function (field, index) { list.appendChild(fieldCard(ed, model, field, index)); });
    host.appendChild(list);
    host.appendChild(el("h2", "fe-head", t("Results")));
    var outs = el("ol", "fe-list");
    model.outputs.forEach(function (output, index) { outs.appendChild(outputCard(ed, model, output, index)); });
    host.appendChild(outs);
    host.appendChild(adders(ed, model, false));
  }
  function adders(ed, model, firstOne) {
    var box = el("div", "ce-add");
    var add = ed.button("+ " + t("Add a field"), firstOne ? "ce-primary" : "", function () {
      var last = model.fields[model.fields.length - 1], n = model.fields.length + 1, name = "field" + n;
      while (names(model)[name]) name += "_";
      model.fields.push({ id: name, label: "", type: C.collecting(model) ? "text" : "number", def: "", hint: "", section: last ? last.section : "",
                          min: "", max: "", step: "", options: "", required: false, pattern: "", accept: "" });
      ed.changed();
      ed.redraw("f" + (model.fields.length - 1) + "-label");
    });
    add.disabled = model.fields.length >= MAX_FIELDS;
    if (firstOne) add.setAttribute("data-first", "");
    box.appendChild(add);
    var out = ed.button("+ " + t("Add a result"), "", function () {
      var name = "result" + (model.outputs.length + 1);
      while (names(model)[name]) name += "_";
      model.outputs.push({ id: name, label: "", formula: "", format: "number" });
      ed.changed();
      ed.redraw("o" + (model.outputs.length - 1) + "-label");
    });
    out.disabled = model.outputs.length >= MAX_OUTPUTS;
    box.appendChild(out);
    return box;
  }
  function move(ed, list, index, delta, key) {
    var to = index + delta;
    if (to < 0 || to >= list.length) return;
    list.splice(to, 0, list.splice(index, 1)[0]);
    ed.changed();
    ed.redraw(key + to + "-label");
  }
  function tools(ed, model, list, index, key) {
    var item = list[index];
    return ed.tools({ first: index === 0, last: index === list.length - 1,
      up: function () { move(ed, list, index, -1, key); }, down: function () { move(ed, list, index, 1, key); },
      copy: function () {
        var copy = JSON.parse(JSON.stringify(item)), name = slug(copy.id) + "_2";
        while (names(model)[name]) name += "_";
        copy.id = name;
        list.splice(index + 1, 0, copy);
        ed.changed();
        ed.redraw(key + (index + 1) + "-label");
      },
      remove: function () {
        list.splice(index, 1);
        ed.changed();
        ed.say(t("Deleted: {name}", { name: clean(item.label) || item.id }));
        ed.redraw(list.length ? key + Math.min(index, list.length - 1) + "-label" : "title");
      } });
  }
  // a new name: the formulas follow it, unless another field or result has it already (then it is marked, not used)
  function setName(model, item, value) {
    var after = slug(value), from = item.was || slug(item.id);
    var taken = model.fields.concat(model.outputs).some(function (other) { return other !== item && slug(other.id) === after; });
    item.id = value;
    if (after && !taken) { rename(model, from, after); item.was = after; }
    return !!after && !taken;
  }
  function nameField(ed, model, item, key, follow) {
    return ed.field({ label: t("Name in the formulas"), value: item.id, key: key + "-id", max: 40, cls: "fe-name",
      onInput: function (v, input) {
        input.setAttribute("aria-invalid", String(!setName(model, item, v)));
        ed.changed(key + "id");
        follow();
      } });
  }
  function labelField(ed, model, item, key, follow) {
    return ed.field({ label: t("Label"), value: item.label, key: key + "-label", max: MAX_TEXT, cls: "ce-grow",
      onInput: function (v) {
        var auto = slug(item.id) === slug(item.label) || /^(field|result)\d+_*$/.test(slug(item.id));
        if (auto && slug(v) && setName(model, item, slug(v))) {
          var box = document.querySelector('[data-k="' + key + '-id"]');
          if (box) box.value = item.id;
        }
        item.label = v;
        ed.changed(key + "label");
        follow();
      } });
  }
  function fieldCard(ed, model, field, index) {
    var node = el("li", "ce-card fe-card"), key = "f" + index;
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { move(ed, model.fields, index, delta, "f"); };
    var head = el("div", "ce-card-head");
    head.appendChild(el("span", "ce-num", String(index + 1)));
    head.appendChild(labelField(ed, model, field, key, checkAll));
    head.appendChild(tools(ed, model, model.fields, index, "f"));
    node.appendChild(head);
    var row = el("div", "ce-cols");
    row.appendChild(nameField(ed, model, field, key, checkAll));
    var type = el("label", "ce-field"), select = el("select");
    type.appendChild(el("span", "ce-label", t("Type")));
    select.setAttribute("data-k", key + "-type");
    TYPES.forEach(function (entry) { var option = el("option", "", t(entry[1])); option.value = entry[0]; option.selected = field.type === entry[0]; select.appendChild(option); });
    select.addEventListener("change", function () {
      if (BOUNDS[field.type] !== BOUNDS[select.value] || !BOUNDS[field.type]) { field.min = ""; field.max = ""; field.step = ""; }
      field.type = select.value;
      if (field.type === "check") field.def = false; else if (typeof field.def === "boolean") field.def = "";
      if (field.type === "slider" && !field.max) { field.min = field.min || "0"; field.max = "100"; field.step = field.step || "1"; }
      ed.changed();
      ed.redraw(key + "-type");
    });
    type.appendChild(select);
    row.appendChild(type);
    if (field.type === "check") {
      var box = el("label", "ce-field fe-check"), tick = el("input");
      tick.type = "checkbox";
      tick.checked = !!field.def;
      tick.setAttribute("data-k", key + "-def");
      tick.addEventListener("change", function () { field.def = tick.checked; ed.changed(); });
      box.appendChild(el("span", "ce-label", t("Ticked at the start")));
      box.appendChild(tick);
      row.appendChild(box);
    } else if (field.type === "file") {
      row.appendChild(el("span"));
    } else if (field.type === "date") {
      row.appendChild(ed.field({ label: t("Default value"), value: field.def, key: key + "-def", placeholder: "today / 2026-01-31", max: 20,
                                 onInput: function (v) { field.def = v; ed.changed(key + "def"); } }));
    } else {
      row.appendChild(ed.field({ label: t("Default value"), value: field.def, key: key + "-def", max: MAX_TEXT,
                                 onInput: function (v, input) { field.def = v; input.setAttribute("aria-invalid", String((field.type === "number" || field.type === "slider") && v.trim() !== "" && number(v) === null)); ed.changed(key + "def"); } }));
    }
    node.appendChild(row);
    if (field.type === "slider" || field.type === "number") {
      var bounds = el("div", "ce-cols");
      [["min", "Minimum"], ["max", "Maximum"], ["step", "Step"]].forEach(function (pair) {
        bounds.appendChild(ed.field({ label: t(pair[1]), value: field[pair[0]], key: key + "-" + pair[0], max: 20,
                                      onInput: function (v) { field[pair[0]] = v; ed.changed(key + pair[0]); } }));
      });
      node.appendChild(bounds);
    }
    if (CHOICES.indexOf(field.type) >= 0) node.appendChild(ed.area({ label: t("Options, one per line (Label or Label=value)"), value: field.options, key: key + "-options", rows: 3,
                                                            onInput: function (v) { field.options = v; ed.changed(key + "options"); } }));
    C.extras(node, field, key, ed);
    var more = el("div", "ce-cols");
    more.appendChild(ed.field({ label: t("Hint"), value: field.hint, key: key + "-hint", max: MAX_TEXT, onInput: function (v) { field.hint = v; ed.changed(key + "hint"); } }));
    more.appendChild(ed.field({ label: t("Section"), value: field.section, key: key + "-section", max: MAX_TEXT, onInput: function (v) { field.section = v; ed.changed(key + "section"); } }));
    node.appendChild(more);
    return node;
  }
  function checkAll() {
    Array.prototype.forEach.call(document.querySelectorAll(".fe-out"), function (node) { if (node.check) node.check(); });
  }
  function outputCard(ed, model, output, index) {
    var node = el("li", "ce-card fe-card fe-out"), key = "o" + index;
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { move(ed, model.outputs, index, delta, "o"); };
    var head = el("div", "ce-card-head");
    head.appendChild(el("span", "ce-num", "=" ));
    head.appendChild(labelField(ed, model, output, key, checkAll));
    head.appendChild(tools(ed, model, model.outputs, index, "o"));
    node.appendChild(head);
    var formula = ed.field({ label: t("Formula"), value: output.formula, key: key + "-formula", max: 400, cls: "fe-formula",
                             onInput: function (v) { output.formula = v; ed.changed(key + "formula"); checkAll(); } });
    node.appendChild(formula);
    var warn = el("p", "ce-warn");
    warn.setAttribute("aria-live", "polite");
    node.appendChild(warn);
    var chips = el("p", "fe-names");
    chips.appendChild(el("span", "ce-label", t("Insert a name") + ": "));
    Object.keys(names(model)).filter(function (name) { return name && name !== slug(output.id); }).forEach(function (name) {
      chips.appendChild(ed.button(name, "fe-chip", function () {
        var input = formula.querySelector("input"), at = input.selectionStart === null ? input.value.length : input.selectionStart;
        input.value = input.value.slice(0, at) + name + input.value.slice(input.selectionEnd || at);
        input.focus();
        input.setSelectionRange(at + name.length, at + name.length);
        input.dispatchEvent(new Event("input"));
      }));
    });
    node.appendChild(chips);
    var row = el("div", "ce-cols");
    row.appendChild(nameField(ed, model, output, key, checkAll));
    var shape = el("label", "ce-field"), select = el("select");
    shape.appendChild(el("span", "ce-label", t("Format")));
    select.setAttribute("data-k", key + "-format");
    var listedFormats = FORMATS.some(function (f) { return f[0] === output.format; }) ? FORMATS : FORMATS.concat([[output.format, output.format]]);
    listedFormats.forEach(function (entry) { var option = el("option", "", t(entry[1])); option.value = entry[0]; option.selected = output.format === entry[0]; select.appendChild(option); });
    select.addEventListener("change", function () { output.format = select.value; ed.changed(); });
    shape.appendChild(select);
    row.appendChild(shape);
    node.appendChild(row);
    var input = formula.querySelector("input");
    node.check = function () {
      var found = problemOf(model, output);
      warn.textContent = found;
      warn.hidden = !found;
      input.setAttribute("aria-invalid", String(!!found));
    };
    node.check();
    return node;
  }

  E.mount({ name: "form", model: start, view: [], live: true, empty: !start.fields.length && !start.outputs.length, files: files,
            draw: panel, update: update,
            check: function (model) {
              for (var i = 0; i < model.outputs.length; i++) {
                var found = problemOf(model, model.outputs[i]);
                if (found) return { key: "o" + i + "-formula", message: found };
              }
              return null;
            } });
})(window);
