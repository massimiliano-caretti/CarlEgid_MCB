// The spreadsheet kind, the side panels and pop-ups (a part of sheet.js, see CarlEgidSheetParts): conditional
// formatting rules, data validation (a dropdown list from items or a range, a check box; strict lists refuse other
// values), find & replace, the note of a cell (a corner mark, read by hovering), and the dropdown of a list cell.
// CarlEgidSheetUI (h, panel, pop) is shared with sheet_filter.js and sheet_chart.js.
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, Ops = root.CarlEgidSheetOps, Fmt = root.CarlEgidSheetFormat;

  function h(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "on") Object.keys(attrs.on).forEach(function (ev) { e.addEventListener(ev, attrs.on[ev]); });
      else if (attrs[k] !== undefined && attrs[k] !== null && attrs[k] !== false) e.setAttribute(k, attrs[k] === true ? "" : attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  var UI = root.CarlEgidSheetUI = { h: h };
  var main = document.querySelector("main.sheet"), panelEl = h("div", { "class": "sh-panel", role: "dialog", hidden: true });
  var popEl = h("div", { "class": "sh-pop", role: "listbox", hidden: true });
  main.appendChild(panelEl);
  main.appendChild(popEl);
  [panelEl, popEl].forEach(function (box) {
    box.addEventListener("keydown", function (event) { if (event.key === "Escape") { UI.closePop(); UI.closePanel(); event.stopPropagation(); } });
  });
  UI.panel = function (title, t, build) {
    panelEl.textContent = "";
    var close = h("button", { type: "button", "class": "x", "aria-label": t("Close"), text: "✕", on: { click: UI.closePanel } });
    panelEl.appendChild(h("h2", {}, [h("span", { text: title }), close]));
    build(panelEl);
    panelEl.hidden = false;
    var first = panelEl.querySelector("input,select,textarea");
    if (first) first.focus();
  };
  UI.closePanel = function () { panelEl.hidden = true; panelEl.textContent = ""; };
  UI.panelOpen = function () { return !panelEl.hidden; };
  UI.field = function (label, input) { return h("div", {}, [h("label", { "class": "f", text: label }), input]); };
  UI.select = function (options, value) {
    var s = h("select", {});
    options.forEach(function (o) { var opt = h("option", { value: o[0], text: o[1] }); if (o[0] === value) opt.selected = true; s.appendChild(opt); });
    return s;
  };
  // a pop-up under a box of the canvas (or at client coordinates with fixed=true)
  UI.pop = function (x, y, build) {
    popEl.textContent = "";
    build(popEl);
    popEl.hidden = false;
    var b = main.getBoundingClientRect();
    popEl.style.left = Math.max(4, Math.min(x - b.left, b.width - popEl.offsetWidth - 8)) + "px";
    popEl.style.top = Math.max(4, Math.min(y - b.top, b.height - popEl.offsetHeight - 8)) + "px";
  };
  UI.closePop = function () { popEl.hidden = true; popEl.textContent = ""; };
  UI.popOpen = function () { return !popEl.hidden; };
  document.addEventListener("pointerdown", function (event) {
    if (!popEl.hidden && !popEl.contains(event.target) && !event.target.closest(".dd-btn,.flt")) UI.closePop();
  }, true);
  UI.value = function (text) {                      // a number when the text is one
    var s = String(text).trim();
    return s !== "" && !isNaN(Number(s)) ? Number(s) : s;
  };

  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, A = ctx.actions, view = ctx.view;

    // ----- conditional formatting ----------------------------------------------------------------------------
    var CF = [["gt", t("Greater than")], ["lt", t("Less than")], ["ge", t("At least")], ["le", t("At most")],
              ["eq", t("Equal to")], ["ne", t("Not equal to")], ["between", t("Between")], ["text", t("Text contains")],
              ["top", t("Top N")], ["bottom", t("Bottom N")], ["scale", t("Colour scale")], ["bar", t("Data bar")]];
    function describe(rule) {
      var name = (CF.filter(function (x) { return x[0] === rule.type; })[0] || [0, rule.type])[1];
      var what = rule.type === "between" ? rule.value + " – " + rule.value2 : rule.type === "text" ? "“" + rule.text + "”"
        : rule.type === "top" || rule.type === "bottom" ? String(rule.n) : rule.value !== undefined ? String(rule.value) : "";
      return rule.range + " · " + name + (what ? " " + what : "");
    }
    function ruleList(key, describeFn, swatchOf) {
      var list = h("ul", { "class": "list" });
      (ctx.sheet()[key] || []).forEach(function (rule, i) {
        var swatch = swatchOf ? h("i", { "class": "swatch-i", style: "background:" + swatchOf(rule) }) : null;
        list.appendChild(h("li", {}, [swatch, h("span", { text: describeFn(rule) }), h("button", { type: "button", "aria-label": t("Delete"), text: "✕",
          on: { click: function () {
            ctx.change(function () { var s = ctx.sheet(); s[key].splice(i, 1); if (!s[key].length) delete s[key]; }, { props: true });
            open[key]();
          } } })]));
      });
      return list;
    }
    var open = {};
    open.cf = A.cf = function () {
      UI.panel(t("Conditional formatting"), t, function (p) {
        var where = h("input", { value: ctx.label(ctx.range()), spellcheck: "false" }), type = UI.select(CF, "gt");
        var value = h("input", {}), value2 = h("input", {}), fill = h("input", { type: "color", value: "#fbe3d6" });
        var color = h("input", { type: "color", value: "#934526" }), useColor = h("input", { type: "checkbox" }), msg = h("div", { "class": "note-msg" });
        var second = UI.field(t("and"), value2), firstField = UI.field(t("Value"), value);
        var colours = h("div", { "class": "line" }, [h("span", { text: t("Fill") }), fill, h("label", {}, [useColor, " " + t("Text colour")]), color]);
        function shape() {
          var k = type.value;
          second.hidden = k !== "between";
          firstField.hidden = k === "scale" || k === "bar";
          firstField.querySelector("label").textContent = k === "top" || k === "bottom" ? "N" : k === "text" ? t("Text") : t("Value");
          colours.hidden = k === "scale" || k === "bar";
        }
        type.addEventListener("change", shape);
        var add = h("button", { type: "button", "class": "primary", text: t("Add rule"), on: { click: function () {
          var box = Fmt.box(where.value.trim().toUpperCase()), k = type.value;
          if (!box) { msg.textContent = t("Not a range: {range}", { range: where.value }); return; }
          var rule = { range: ctx.label(box), type: k };
          if (k === "text") rule.text = value.value;
          else if (k === "top" || k === "bottom") rule.n = Math.max(1, Math.min(1000, parseInt(value.value, 10) || 10));
          else if (k === "scale") rule.colors = ["#f8d7c4", "#ae5630"];
          else if (k === "bar") rule.color = "#d9825b";
          else { rule.value = UI.value(value.value); if (k === "between") rule.value2 = UI.value(value2.value); }
          if ((k === "text" && !rule.text) || (rule.value === "" && k !== "text")) { msg.textContent = t("Write a value"); return; }
          if (k !== "scale" && k !== "bar") { rule.fill = fill.value; if (useColor.checked) rule.color = color.value; }
          ctx.change(function () { var s = ctx.sheet(); (s.cf = s.cf || []).push(rule); }, { props: true });
          open.cf();
        } } });
        [UI.field(t("Apply to range"), where), UI.field(t("Format cells if"), type), firstField, second, colours,
         h("div", { "class": "line" }, [add]), msg, ruleList("cf", describe, function (r) { return r.fill || r.color || (r.colors ? r.colors[1] : "#ccc"); })]
          .forEach(function (x) { p.appendChild(x); });
        shape();
      });
    };

    // ----- data validation -----------------------------------------------------------------------------------
    function rulesAt(r, c) {
      return (ctx.sheet().validation || []).filter(function (v) { var b = Fmt.box(v.range); return b && r >= b.r1 && r <= b.r2 && c >= b.c1 && c <= b.c2; });
    }
    ctx.checkbox = function (r, c) { var list = ctx.sheet().validation; return !!list && rulesAt(r, c).some(function (v) { return v.type === "checkbox"; }); };
    function listOf(rule) {
      if (rule.values) return rule.values;
      var src = rule.source || "", bang = src.lastIndexOf("!"), sheetName = bang >= 0 ? src.slice(0, bang).replace(/^'|'$/g, "") : null;
      var b = Fmt.box(bang >= 0 ? src.slice(bang + 1) : src), book = ctx.book(), s = sheetName ? book.sheetIndex(sheetName) : ctx.active(), out = [];
      if (!b || s < 0) return out;
      for (var r = b.r1; r <= Math.min(b.r2, b.r1 + 500); r++) for (var c = b.c1; c <= b.c2; c++) {
        var v = book.cellValue(s, r, c);
        if (v !== null && v !== "" && !F.isErr(v)) out.push(F.toText(v));
      }
      return out.filter(function (v, i) { return out.indexOf(v) === i; });
    }
    ctx.hooks.validate.push(function (r, c, made) {
      var rule = rulesAt(r, c).filter(function (v) { return v.type === "list" && v.strict !== false; })[0];
      if (!rule || !made || made.f || made.v === undefined) return null;
      var text = F.toText(made.v), ok = listOf(rule).some(function (v) { return v.toLowerCase() === text.toLowerCase(); });
      return ok ? null : t("Not in the list: {value}", { value: text });
    });
    open.validation = A.validation = function () {
      UI.panel(t("Data validation"), t, function (p) {
        var where = h("input", { value: ctx.label(ctx.range()), spellcheck: "false" });
        var type = UI.select([["list", t("Dropdown list")], ["checkbox", t("Checkbox")]], "list");
        var items = h("input", { placeholder: t("a, b, c or Lists!A1:A5") }), strict = h("input", { type: "checkbox", checked: true });
        var itemsField = UI.field(t("Items (comma separated) or a range"), items), strictLine = h("label", { "class": "line" }, [strict, t("Reject other values")]);
        var msg = h("div", { "class": "note-msg" });
        type.addEventListener("change", function () { itemsField.hidden = strictLine.hidden = type.value !== "list"; });
        var add = h("button", { type: "button", "class": "primary", text: t("Add"), on: { click: function () {
          var box = Fmt.box(where.value.trim().toUpperCase());
          if (!box) { msg.textContent = t("Not a range: {range}", { range: where.value }); return; }
          var rule = { range: ctx.label(box), type: type.value }, text = items.value.trim();
          if (rule.type === "list") {
            var src = /^(?:('[^']+'|[A-Za-z_][\w. ]*)!)?\$?[A-Za-z]{1,2}\$?\d+(:\$?[A-Za-z]{1,2}\$?\d+)?$/.test(text.replace(/^=/, ""));
            if (src) rule.source = text.replace(/^=/, "").replace(/\$/g, "");
            else rule.values = text.split(/[,;]/).map(function (s) { return s.trim(); }).filter(Boolean);
            if (!rule.source && !rule.values.length) { msg.textContent = t("Write the items"); return; }
            if (!strict.checked) rule.strict = false;
          }
          ctx.change(function () { var s = ctx.sheet(); (s.validation = s.validation || []).push(rule); }, { props: true });
          open.validation();
        } } });
        [UI.field(t("Apply to range"), where), UI.field(t("Kind"), type), itemsField, strictLine, h("div", { "class": "line" }, [add]), msg,
         ruleList("validation", function (v) { return v.range + " · " + (v.type === "checkbox" ? t("Checkbox") : (v.values || []).join(", ") || v.source); })]
          .forEach(function (x) { p.appendChild(x); });
      });
    };
    // the ▾ of a list cell, and its pop-up
    var dd = h("button", { type: "button", "class": "dd-btn", hidden: true, tabindex: "-1", "aria-label": t("Choose from the list") });
    view.canvas.appendChild(dd);
    function listRule() {
      var r = ctx.range();
      return r.r1 === r.r2 && r.c1 === r.c2 ? rulesAt(r.r1, r.c1).filter(function (v) { return v.type === "list"; })[0] : null;
    }
    function openList() {
      var rule = listRule(), r = ctx.range();
      if (!rule) return false;
      var box = dd.getBoundingClientRect(), current = F.toText(ctx.book().cellValue(ctx.active(), r.r1, r.c1));
      UI.pop(box.left - 160, box.bottom + 2, function (p) {
        listOf(rule).forEach(function (item) {
          p.appendChild(h("button", { type: "button", "class": "opt" + (item === current ? " on" : ""), role: "option", text: item, on: { click: function () {
            var name = F.cellName(r.r1, r.c1), made = Ops.parseInput(item, ctx.sheet().cells[name]);
            UI.closePop();
            ctx.setCell(r.r1, r.c1, made);
            ctx.wrap.focus();
          } } }));
        });
      });
      return true;
    }
    dd.addEventListener("pointerdown", function (event) { event.preventDefault(); event.stopPropagation(); if (UI.popOpen()) UI.closePop(); else openList(); });
    ctx.hooks.refresh.push(function () {
      var rule = (ctx.sheet().validation || []).length ? listRule() : null;
      dd.hidden = !rule;
      if (!rule) return;
      var r = ctx.range(), box = view.rect(r.r1, r.c1, r.r1, r.c1);
      dd.style.left = box.left + box.width - 22 + "px";
      dd.style.top = box.top + (box.height - 20) / 2 + "px";
    });
    ctx.hooks.pointer.push(function (event) {
      if (!event.target.classList.contains("chk")) return false;
      event.preventDefault();
      var at = view.cellAt(event.clientX, event.clientY), name = F.cellName(at.row, at.col), cell = ctx.sheet().cells[name] || {};
      var on = ctx.book().cellValue(ctx.active(), at.row, at.col) === true, made = JSON.parse(JSON.stringify(cell));
      delete made.f; made.v = !on;
      ctx.select(at.row, at.col);
      ctx.setCell(at.row, at.col, made);
      return true;
    });
    ctx.hooks.key.push(function (event) {
      if (event.key === "Escape" && (UI.popOpen() || UI.panelOpen())) { UI.closePop(); UI.closePanel(); return true; }
      if (event.key === "ArrowDown" && event.altKey) return openList();
      if (event.key === " " && ctx.checkbox(ctx.range().r1, ctx.range().c1)) {
        var r = ctx.range(), cell = ctx.sheet().cells[F.cellName(r.r1, r.c1)] || {}, made = JSON.parse(JSON.stringify(cell));
        delete made.f; made.v = ctx.book().cellValue(ctx.active(), r.r1, r.c1) !== true;
        ctx.setCell(r.r1, r.c1, made);
        return true;
      }
      return false;
    });

    // ----- find & replace ------------------------------------------------------------------------------------
    A.find = function () {
      UI.panel(t("Find and replace"), t, function (p) {
        var what = h("input", { type: "search" }), into = h("input", {}), matchCase = h("input", { type: "checkbox" });
        var whole = h("input", { type: "checkbox" }), formulas = h("input", { type: "checkbox" }), msg = h("div", { "class": "note-msg", "aria-live": "polite" });
        function cells() {
          return Object.keys(ctx.sheet().cells).map(function (n) { var p = F.parseCell(n); return [p.row, p.col, n]; })
            .sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
        }
        function textOf(name, row, col) {
          var cell = ctx.sheet().cells[name];
          if (formulas.checked && cell.f) return cell.f;
          return Ops.display(cell.f ? ctx.book().cellValue(ctx.active(), row, col) : (cell.v === undefined ? null : cell.v), cell);
        }
        function matcher() {
          var q = what.value;
          if (!q) return null;
          var flags = matchCase.checked ? "g" : "gi", body = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
          return new RegExp(whole.checked ? "^" + body + "$" : body, flags);
        }
        function next() {
          var re = matcher();
          if (!re) return null;
          var list = cells(), r = ctx.range(), start = 0;
          for (var i = 0; i < list.length; i++) if (list[i][0] > r.r1 || (list[i][0] === r.r1 && list[i][1] > r.c1)) { start = i; break; } else start = i + 1;
          for (var k = 0; k < list.length; k++) {
            var item = list[(start + k) % list.length];
            re.lastIndex = 0;
            if (re.test(textOf(item[2], item[0], item[1]))) return item;
          }
          return null;
        }
        function replaced(name, re) {                // the cell with the text replaced, or null when nothing changes
          var cell = ctx.sheet().cells[name];
          if (cell.f && !formulas.checked) return null;
          var before = cell.f || ctx.rawText(cell), after = before.replace(re, into.value);
          return after === before ? null : Ops.parseInput(after, cell);
        }
        var find = h("button", { type: "button", "class": "primary", text: t("Find next"), on: { click: function () {
          var hit = next();
          msg.textContent = hit ? "" : t("No match");
          if (hit) ctx.select(hit[0], hit[1]);
        } } });
        var one = h("button", { type: "button", text: t("Replace"), on: { click: function () {
          var re = matcher(), r = ctx.range(), name = F.cellName(r.r1, r.c1);
          if (!re || !ctx.sheet().cells[name]) { find.click(); return; }
          var made = replaced(name, re);
          if (made) ctx.setCell(r.r1, r.c1, made);
          find.click();
        } } });
        var all = h("button", { type: "button", text: t("Replace all"), on: { click: function () {
          var re = matcher();
          if (!re) return;
          var changes = {};
          cells().forEach(function (item) { re.lastIndex = 0; if (re.test(textOf(item[2], item[0], item[1]))) { var made = replaced(item[2], re); if (made) changes[item[2]] = made; } });
          var list = Object.keys(changes);
          if (list.length) ctx.change(function () { list.forEach(function (n) { ctx.sheet().cells[n] = changes[n]; }); }, { cells: list.length <= 20000 ? list : undefined });
          msg.textContent = t("Replaced {count}", { count: list.length });
        } } });
        what.addEventListener("keydown", function (event) { if (event.key === "Enter") { event.preventDefault(); find.click(); } });
        [UI.field(t("Find"), what), UI.field(t("Replace with"), into), h("label", { "class": "line" }, [matchCase, t("Match case")]),
         h("label", { "class": "line" }, [whole, t("Whole cell")]), h("label", { "class": "line" }, [formulas, t("Search in formulas")]),
         h("div", { "class": "line" }, [find, one, all]), msg].forEach(function (x) { p.appendChild(x); });
      });
    };

    // ----- notes ---------------------------------------------------------------------------------------------
    A.note = function () {
      var r = ctx.range(), name = F.cellName(r.r1, r.c1), cell = ctx.sheet().cells[name] || {};
      UI.panel(t("Note") + " · " + name, t, function (p) {
        var text = h("textarea", { maxlength: "2000" });
        text.value = cell.note || "";
        function put(value) {
          var made = JSON.parse(JSON.stringify(ctx.sheet().cells[name] || {}));
          if (value) made.note = value; else delete made.note;
          ctx.setCell(r.r1, r.c1, Object.keys(made).length ? made : null);
          UI.closePanel();
          ctx.wrap.focus();
        }
        p.appendChild(text);
        p.appendChild(h("div", { "class": "line" }, [h("button", { type: "button", "class": "primary", text: t("Save note"), on: { click: function () { put(text.value.trim()); } } }),
          h("button", { type: "button", text: t("Delete note"), on: { click: function () { put(""); } } })]));
      });
    };
    var tip = h("div", { "class": "note-tip", hidden: true });
    view.canvas.appendChild(tip);
    var tipPending = false;
    ctx.wrap.addEventListener("pointermove", function (event) {
      if (tipPending) return;
      tipPending = true;
      requestAnimationFrame(function () {
        tipPending = false;
        var at = view.cellAt(event.clientX, event.clientY), cell = !at.rowHead && !at.colHead && ctx.sheet().cells[F.cellName(at.row, at.col)];
        if (!cell || !cell.note) { tip.hidden = true; return; }
        var box = view.rect(at.row, at.col, at.row, at.col);
        tip.textContent = cell.note;
        tip.style.left = box.left + box.width + 4 + "px";
        tip.style.top = box.top + "px";
        tip.hidden = false;
      });
    });
    ctx.wrap.addEventListener("pointerleave", function () { tip.hidden = true; });
  });
})(window);
