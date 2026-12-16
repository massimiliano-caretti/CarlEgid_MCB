// The form editor's part for a form that collects responses (kinds/form_collect.py; loaded with assets/form_edit.js
// for the owner or an editor only): the form's settings (mode, the message after sending, the most responses,
// "Submit another response"), each field's answer settings (required, length, pattern, the rating's scale, a file's
// types and MB), the lines of form.md they write, and the live view of a collecting form, drawn as the page draws it
// and run by assets/form_collect.js. Text always goes in as text.
//   CarlEgidFormCollect = {TYPES, collecting(model), settings(host, model, ed), extras(node, field, key, ed),
//                          shape(field) -> the type part of a field: line, lines(model), draw(model, title, limits)}
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el;
  var TYPES = [["long", "Long text"], ["email", "E-mail"], ["radio", "Single choice"], ["multi", "Multiple choice"],
               ["rating", "Rating"], ["file", "File upload"]];
  var CHOICES = ["select", "radio", "multi"], LENGTHS = ["text", "long", "email"];
  function text(value) { return value === null || value === undefined ? "" : String(value); }
  function clean(value, limit) { return text(value).replace(/\*\*/g, "").split(/\s+/).join(" ").trim().slice(0, limit || 120); }
  function cell(value) { return clean(value).replace(/\|/g, "｜"); }
  function listed(value) { return clean(value).replace(/,/g, "，").replace(/;/g, "；").replace(/=/g, "＝").replace(/\|/g, "｜"); }
  function whole(value) { var n = Number(text(value).replace(",", ".").trim()); return text(value).trim() !== "" && isFinite(n) && n > 0 ? Math.round(n) : null; }
  function slug(value) { return text(value).toLowerCase().replace(/[^\p{L}\p{N}_]+/gu, "_").replace(/^_+|_+$/g, "").slice(0, 40); }
  function options(field) {
    return field.options.split("\n").map(function (line) {
      var at = line.indexOf("="), label = listed(at >= 0 ? line.slice(0, at) : line), value = at >= 0 ? clean(line.slice(at + 1)) : "";
      return label ? { label: label, value: value || label } : null;
    }).filter(Boolean);
  }
  function accepted(field) {
    return text(field.accept).toLowerCase().split(/[\s,;]+/).map(function (one) { return one.replace(/^\./, ""); })
      .filter(function (one) { return /^[a-z0-9]{1,10}$/.test(one); });
  }
  function collecting(model) {
    if (model.mode === "collect" || model.mode === "calculator") return model.mode === "collect";
    return model.fields.length > 0 && !model.outputs.length;
  }

  // ----- form.md -------------------------------------------------------------------------------------------------
  function shape(field) {
    var star = field.required ? "*" : "";
    if (CHOICES.indexOf(field.type) >= 0) return null;                                 // form_edit.js writes them
    if (LENGTHS.indexOf(field.type) >= 0 && (whole(field.min) || whole(field.max)))
      return field.type + "(" + [whole(field.min), whole(field.max)].map(function (n) { return n === null ? "" : String(n); }).join(", ") + ")" + star;
    if (field.type === "rating") return (whole(field.max) && whole(field.max) !== 5 ? "rating(" + Math.min(Math.max(whole(field.max), 3), 10) + ")" : "rating") + star;
    if (field.type === "file") {
      var parts = accepted(field), size = Number(text(field.max).replace(",", "."));
      if (text(field.max).trim() !== "" && isFinite(size) && size > 0) parts.push(String(Math.min(size, 10)));
      return (parts.length ? "file(" + parts.join(", ") + ")" : "file") + star;
    }
    return null;
  }
  function lines(model) {
    var out = [];
    if (model.mode) out.push("mode: " + model.mode);
    if (clean(model.message, 300)) out.push("message: " + clean(model.message, 300));
    if (whole(model.limit)) out.push("limit: " + Math.min(whole(model.limit), 5000));
    if (model.another === false) out.push("another: no");
    return out;
  }

  // ----- the panel -------------------------------------------------------------------------------------------------
  function select(label, key, pairs, value, change) {
    var box = el("label", "ce-field"), node = el("select");
    box.appendChild(el("span", "ce-label", label));
    node.setAttribute("data-k", key);
    pairs.forEach(function (pair) { var option = el("option", "", pair[1]); option.value = pair[0]; option.selected = pair[0] === value; node.appendChild(option); });
    node.addEventListener("change", function () { change(node.value); });
    box.appendChild(node);
    return box;
  }
  function tick(label, key, value, change) {
    var box = el("label", "ce-field fe-check"), node = el("input");
    node.type = "checkbox";
    node.checked = !!value;
    node.setAttribute("data-k", key);
    node.addEventListener("change", function () { change(node.checked); });
    box.appendChild(el("span", "ce-label", label));
    box.appendChild(node);
    return box;
  }
  function settings(host, model, ed) {
    var box = el("div", "ce-cols");
    box.appendChild(select(t("What the form does"), "mode", [["", t("Automatic")], ["calculator", t("Calculator")],
      ["collect", t("Collects responses")]], model.mode || "", function (value) { model.mode = value; ed.changed(); ed.redraw("mode"); }));
    host.appendChild(box);
    if (!collecting(model)) return;
    host.appendChild(ed.area({ label: t("Message after sending"), value: model.message, key: "message", rows: 2, max: 300,
                               placeholder: t("Thank you: your response has been recorded."),
                               onInput: function (v) { model.message = v; ed.changed("message"); } }));
    var more = el("div", "ce-cols");
    more.appendChild(ed.field({ label: t("Maximum responses"), value: model.limit, key: "limit", max: 6, placeholder: "5000",
                                onInput: function (v) { model.limit = v; ed.changed("limit"); } }));
    more.appendChild(tick(t("Offer “Submit another response”"), "another", model.another !== false,
                          function (value) { model.another = value; ed.changed(); }));
    host.appendChild(more);
  }
  function extras(node, field, key, ed) {
    var row = el("div", "ce-cols");
    row.appendChild(tick(t("Required"), key + "-required", field.required, function (value) { field.required = value; ed.changed(); }));
    if (LENGTHS.indexOf(field.type) >= 0) {
      [["min", "Minimum length"], ["max", "Maximum length"]].forEach(function (pair) {
        row.appendChild(ed.field({ label: t(pair[1]), value: field[pair[0]], key: key + "-" + pair[0], max: 6,
                                   onInput: function (v) { field[pair[0]] = v; ed.changed(key + pair[0]); } }));
      });
    }
    if (field.type === "rating") {
      row.appendChild(select(t("Scale"), key + "-scale", [["5", "1–5 ★"], ["10", "1–10"]], String(whole(field.max) || 5),
                             function (value) { field.max = value; ed.changed(); ed.redraw(key + "-scale"); }));
    }
    if (field.type === "file") {
      row.appendChild(ed.field({ label: t("Accepted files (pdf, png, jpg…)"), value: field.accept, key: key + "-accept", max: 120,
                                 onInput: function (v) { field.accept = v; ed.changed(key + "accept"); } }));
      row.appendChild(ed.field({ label: t("Maximum size (MB)"), value: field.max, key: key + "-max", max: 4, placeholder: "10",
                                 onInput: function (v) { field.max = v; ed.changed(key + "max"); } }));
    }
    node.appendChild(row);
    if (LENGTHS.indexOf(field.type) >= 0) {
      var pattern = ed.field({ label: t("Pattern (regular expression)"), value: field.pattern, key: key + "-pattern", max: 200,
        cls: "fe-name", placeholder: "[A-Z]{2}[0-9]{4}", onInput: function (v, input) {
          field.pattern = v;
          var bad = false;
          try { new RegExp("^(?:" + v + ")$", "u"); } catch (error) { bad = true; }
          input.setAttribute("aria-invalid", String(bad));
          ed.changed(key + "pattern");
        } });
      node.appendChild(pattern);
    }
  }

  // ----- the live view: the page's own markup (kinds/form_collect.py), run by assets/form_collect.js ----------------
  function star(field, into) {
    if (!field.required) return;
    var mark = el("span", "fm-star", " *");
    mark.setAttribute("aria-hidden", "true");
    into.appendChild(mark);
  }
  function control(field, id) {
    var node, type = field.type;
    if (type === "long") { node = el("textarea"); node.rows = 4; }
    else if (type === "select") {
      node = el("select");
      var none = el("option", "", t("Choose…"));
      none.value = "";
      node.appendChild(none);
      options(field).forEach(function (o, index) { var option = el("option", "", o.label); option.value = String(index); node.appendChild(option); });
    } else {
      node = el("input");
      node.type = type === "email" ? "email" : type === "date" ? "date" : type === "file" ? "file" : type === "check" ? "checkbox" : type === "slider" ? "range" : "text";
      if (type === "number") node.inputMode = "decimal";
      if (type === "file" && accepted(field).length) node.accept = accepted(field).map(function (one) { return "." + one; }).join(",");
    }
    node.id = "f-" + id;
    node.name = id;
    if (field.required) node.setAttribute("aria-required", "true");
    if (type === "check") { var sw = el("span", "fm-switch"), knob = el("span", "fm-knob"); knob.setAttribute("aria-hidden", "true"); sw.appendChild(node); sw.appendChild(knob); return sw; }
    if (type === "slider") {
      ["min", "max", "step"].forEach(function (k) { if (text(field[k]).trim() !== "") node.setAttribute(k, text(field[k])); });
      var range = el("div", "fm-range"), out = el("output", "fm-range-value", node.value);
      range.appendChild(node);
      range.appendChild(out);
      return range;
    }
    return node;
  }
  function group(field, id) {
    var box = el("fieldset", "fm-field fm-" + field.type), legend = el("legend", "", clean(field.label) || id);
    box.id = "f-" + id;
    box.setAttribute("role", field.type === "multi" ? "group" : "radiogroup");
    if (field.required) box.setAttribute("aria-required", "true");
    star(field, legend);
    box.appendChild(legend);
    var list = el("div", field.type === "rating" ? "fm-scale" + ((whole(field.max) || 5) <= 5 ? " fm-stars" : "") : "fm-options");
    var items = field.type === "rating" ? Array.from({ length: Math.min(Math.max(whole(field.max) || 5, 3), 10) }, function (_, i) { return i + 1; })
      : options(field).map(function (o) { return o.label; });
    items.forEach(function (item, index) {
      var label = el("label", field.type === "rating" ? "fm-point" : "fm-option"), input = el("input");
      input.type = field.type === "multi" ? "checkbox" : "radio";
      input.name = id;
      input.value = String(field.type === "rating" ? item : index);
      label.appendChild(input);
      if (field.type === "rating") {
        var shown = el("span", "", items.length <= 5 ? "★" : String(item));
        shown.setAttribute("aria-hidden", "true");
        label.appendChild(shown);
        label.appendChild(el("span", "fm-sr", String(item)));
      } else label.appendChild(el("span", "", item));
      list.appendChild(label);
    });
    return [box, list];
  }
  function draw(model, title, limits) {
    var shell = el("div", "fm fm-collect"), progress = el("div", "fm-progress");
    progress.setAttribute("aria-hidden", "true");
    progress.appendChild(el("span"));
    shell.appendChild(progress);
    var head = el("header", "fm-head");
    head.appendChild(el("h1", "", clean(model.title) || title || t("Form")));
    if (clean(model.subtitle)) head.appendChild(el("p", "fm-sub", clean(model.subtitle)));
    if (model.fields.some(function (f) { return f.required; })) head.appendChild(el("p", "fm-required-note", "* " + t("Required")));
    shell.appendChild(head);
    var form = el("form", "fm-fields"), fieldset = null, section = null;
    form.noValidate = true;
    form.setAttribute("aria-label", t("Form"));
    var specs = [];
    model.fields.forEach(function (field) {
      var id = slug(field.id);
      if (!fieldset || clean(field.section) !== section) {
        section = clean(field.section);
        fieldset = el("fieldset", "fm-group");
        if (section) fieldset.appendChild(el("legend", "", section));
        form.appendChild(fieldset);
      }
      var box, hint = clean(field.hint) ? el("p", "fm-hint", clean(field.hint)) : null;
      if (field.type === "radio" || field.type === "multi" || field.type === "rating") {
        var made = group(field, id);
        box = made[0];
        if (hint) box.appendChild(hint);
        box.appendChild(made[1]);
      } else {
        box = el("div", "fm-field fm-" + field.type);
        var label = el("label", "", clean(field.label) || id);
        label.setAttribute("for", "f-" + id);
        star(field, label);
        box.appendChild(label);
        if (hint) box.appendChild(hint);
        box.appendChild(control(field, id));
      }
      box.setAttribute("data-id", id);
      fieldset.appendChild(box);
      var spec = { id: id, type: field.type, required: !!field.required, min: null, max: null, pattern: "", accept: [], options: [] };
      if (LENGTHS.indexOf(field.type) >= 0) { spec.min = whole(field.min); spec.max = whole(field.max); spec.pattern = clean(field.pattern, 200); }
      if (field.type === "number" || field.type === "slider") { var lo = Number(field.min), hi = Number(field.max); spec.min = text(field.min).trim() !== "" && isFinite(lo) ? lo : null; spec.max = text(field.max).trim() !== "" && isFinite(hi) ? hi : null; }
      if (field.type === "rating") { spec.min = 1; spec.max = whole(field.max) || 5; }
      if (field.type === "file") { spec.accept = accepted(field); spec.max = Number(field.max) > 0 ? Number(field.max) : null; }
      if (CHOICES.indexOf(field.type) >= 0) spec.options = options(field).map(function (o) { return o.value; });
      specs.push(spec);
    });
    var send = el("div", "fm-send"), button = el("button", "fm-submit", t("Submit")), status = el("p", "fm-status");
    button.type = "submit";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    send.appendChild(button);
    send.appendChild(status);
    form.appendChild(send);
    shell.appendChild(form);
    var done = el("section", "fm-done");
    done.hidden = true;
    done.tabIndex = -1;
    done.appendChild(el("h2", "", t("Response sent")));
    done.appendChild(el("p", "fm-message", clean(model.message, 300) || t("Thank you: your response has been recorded.")));
    if (model.another !== false) { var again = el("button", "fm-again", t("Submit another response")); again.type = "button"; done.appendChild(again); }
    shell.appendChild(done);
    var live = el("p", "fm-live");
    live.setAttribute("aria-live", "polite");
    shell.appendChild(live);
    var island = JSON.stringify({ collect: true, fields: specs, maxFile: limits.maxFile || 10, short: limits.short || 500, long: limits.long || 5000 });
    return { shell: shell, island: island };
  }

  root.CarlEgidFormCollect = { TYPES: TYPES, collecting: collecting, settings: settings, extras: extras, shape: shape,
                               lines: lines, draw: draw };
})(window);
