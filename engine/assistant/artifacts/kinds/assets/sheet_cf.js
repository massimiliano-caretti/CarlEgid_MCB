// The spreadsheet kind, the conditional formatting editor (loaded on its first use: sheet_tools.js; the rules are
// sheet.cf, compiled and drawn by sheet_format.js and sheet_view.js): a rule is a range and a condition (greater /
// less / at least / at most / equal / not equal / between, text contains, top / bottom N) with a style (a preset or
// a fill, a text colour, bold), or a colour scale (2 or 3 colours, presets) or a data bar (a colour).
// The rule being written is drawn on the sheet while it is written (a draft, ctx.previewRule; nothing is kept until
// Add rule / Update); the list below edits or deletes the sheet's rules, each shown with its own style.
(function (root) {
  "use strict";
  // fill / text pairs, each at least 7:1 (the text on its fill), readable in both themes (the cells keep them)
  var STYLES = [["#c8f0d8", "#14532d"], ["#fbd5d5", "#7f1d1d"], ["#fef3c7", "#78350f"], ["#dbeafe", "#1e3a8a"],
                ["#fbe3d6", "#7c2d12"], ["#ede9fe", "#4c1d95"]];
  var SCALES = [["#f8d7c4", "#ae5630"], ["#ffffff", "#57bb8a"], ["#57bb8a", "#ffd666", "#e67c73"],
                ["#e67c73", "#ffd666", "#57bb8a"], ["#5a8ac6", "#ffffff", "#f8696b"]];
  var BARS = ["#d9825b", "#2a78d6", "#06a571", "#bf8100", "#b64e78"];
  var VALUE_TYPES = ["gt", "lt", "ge", "le", "eq", "ne", "between"];

  (root.CarlEgidSheetLate = root.CarlEgidSheetLate || []).push(function (ctx, t) {
    var Fmt = root.CarlEgidSheetFormat, UI = root.CarlEgidSheetUI, h = UI.h, A = ctx.actions;
    var CF = [["gt", t("Greater than")], ["lt", t("Less than")], ["ge", t("At least")], ["le", t("At most")],
              ["eq", t("Equal to")], ["ne", t("Not equal to")], ["between", t("Between")], ["text", t("Text contains")],
              ["top", t("Top N")], ["bottom", t("Bottom N")], ["scale", t("Colour scale")], ["bar", t("Data bar")]];
    function describe(rule) {
      var name = (CF.filter(function (x) { return x[0] === rule.type; })[0] || [0, rule.type])[1];
      var what = rule.type === "between" ? rule.value + " – " + rule.value2 : rule.type === "text" ? "“" + rule.text + "”"
        : rule.type === "top" || rule.type === "bottom" ? String(rule.n) : rule.value !== undefined ? String(rule.value) : "";
      return rule.range + " · " + name + (what ? " " + what : "");
    }
    // a small sample of a rule's look: "Aa" in its style, its scale's gradient, its bar
    function sample(rule) {
      var el = h("i", { "class": "cf-sample", "aria-hidden": "true" });
      if (rule.type === "scale") el.style.background = "linear-gradient(90deg," + rule.colors.join(",") + ")";
      else if (rule.type === "bar") el.appendChild(h("b", { style: "background:" + rule.color }));
      else {
        el.textContent = "Aa";
        if (rule.fill) el.style.background = rule.fill;
        el.style.color = rule.color || (rule.fill ? "#28251f" : "");
        if (rule.b) el.style.fontWeight = "700";
      }
      return el;
    }
    // preset buttons; on(item): pressed at first
    function chips(label, items, paint, onPick, on) {
      var row = h("div", { "class": "cf-chips", role: "group", "aria-label": label });
      items.forEach(function (item, i) {
        var b = h("button", { type: "button", "class": "cf-chip", "aria-label": label + " " + (i + 1), "aria-pressed": on(item) ? "true" : "false" });
        paint(b, item);
        b.addEventListener("click", function () { onPick(item); row.querySelectorAll(".cf-chip").forEach(function (x) { x.setAttribute("aria-pressed", x === b ? "true" : "false"); }); });
        row.appendChild(b);
      });
      return row;
    }

    function open(editing) {
      var list = ctx.sheet().cf || [], old = editing >= 0 ? list[editing] : null, msg = h("div", { "class": "note-msg", "aria-live": "polite" });
      UI.panel(t("Conditional formatting"), t, function (p) {
        var where = h("input", { value: old ? old.range : ctx.label(ctx.range()), spellcheck: "false" }), type = UI.select(CF, old ? old.type : "gt");
        var value = h("input", {}), value2 = h("input", {});
        var fill = h("input", { type: "color", value: STYLES[4][0] }), useFill = h("input", { type: "checkbox", checked: true });
        var color = h("input", { type: "color", value: STYLES[4][1] }), useColor = h("input", { type: "checkbox" });
        var bold = h("input", { type: "checkbox" });
        var minC = h("input", { type: "color", value: SCALES[0][0] }), midC = h("input", { type: "color", value: "#ffd666" });
        var maxC = h("input", { type: "color", value: SCALES[0][1] }), useMid = h("input", { type: "checkbox" }), barC = h("input", { type: "color", value: BARS[0] });
        if (old) {
          if (old.type === "between") { value.value = old.value; value2.value = old.value2; }
          else if (old.type === "text") value.value = old.text;
          else if (old.type === "top" || old.type === "bottom") value.value = old.n;
          else if (old.value !== undefined) value.value = old.value;
          if (old.type === "scale") {
            minC.value = old.colors[0]; maxC.value = old.colors[old.colors.length - 1];
            if (old.colors.length === 3) { useMid.checked = true; midC.value = old.colors[1]; }
          } else if (old.type === "bar") barC.value = old.color;
          else {
            useFill.checked = !!old.fill; if (old.fill) fill.value = old.fill;
            useColor.checked = !!old.color; if (old.color) color.value = old.color;
            bold.checked = !!old.b;
          }
        }
        var second = UI.field(t("and"), value2), firstField = UI.field(t("Value"), value);
        var styleBox = h("div", { "class": "cf-style" }, [
          h("span", { "class": "f", text: t("Style") }),
          chips(t("Style"), STYLES, function (b, s) { b.textContent = "Aa"; b.style.background = s[0]; b.style.color = s[1]; },
                function (s) { fill.value = s[0]; color.value = s[1]; useFill.checked = useColor.checked = true; draft(); },
                function (s) { return useFill.checked && fill.value === s[0] && (!useColor.checked || color.value === s[1]); }),
          h("div", { "class": "line" }, [h("label", {}, [useFill, " " + t("Fill")]), fill, h("label", {}, [useColor, " " + t("Text colour")]), color]),
          h("label", { "class": "line" }, [bold, t("Bold")])]);
        var scaleBox = h("div", { "class": "cf-style" }, [
          h("span", { "class": "f", text: t("Colour scale") }),
          chips(t("Colour scale"), SCALES, function (b, s) { b.style.background = "linear-gradient(90deg," + s.join(",") + ")"; },
                function (s) { minC.value = s[0]; maxC.value = s[s.length - 1]; useMid.checked = s.length === 3; if (s.length === 3) midC.value = s[1]; shape(); },
                function (s) { return minC.value === s[0] && maxC.value === s[s.length - 1] && useMid.checked === (s.length === 3) && (s.length < 3 || midC.value === s[1]); }),
          h("div", { "class": "line" }, [h("span", { text: t("Minimum") }), minC, h("label", {}, [useMid, " " + t("Midpoint")]), midC,
                                         h("span", { text: t("Maximum") }), maxC])]);
        var barBox = h("div", { "class": "cf-style" }, [
          h("span", { "class": "f", text: t("Data bar") }),
          chips(t("Colour"), BARS, function (b, c) { b.appendChild(h("b", { style: "background:" + c })); }, function (c) { barC.value = c; draft(); },
                function (c) { return barC.value === c; }),
          h("div", { "class": "line" }, [h("span", { text: t("Colour") }), barC])]);
        function rule() {                            // the rule the form describes, or a message
          var box = Fmt.box(where.value.trim().toUpperCase()), k = type.value;
          if (!box) return t("Not a range: {range}", { range: where.value });
          var made = { range: ctx.label(box), type: k };
          if (k === "text") { if (!value.value) return t("Write a value"); made.text = value.value; }
          else if (k === "top" || k === "bottom") made.n = Math.max(1, Math.min(1000, parseInt(value.value, 10) || 10));
          else if (k === "scale") made.colors = useMid.checked ? [minC.value, midC.value, maxC.value] : [minC.value, maxC.value];
          else if (k === "bar") made.color = barC.value;
          else {
            if (String(value.value).trim() === "" || (k === "between" && String(value2.value).trim() === "")) return t("Write a value");
            made.value = UI.value(value.value);
            if (k === "between") made.value2 = UI.value(value2.value);
          }
          if (k !== "scale" && k !== "bar") {
            if (useFill.checked) made.fill = fill.value;
            if (useColor.checked) made.color = color.value;
            if (bold.checked) made.b = true;
            if (!made.fill && !made.color && !made.b) made.fill = STYLES[4][0];
          }
          return made;
        }
        function draft() {                           // the rule as written, drawn on the sheet (not kept)
          var made = rule();
          ctx.previewRule(typeof made === "string" ? null : { index: editing, rule: made });
        }
        function shape() {
          var k = type.value;
          second.hidden = k !== "between";
          firstField.hidden = k === "scale" || k === "bar";
          firstField.querySelector("label").textContent = k === "top" || k === "bottom" ? "N" : k === "text" ? t("Text") : t("Value");
          value.inputMode = k === "top" || k === "bottom" ? "numeric" : "";
          styleBox.hidden = k === "scale" || k === "bar";
          scaleBox.hidden = k !== "scale";
          barBox.hidden = k !== "bar";
          midC.disabled = !useMid.checked;
          draft();
        }
        [where, value, value2].forEach(function (x) { x.addEventListener("input", draft); });
        [fill, color, minC, midC, maxC, barC].forEach(function (x) { x.addEventListener("input", draft); });
        [useFill, useColor, bold, useMid].forEach(function (x) { x.addEventListener("change", shape); });
        type.addEventListener("change", shape);
        var save = h("button", { type: "button", "class": "primary", text: old ? t("Update") : t("Add rule"), on: { click: function () {
          var made = rule();
          if (typeof made === "string") { msg.textContent = made; return; }
          ctx.previewRule(null);
          ctx.change(function () { var s = ctx.sheet(); s.cf = s.cf || []; if (old) s.cf[editing] = made; else s.cf.push(made); }, { props: true });
          open(-1);
        } } });
        var cancel = old ? h("button", { type: "button", text: t("Cancel"), on: { click: function () { open(-1); } } }) : null;
        var rows = h("ul", { "class": "list" });
        list.forEach(function (r, i) {
          var text = describe(r);
          rows.appendChild(h("li", { "class": i === editing ? "on" : "" }, [sample(r), h("span", { text: text, title: text }),
            h("button", { type: "button", text: t("Edit"), "aria-label": t("Edit") + " · " + text, on: { click: function () { open(i); } } }),
            h("button", { type: "button", "aria-label": t("Delete") + " · " + text, text: "✕", on: { click: function () {
              ctx.previewRule(null);
              ctx.change(function () { var s = ctx.sheet(); s.cf.splice(i, 1); if (!s.cf.length) delete s.cf; }, { props: true });
              open(editing === i ? -1 : editing > i ? editing - 1 : editing);
            } } })]));
        });
        [UI.field(t("Apply to range"), where), UI.field(t("Format cells if"), type), firstField, second, styleBox, scaleBox, barBox,
         h("div", { "class": "line" }, [save, cancel]), msg, rows].forEach(function (x) { if (x) p.appendChild(x); });
        shape();
      }, function () { ctx.previewRule(null); });
    }
    A.cf = function () { open(-1); };
  });
})(window);
