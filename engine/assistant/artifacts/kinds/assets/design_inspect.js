// The design kind, the Inspect panel beside the canvas: the selected element's position, size, colours (hex), stroke,
// corner radius, font, size, weight and opacity, each editable (one undo step per field and element); the canvas's
// size and background when nothing is selected; the element's CSS with "Copy CSS"; align (left, centre, right, top,
// middle, bottom: to the selection, or to the canvas for one element) and distribute, group / ungroup (a group moves,
// aligns and is selected as one).
//
//   CarlEgidDesignInspect.attach(design, hooks{chosen(), select(ids), changed(note, merge), nextGroup()}, t)
//     -> {update(), align(where), distribute(axis), group(), ungroup(), toggle(), units(shapes), box(shape)}
(function (root) {
  "use strict";
  var COLOUR = /^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgba?\([\d\s.,%]+\))$/, FONT = /^[A-Za-z0-9 ,"'_-]{1,120}$/;
  var NAMES = { rect: "Rectangle", ellipse: "Ellipse", line: "Line", text: "Text", image: "Picture" };

  function box(s) { return { x: Math.min(s.x, s.x + s.w), y: Math.min(s.y, s.y + s.h), w: Math.abs(s.w), h: Math.abs(s.h) }; }
  function union(boxes) {
    var x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    boxes.forEach(function (b) { x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); });
    return { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
  }
  function round(n) { return Math.round(n * 100) / 100; }
  // the selection as units: a group's shapes together, every other shape by itself
  function units(shapes) {
    var found = {}, list = [];
    shapes.forEach(function (s) {
      var key = s.group ? "g:" + s.group : "s:" + s.id;
      if (!found[key]) { found[key] = { shapes: [] }; list.push(found[key]); }
      found[key].shapes.push(s);
    });
    list.forEach(function (u) { u.box = union(u.shapes.map(box)); });
    return list;
  }
  function shift(unit, dx, dy) { unit.shapes.forEach(function (s) { s.x = round(s.x + dx); s.y = round(s.y + dy); }); }

  function css(s) {
    var b = box(s), out = ["/* " + (NAMES[s.type] || s.type) + " */", "position: absolute;", "left: " + round(b.x) + "px;", "top: " + round(b.y) + "px;"];
    function ref(field) { return s.refs && s.refs[field] ? " /* " + s.refs[field] + " */" : ""; }
    if (s.type === "line") {
      var length = Math.hypot(s.w, s.h), angle = Math.atan2(s.h, s.w) * 180 / Math.PI;
      out = out.slice(0, 2).concat(["left: " + round(s.x) + "px;", "top: " + round(s.y) + "px;", "width: " + round(length) + "px;", "height: 0;",
        "border-top: " + s.stroke_width + "px solid " + s.stroke + ";" + ref("stroke"), "transform: rotate(" + round(angle) + "deg);", "transform-origin: 0 0;"]);
    } else {
      out.push("width: " + round(b.w) + "px;", "height: " + round(b.h) + "px;");
      if (s.type === "rect" || s.type === "ellipse") {
        if (s.fill && s.fill !== "none") out.push("background: " + s.fill + ";" + ref("fill"));
        if (s.stroke && s.stroke !== "none" && s.stroke_width > 0) out.push("border: " + s.stroke_width + "px solid " + s.stroke + ";" + ref("stroke"));
        out.push("border-radius: " + (s.type === "ellipse" ? "50%" : (s.radius || 0) + "px") + ";" + (s.type === "rect" ? ref("radius") : ""));
      } else if (s.type === "text") {
        out.push("color: " + s.color + ";" + ref("color"));
        if (s.font) out.push("font-family: " + s.font + ";" + ref("font"));
        out.push("font-size: " + s.size + "px;" + ref("size"), "font-weight: " + (s.weight === "bold" ? 700 : 400) + ";", "line-height: 1.2;", "white-space: pre;");
      } else if (s.type === "image") out.push("object-fit: fill;");
    }
    if (s.opacity !== undefined && s.opacity < 1) out.push("opacity: " + s.opacity + ";");
    return out.join("\n");
  }

  function attach(design, hooks, t) {
    var panel = document.querySelector("aside.inspect"), title = panel.querySelector(".in-title"), fields = panel.querySelector(".in-fields");
    var code = panel.querySelector(".in-css code"), copy = panel.querySelector('[data-inspect="copy"]'), toggleButton = document.querySelector('[data-tool="inspect"]');
    var built = "";

    // ----- the fields ----------------------------------------------------------------------------------------------
    function spec(shapes) {
      if (!shapes.length) return [["canvas-w", "Width", "number"], ["canvas-h", "Height", "number"], ["background", "Background", "colour"]];
      var list = [["x", "X", "number"], ["y", "Y", "number"], ["w", "Width", "number", shapes.length > 1], ["h", "Height", "number", shapes.length > 1]];
      if (shapes.length === 1) {
        var s = shapes[0];
        if (s.type === "rect" || s.type === "ellipse") list.push(["fill", "Fill", "colour"]);
        if (s.type === "text") list.push(["color", "Colour", "colour"], ["font", "Font", "text"], ["size", "Size", "number"], ["weight", "Weight", "weight"]);
        if (s.type !== "text" && s.type !== "image") list.push(["stroke", "Stroke", "colour"], ["stroke_width", "Stroke width", "number"]);
        if (s.type === "rect") list.push(["radius", "Corner radius", "number"]);
      }
      list.push(["opacity", "Opacity", "percent"]);
      return list;
    }
    function value(shapes, field) {
      if (field === "canvas-w") return design.width;
      if (field === "canvas-h") return design.height;
      if (field === "background") return design.background;
      if (shapes.length > 1 && "xywh".indexOf(field) >= 0) return round(union(shapes.map(box))[field]);
      var s = shapes[0];
      if ("xywh".indexOf(field) >= 0 && s.type !== "line") return round(box(s)[field]);
      if (field === "opacity") return Math.round((s.opacity === undefined ? 1 : s.opacity) * 100);
      return s[field] === undefined ? "" : s[field];
    }
    function input(field, kind, readOnly) {
      var node;
      if (kind === "weight") {
        node = document.createElement("select");
        [["normal", "Normal"], ["bold", "Bold"]].forEach(function (pair) {
          var option = document.createElement("option");
          option.value = pair[0];
          option.textContent = t(pair[1]);
          node.appendChild(option);
        });
      } else {
        node = document.createElement("input");
        node.type = kind === "number" || kind === "percent" ? "number" : "text";
        if (kind === "percent") { node.min = "0"; node.max = "100"; node.step = "1"; }
        if (kind === "number") node.step = "1";
        if (kind === "colour") node.spellcheck = false;
      }
      node.setAttribute("data-field", field);
      if (readOnly) node.readOnly = true;
      return node;
    }
    function build(shapes) {
      fields.textContent = "";
      spec(shapes).forEach(function (row) {
        var field = row[0], kind = row[2], label = document.createElement("label"), name = document.createElement("span");
        label.className = "in-field in-" + kind;
        name.textContent = t(row[1]);
        label.appendChild(name);
        if (kind === "colour") {
          var wrap = document.createElement("span"), swatch = document.createElement("input");
          wrap.className = "in-pair";
          swatch.type = "color";
          swatch.setAttribute("data-swatch", field);
          swatch.setAttribute("aria-label", t(row[1]));
          swatch.tabIndex = -1;
          wrap.append(swatch, input(field, kind));
          label.appendChild(wrap);
        } else label.appendChild(input(field, kind, row[3]));
        var token = document.createElement("code");
        token.className = "in-token";
        token.setAttribute("data-token-of", field);
        label.appendChild(token);
        fields.appendChild(label);
      });
    }
    function fill(shapes) {
      fields.querySelectorAll("[data-field]").forEach(function (node) {
        var field = node.getAttribute("data-field");
        if (node === document.activeElement) return;
        node.value = value(shapes, field);
      });
      fields.querySelectorAll("[data-swatch]").forEach(function (node) {
        var v = String(value(shapes, node.getAttribute("data-swatch")));
        var hex = /^#[0-9a-fA-F]{6}$/.test(v);
        node.value = hex ? v : "#000000";
        node.parentNode.classList.toggle("in-none", !hex);
      });
      fields.querySelectorAll("[data-token-of]").forEach(function (node) {
        var field = node.getAttribute("data-token-of"), s = shapes.length === 1 ? shapes[0] : null;
        node.textContent = s && s.refs && s.refs[field] ? s.refs[field] : field === "background" && design.background_ref ? design.background_ref : "";
      });
    }
    function update() {
      if (panel.hidden) return;
      var shapes = hooks.chosen(), signature = shapes.map(function (s) { return s.id + ":" + s.type; }).join(",");
      if (signature !== built || !fields.children.length) { build(shapes); built = signature; }
      fill(shapes);
      title.textContent = !shapes.length ? t("Canvas") : shapes.length === 1 ? t(NAMES[shapes[0].type] || "Text")
        : t("{count} selected", { count: shapes.length });
      code.textContent = shapes.length ? shapes.slice(0, 20).map(css).join("\n\n")
        : "/* " + t("Canvas") + " */\nwidth: " + design.width + "px;\nheight: " + design.height + "px;\nbackground: " + design.background + ";";
      panel.querySelectorAll("[data-align]").forEach(function (b) {
        var what = b.getAttribute("data-align"), count = units(shapes).length;
        b.disabled = what.indexOf("dist") === 0 ? count < 3 : what === "group" ? shapes.length < 2 : what === "ungroup" ? !shapes.some(function (s) { return s.group; }) : !shapes.length;
      });
    }

    // an edit of a field: every chosen shape (or the canvas), one undo step per field and selection
    function set(field, raw) {
      var shapes = hooks.chosen(), key = "inspect:" + field + ":" + shapes.map(function (s) { return s.id; }).join(",");
      if (field === "canvas-w" || field === "canvas-h") {
        var side = Math.max(50, Math.min(10000, Math.round(parseFloat(raw))));
        if (!isFinite(side)) return;
        design[field === "canvas-w" ? "width" : "height"] = side;
      } else if (field === "background") {
        if (!COLOUR.test(String(raw).trim())) return false;
        design.background = String(raw).trim();
        delete design.background_ref;
      } else if (field === "x" || field === "y") {
        var at = parseFloat(raw);
        if (!isFinite(at)) return;
        var whole = union(shapes.map(box)), move = at - whole[field];
        shapes.forEach(function (s) { s[field] = round(s[field] + move); });
      } else if (field === "w" || field === "h") {
        var length = parseFloat(raw);
        if (!isFinite(length) || shapes.length !== 1) return;
        var s = shapes[0];
        s[field] = s.type === "line" ? round(length) : Math.max(1, round(length));
      } else if (field === "opacity") {
        var share = parseFloat(raw);
        if (!isFinite(share)) return;
        share = Math.max(0, Math.min(100, share)) / 100;
        shapes.forEach(function (s) { if (share >= 1) delete s.opacity; else s.opacity = round(share); });
      } else {
        var target = shapes[0];
        if (!target) return;
        if (field === "fill" || field === "stroke" || field === "color") {
          var colour = String(raw).trim();
          if (!(COLOUR.test(colour) || (colour === "none" && field !== "color"))) return false;
          target[field] = colour;
        } else if (field === "font") {
          var font = String(raw).trim();
          if (font && !FONT.test(font)) return false;
          target.font = font;
        } else if (field === "weight") target.weight = raw === "bold" ? "bold" : "normal";
        else {
          var number = parseFloat(raw);
          if (!isFinite(number)) return;
          var limits = { size: [4, 400], stroke_width: [0, 100], radius: [0, 1000] }[field] || [0, 10000];
          target[field] = round(Math.max(limits[0], Math.min(limits[1], number)));
        }
        if (target.refs) delete target.refs[field];      // a value of its own: no longer the token's
      }
      hooks.changed("", key);
      return true;
    }
    fields.addEventListener("input", function (event) {
      var node = event.target, swatch = node.getAttribute("data-swatch");
      if (swatch) { if (set(swatch, node.value) !== false) fill(hooks.chosen()); return; }
      if (node.type === "number") set(node.getAttribute("data-field"), node.value);
    });
    fields.addEventListener("change", function (event) {
      var node = event.target, field = node.getAttribute("data-field");
      if (!field || node.type === "number") return;
      node.classList.toggle("in-bad", set(field, node.value) === false);
    });

    // ----- align, distribute, group --------------------------------------------------------------------------------
    function align(where) {
      var list = units(hooks.chosen());
      if (!list.length) return;
      var ref = list.length === 1 ? { x: 0, y: 0, w: design.width, h: design.height } : union(list.map(function (u) { return u.box; }));
      list.forEach(function (u) {
        var b = u.box;
        var dx = { left: ref.x - b.x, centre: ref.x + ref.w / 2 - (b.x + b.w / 2), right: ref.x + ref.w - (b.x + b.w) }[where] || 0;
        var dy = { top: ref.y - b.y, middle: ref.y + ref.h / 2 - (b.y + b.h / 2), bottom: ref.y + ref.h - (b.y + b.h) }[where] || 0;
        shift(u, dx, dy);
      });
      hooks.changed();
    }
    function distribute(axis) {
      var list = units(hooks.chosen()), x = axis === "h";
      if (list.length < 3) return;
      list.sort(function (a, b) { return x ? a.box.x - b.box.x : a.box.y - b.box.y; });
      var first = list[0].box, last = list[list.length - 1].box;
      var span = x ? last.x + last.w - first.x : last.y + last.h - first.y;
      var filled = list.reduce(function (sum, u) { return sum + (x ? u.box.w : u.box.h); }, 0), gap = (span - filled) / (list.length - 1);
      var at = x ? first.x : first.y;
      list.forEach(function (u) {
        if (x) shift(u, at - u.box.x, 0); else shift(u, 0, at - u.box.y);
        at += (x ? u.box.w : u.box.h) + gap;
      });
      hooks.changed();
    }
    function group() {
      var shapes = hooks.chosen();
      if (shapes.length < 2) return;
      var id = hooks.nextGroup();
      shapes.forEach(function (s) { s.group = id; });
      hooks.changed(t("Grouped"));
    }
    function ungroup() {
      var shapes = hooks.chosen().filter(function (s) { return s.group; });
      if (!shapes.length) return;
      shapes.forEach(function (s) { delete s.group; });
      hooks.changed(t("Ungrouped"));
    }
    panel.addEventListener("click", function (event) {
      var button = event.target.closest("[data-align]");
      if (!button) return;
      var what = button.getAttribute("data-align");
      if (what === "group") group();
      else if (what === "ungroup") ungroup();
      else if (what === "dist-h" || what === "dist-v") distribute(what.slice(5));
      else align(what);
    });

    // ----- Copy CSS ------------------------------------------------------------------------------------------------
    copy.addEventListener("click", function () {
      var text = code.textContent;
      function done() { hooks.say(t("CSS copied")); }
      function fallback() {                          // no clipboard for the frame: the text selected and copied
        var range = document.createRange();
        range.selectNodeContents(code);
        var picked = root.getSelection();
        picked.removeAllRanges();
        picked.addRange(range);
        try { if (document.execCommand("copy")) done(); } catch (error) { /* the text stays selected for Ctrl+C */ }
      }
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
      else fallback();
    });

    function toggle(open) {
      panel.hidden = open === undefined ? !panel.hidden : !open;
      if (toggleButton) toggleButton.setAttribute("aria-pressed", String(!panel.hidden));
      document.querySelector("main.design").classList.toggle("inspecting", !panel.hidden);
      update();
    }
    if (toggleButton) toggleButton.addEventListener("click", function () { toggle(); });
    toggle(root.innerWidth >= 900);
    return { update: update, align: align, distribute: distribute, group: group, ungroup: ungroup, toggle: toggle, units: units, box: box, css: css };
  }

  root.CarlEgidDesignInspect = { attach: attach };
})(window);
