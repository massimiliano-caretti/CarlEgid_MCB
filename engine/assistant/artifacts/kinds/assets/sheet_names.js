// The spreadsheet kind, named ranges and the phone toolbar (a part of sheet.js, see CarlEgidSheetParts).
//   named ranges   book.names {Name: "Sheet1!$A$1:$B$5"} (Excel's workbook names; formula.js reads them, the .xlsx keeps
//                  them): typing a new name in the name box with a range selected defines it, as in Excel; typing a
//                  defined name goes to its range (the box lists them); the "Named ranges" panel lists, adds and
//                  deletes them. Each change is one undo step.
//   phone toolbar  under 600 px the toolbar keeps its everyday tools in one row and moves the others into the
//                  "More" menu (the same buttons, moved back on a wider window)
(function (root) {
  "use strict";
  var F = root.CarlEgidFormula, UI = root.CarlEgidSheetUI, h = UI.h;
  var DEFINED = /^[A-Za-z_À-ɏ][A-Za-z0-9_.À-ɏ]{0,254}$/;
  var CELLISH = /^(?:[A-Za-z]{1,3}[0-9]{1,7}|[RrCc][0-9]*|[Rr][0-9]*[Cc][0-9]*|TRUE|FALSE)$/i;
  (root.CarlEgidSheetParts = root.CarlEgidSheetParts || []).push(function (ctx) {
    var t = ctx.t, A = ctx.actions, nameBox = document.querySelector(".name-box");
    var list = h("datalist", { id: "sh-names" });
    nameBox.parentNode.appendChild(list);
    nameBox.setAttribute("list", "sh-names");

    function names() { return ctx.data().names || {}; }
    function find(name) {
      var low = String(name).toLowerCase(), all = names();
      return Object.keys(all).filter(function (k) { return k.toLowerCase() === low; })[0] || null;
    }
    function quote(sheet) { return /^[A-Za-z_][A-Za-z0-9_.]*$/.test(sheet) ? sheet : "'" + sheet.replace(/'/g, "''") + "'"; }
    function absolute(r) {
      var a = "$" + F.colName(r.c1) + "$" + (r.r1 + 1), b = "$" + F.colName(r.c2) + "$" + (r.r2 + 1);
      return a === b ? a : a + ":" + b;
    }
    function valid(name) { return DEFINED.test(name) && !CELLISH.test(name); }
    function define(name, ref) {
      var old = find(name);
      ctx.change(function () {
        var data = ctx.data(), all = data.names = data.names || {};
        if (old) delete all[old];
        all[name] = ref;
      });
      ctx.say(t("Named range {name}: {range}", { name: name, range: ref }));
      fill();
    }
    function remove(name) {
      ctx.change(function () { var data = ctx.data(); delete data.names[name]; if (!Object.keys(data.names).length) delete data.names; });
      fill();
    }
    // the range of a name: {sheet index, r1, c1, r2, c2}, null when it no longer points anywhere
    function target(name) {
      var ref = ctx.book().nameRef(name);
      if (!ref || ref.type === "error") return null;
      var sheet = ref.sheet === null || ref.sheet === undefined ? ctx.active() : ctx.book().sheetIndex(ref.sheet);
      return sheet < 0 ? null : { sheet: sheet, r1: ref.r1, c1: ref.c1, r2: ref.r2, c2: ref.c2 };
    }
    function go(name) {
      var at = target(name);
      if (!at) { ctx.say(t("Not a range: {range}", { range: names()[name] || name })); return; }
      if (at.sheet !== ctx.active()) ctx.goSheet(at.sheet);
      ctx.select(at.r1, at.c1, at.r2, at.c2);
      ctx.wrap.focus();
    }
    function fill() {
      list.textContent = "";
      Object.keys(names()).sort().forEach(function (k) { list.appendChild(h("option", { value: k })); });
    }
    fill();
    ctx.hooks.draw.push(fill);
    // before sheet.js's own handler (a cell or a range): a defined name goes there, a new one is defined
    nameBox.addEventListener("keydown", function (event) {
      if (event.key !== "Enter") return;
      var text = nameBox.value.trim(), parts = text.toUpperCase().split(":");
      if (!text || (F.parseCell(parts[0]) && (!parts[1] || F.parseCell(parts[1])))) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      var known = find(text);
      if (known) { go(known); return; }
      if (!valid(text)) { ctx.say(t("Not a valid name: {name}", { name: text })); return; }
      define(text, quote(ctx.sheet().name) + "!" + absolute(ctx.range()));
      ctx.wrap.focus();
    }, true);

    A.names = function () {
      UI.panel(t("Named ranges"), t, function (p) {
        var rows = h("div", { "class": "nm-list" });
        function draw() {
          rows.textContent = "";
          var keys = Object.keys(names()).sort();
          if (!keys.length) rows.appendChild(h("p", { "class": "muted", text: t("No named ranges yet") }));
          keys.forEach(function (k) {
            rows.appendChild(h("div", { "class": "nm-row" }, [
              h("button", { type: "button", "class": "nm-go", title: t("Go to {name}", { name: k }), on: { click: function () { go(k); } } },
                [h("strong", { text: k }), h("span", { text: names()[k] })]),
              h("button", { type: "button", "class": "x", "aria-label": t("Delete {name}", { name: k }), text: "✕",
                            on: { click: function () { remove(k); draw(); } } })
            ]));
          });
        }
        var name = h("input", { type: "text", spellcheck: "false", "aria-label": t("Name") });
        var ref = h("input", { type: "text", spellcheck: "false", value: quote(ctx.sheet().name) + "!" + absolute(ctx.range()), "aria-label": t("Cell or range") });
        var note = h("p", { "class": "muted", "aria-live": "polite" });
        var add = h("button", { type: "button", "class": "primary", text: t("Add"), on: { click: function () {
          var n = name.value.trim(), r = ref.value.trim().replace(/^=/, "");
          if (!valid(n)) { note.textContent = t("Not a valid name: {name}", { name: n }); name.focus(); return; }
          var parsed = null;
          try { parsed = F.parse(r); } catch (e) { parsed = null; }
          if (!parsed || (parsed.type !== "cell" && parsed.type !== "range")) { note.textContent = t("Not a range: {range}", { range: r }); ref.focus(); return; }
          define(n, quote(parsed.sheet || ctx.sheet().name) + "!" + absolute(parsed));        // absolute, as Excel keeps them
          name.value = "";
          note.textContent = "";
          draw();
        } } });
        [name, ref].forEach(function (input) {
          input.addEventListener("keydown", function (event) { if (event.key === "Enter") { event.preventDefault(); add.click(); } event.stopPropagation(); });
        });
        p.appendChild(rows);
        p.appendChild(UI.field(t("Name"), name));
        p.appendChild(UI.field(t("Cell or range"), ref));
        p.appendChild(h("div", { "class": "row" }, [add]));
        p.appendChild(note);
        draw();
      });
    };

    // ----- the phone toolbar: the less used tools in the "More" menu ---------------------------------------------
    var bar = document.querySelector(".office-bar"), more = bar.querySelector('[data-act="more"]');
    var menu = h("div", { "class": "sh-more", role: "menu", "aria-label": t("More tools"), hidden: true });
    bar.appendChild(menu);
    var moved = Array.prototype.slice.call(bar.querySelectorAll(".group > [data-more], .group > .swatch, .group > select"));
    var homes = moved.map(function (el) { var mark = document.createComment(""); el.parentNode.insertBefore(mark, el); return mark; });
    var narrow = root.matchMedia ? root.matchMedia("(max-width: 600px)") : { matches: false };
    function place() {
      moved.forEach(function (el, i) {
        if (narrow.matches) menu.appendChild(el); else homes[i].parentNode.insertBefore(el, homes[i].nextSibling);
      });
      bar.querySelectorAll(".group").forEach(function (g) { g.hidden = !g.querySelector("button,select,label"); });
      if (more) more.hidden = !narrow.matches;
      if (!narrow.matches) menu.hidden = true;
    }
    function toggle(open) {
      menu.hidden = open === undefined ? !menu.hidden : !open;
      if (more) more.setAttribute("aria-expanded", menu.hidden ? "false" : "true");
      if (!menu.hidden) {
        var b = more.getBoundingClientRect(), box = bar.getBoundingClientRect();
        menu.style.top = (b.bottom - box.top + 4) + "px";
        var first = menu.querySelector("button,select,input");
        if (first) first.focus();
      }
    }
    A.more = function () { toggle(); };
    menu.addEventListener("click", function (event) { if (event.target.closest("button")) toggle(false); });
    menu.addEventListener("keydown", function (event) { if (event.key === "Escape") { toggle(false); more.focus(); } });
    document.addEventListener("pointerdown", function (event) {
      if (!menu.hidden && !menu.contains(event.target) && !(more && more.contains(event.target))) toggle(false);
    }, true);
    if (narrow.addEventListener) narrow.addEventListener("change", place);
    place();
  });
})(window);
