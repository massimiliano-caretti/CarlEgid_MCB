// The design kind, tokens in the page: shape values that name a token ("{colors.primary}") drawn with it, the token
// swatches of the toolbar (a click gives the selected shape that token), the token sheet of a design system (each
// value edited in place, "Add" for a new one), and design.json written back with the references kept.
//
//   CarlEgidDesignTokens.attach(design, {selected(), selection(), changed(note)}) -> {refresh(), applyToken(ref), saved()}
//                                         (a swatch gives every selected shape the token: selection(), else selected())
//   CarlEgidDesignTokens.saved(design)    the design as design.json keeps it (mirrors design.py saved)
// Values are checked as design_tokens.py checks them before anything is drawn.
(function (root) {
  "use strict";
  var REF = /^\{\s*(colors|fonts|spacing|radii|sizes)\.([A-Za-z0-9_-]{1,40})\s*\}$/;
  var COLOUR = /^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgba?\([\d\s.,%]+\))$/;
  var FONT = /^[A-Za-z0-9 ,"'_-]{1,120}$/;
  var NAME = /^[A-Za-z0-9_-]{1,40}$/;
  var FIELDS = { fill: "colour", stroke: "colour", color: "colour", font: "font", x: "number", y: "number",
                 w: "number", h: "number", radius: "number", size: "number", stroke_width: "number" };
  var DEFAULTS = { colors: "#ae5630", fonts: "Georgia, serif", spacing: 16, radii: 8, sizes: 24 };

  function check(group, value) {
    if (group === "colors") return COLOUR.test(String(value).trim()) ? String(value).trim() : null;
    if (group === "fonts") return FONT.test(String(value).trim()) ? String(value).trim() : null;
    var number = parseFloat(value);
    return isFinite(number) && number >= 0 && number <= 10000 ? Math.round(number * 100) / 100 : null;
  }
  function merged(design) {
    var out = {};
    [design.imported || {}, design.tokens || {}].forEach(function (set) {
      Object.keys(set).forEach(function (group) {
        out[group] = out[group] || {};
        Object.keys(set[group]).forEach(function (name) { out[group][name] = set[group][name]; });
      });
    });
    return out;
  }
  function resolve(tokens, ref, kind) {
    var found = REF.exec(String(ref || ""));
    if (!found) return null;
    var group = found[1];
    if ((kind === "colour" && group !== "colors") || (kind === "font" && group !== "fonts") ||
        (kind === "number" && ["spacing", "radii", "sizes"].indexOf(group) < 0)) return null;
    var value = (tokens[group] || {})[found[2]];
    return value === undefined ? null : value;
  }
  function saved(design) {
    var out = {};
    ["width", "height", "background", "role", "system", "tokens"].forEach(function (key) {
      if (design[key] !== undefined && design[key] !== "") out[key] = design[key];
    });
    if (design.background_ref) out.background = design.background_ref;
    out.shapes = design.shapes.map(function (shape) {
      var item = {};
      Object.keys(shape).forEach(function (key) {
        if (key !== "refs" && shape[key] !== "" && shape[key] !== null && shape[key] !== undefined) item[key] = shape[key];
      });
      Object.keys(shape.refs || {}).forEach(function (key) { item[key] = shape.refs[key]; });
      return item;
    });
    return out;
  }

  function attach(design, hooks) {
    var t = root.CarlEgidOffice ? root.CarlEgidOffice.t : function (text) { return text; };
    function refresh() {
      var tokens = merged(design);
      design.shapes.forEach(function (shape) {
        Object.keys(shape.refs || {}).forEach(function (field) {
          var value = resolve(tokens, shape.refs[field], FIELDS[field]);
          if (value === null) delete shape.refs[field]; else shape[field] = value;
        });
      });
      if (design.background_ref) {
        var background = resolve(tokens, design.background_ref, "colour");
        if (background !== null) design.background = background;
      }
      paintSwatches(tokens);
    }
    function applyToken(ref) {
      var shapes = (hooks.selection ? hooks.selection() : [hooks.selected()]).filter(function (s) { return s && s.type !== "image"; });
      var value = resolve(merged(design), ref, "colour");
      if (!shapes.length || value === null) return;
      shapes.forEach(function (shape) {
        var field = shape.type === "text" ? "color" : shape.type === "line" ? "stroke" : "fill";
        shape[field] = value;
        shape.refs = shape.refs || {};
        shape.refs[field] = ref;
      });
      hooks.changed();
    }
    function paintSwatches(tokens) {
      var box = document.querySelector(".tk-swatches");
      if (!box) return;
      box.textContent = "";
      Object.keys(tokens.colors || {}).forEach(function (name) {
        var swatch = document.createElement("button");
        swatch.type = "button";
        swatch.className = "tk-swatch";
        swatch.setAttribute("data-token", "{colors." + name + "}");
        swatch.title = name;
        swatch.setAttribute("aria-label", name);
        swatch.style.background = tokens.colors[name];
        box.appendChild(swatch);
      });
      box.hidden = !box.children.length;
    }
    document.addEventListener("click", function (event) {
      var swatch = event.target.closest(".tk-swatch");
      if (swatch) applyToken(swatch.getAttribute("data-token"));
    });

    // the token sheet of a design system
    var sheet = document.querySelector(".tk-sheet");
    function item(group, name, value) {
      var row = document.createElement("div");
      row.className = "tk-item";
      var sample = document.createElement("span"), code = document.createElement("code"), input = document.createElement("input");
      code.textContent = name;
      input.setAttribute("data-group", group);
      input.setAttribute("data-name", name);
      input.setAttribute("aria-label", name);
      if (group === "colors") { input.type = /^#[0-9a-fA-F]{6}$/.test(value) ? "color" : "text"; sample.className = "tk-chip"; sample.style.background = value; }
      else if (group === "fonts") { input.type = "text"; sample.className = "tk-sample"; sample.textContent = "Aa Bb 123"; sample.style.fontFamily = value; }
      else { input.type = "number"; input.min = "0"; input.max = "10000"; sample.className = "tk-measure tk-" + group; sample.style.setProperty("--tk-value", value + "px"); }
      input.value = value;
      row.append(sample, code, input);
      return row;
    }
    if (sheet) {
      sheet.addEventListener("input", function (event) {
        var input = event.target.closest("[data-group][data-name]");
        if (!input) return;
        var group = input.getAttribute("data-group"), name = input.getAttribute("data-name");
        var value = check(group, input.value);
        input.classList.toggle("tk-bad", value === null);
        if (value === null) return;
        design.tokens = design.tokens || {};
        design.tokens[group] = design.tokens[group] || {};
        design.tokens[group][name] = value;
        var sample = input.parentNode.querySelector(".tk-chip, .tk-sample, .tk-measure");
        if (sample && group === "colors") sample.style.background = value;
        else if (sample && group === "fonts") sample.style.fontFamily = value;
        else if (sample) sample.style.setProperty("--tk-value", value + "px");
        refresh();
        hooks.changed();
      });
      sheet.addEventListener("click", function (event) {
        var add = event.target.closest("[data-add]");
        if (!add) return;
        var group = add.getAttribute("data-add");
        design.tokens = design.tokens || {};
        design.tokens[group] = design.tokens[group] || {};
        var number = Object.keys(design.tokens[group]).length + 1, name = group.replace(/s$/, "").replace(/ie$/, "ius") + "-" + number;
        while (design.tokens[group][name]) { number += 1; name = name.replace(/-\d+$/, "-" + number); }
        if (!NAME.test(name)) return;
        design.tokens[group][name] = DEFAULTS[group];
        add.parentNode.querySelector(".tk-items").appendChild(item(group, name, DEFAULTS[group]));
        refresh();
        hooks.changed(t("Added {type}", { type: name }));
      });
    }
    var from = document.querySelector(".tk-from");
    if (from) from.textContent = t("Tokens from {title}", { title: from.getAttribute("data-title") || "" });
    refresh();
    return { refresh: refresh, applyToken: applyToken, saved: function () { return saved(design); } };
  }

  var api = { attach: attach, saved: saved, resolve: resolve, merged: merged, check: check };
  root.CarlEgidDesignTokens = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
