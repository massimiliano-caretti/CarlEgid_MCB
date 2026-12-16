// The form kind's page (kinds/form.py draws every field; this script computes the results). Each formula is read
// once by CarlEgidFormula (assets/form_eval.js, no eval) and the results are computed again on every change, in the
// order they need each other (a result may use another; one that needs itself gives "—"). Numbers are typed as the
// viewer writes them (3,5 or 3.5); the results are written in the page's language: a currency, a percent (the
// value with %), a date (days since 1970, what date fields give), a number. The values typed are kept in the
// artifact's per-viewer storage (key "form": {sig, values}), read back only when the fields are still the same.
// CarlEgidForm.start() runs it again on a new .fm and #fm-data (the editor's live view, assets/form_edit.js).
(function () {
  "use strict";
  window.CarlEgidForm = { start: start };
  start();
  function start() {
    var Kit = window.CarlEgidKit, F = window.CarlEgidFormula;
    var island = document.getElementById("fm-data");
    if (!Kit || !F || !island) return;
    var data = JSON.parse(island.textContent || "{}");
    var KEY = "form";
    var store = window.carlegid && window.carlegid.storage;
    var lang = Kit.lang();
    var fields = {}, outputs = [], byId = {};
    var live = document.querySelector(".fm-live"), note = document.querySelector(".fm-note");
    var dock = document.querySelector(".fm-dock");

    (data.fields || []).forEach(function (field) {
      var node = document.getElementById("f-" + field.id);
      if (node) fields[field.id] = { spec: field, node: node, box: node.closest(".fm-field") };
    });
    (data.outputs || []).forEach(function (output) {
      var row = document.querySelector('.fm-out[data-id="' + CSS.escape(output.id) + '"]');
      var item = { spec: output, row: row, cell: row && row.querySelector(".fm-value"), code: F.compile(output.formula),
                   shown: "" };
      outputs.push(item);
      byId[output.id] = item;
    });

    // ----- reading the fields ---------------------------------------------------------------------------------------

    function typedNumber(text) {
      var s = String(text).replace(/[\s  ']/g, "").replace(/^[€$£¥]|[€$£¥]$/g, "").replace("−", "-");
      if (!s) return NaN;
      var comma = s.lastIndexOf(","), dot = s.lastIndexOf(".");
      if (comma >= 0 && dot >= 0) s = comma > dot ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
      else if (comma >= 0) s = (s.match(/,/g).length > 1) ? s.replace(/,/g, "") : s.replace(",", ".");
      else if ((s.match(/\./g) || []).length > 1) s = s.replace(/\./g, "");
      return /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(s) ? Number(s) : NaN;
    }

    function days(text) {
      var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text || "");
      return m ? Math.round(Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86400000) : NaN;
    }

    function isoOf(dayCount) {
      return new Date(dayCount * 86400000).toISOString().slice(0, 10);
    }

    function valueOf(field) {
      var node = field.node, type = field.spec.type;
      if (type === "check") return node.checked ? 1 : 0;
      if (type === "date") return days(node.value);
      if (type === "number" || type === "slider") return typedNumber(node.value);
      if (type === "select") {
        var options = field.spec.options || [], chosen = options[node.selectedIndex];
        return chosen === undefined ? node.value : chosen;
      }
      return node.value;
    }

    function rawOf(field) { return field.spec.type === "check" ? field.node.checked : field.node.value; }

    function setRaw(field, raw) {
      if (field.spec.type === "check") field.node.checked = !!raw;
      else if (field.spec.type === "select") {
        var index = (field.spec.options || []).map(String).indexOf(String(raw));
        if (index >= 0) field.node.selectedIndex = index;
      } else field.node.value = raw === null || raw === undefined ? "" : String(raw);
    }

    function defaultOf(field) {
      var given = field.spec.default;
      if (field.spec.type === "date" && given === "today") return isoOf(F.today());
      return given === null || given === undefined ? "" : given;
    }

    // ----- computing and writing the results ------------------------------------------------------------------------

    function compute() {
      var known = {}, busy = {};
      function read(name) {
        if (Object.prototype.hasOwnProperty.call(fields, name)) return valueOf(fields[name]);
        if (!Object.prototype.hasOwnProperty.call(byId, name)) return NaN;
        if (Object.prototype.hasOwnProperty.call(known, name)) return known[name];
        if (busy[name]) return NaN;                                          // a result that needs itself
        busy[name] = true;
        var value = F.run(byId[name].code.tree, read);
        busy[name] = false;
        known[name] = value;
        return value;
      }
      outputs.forEach(function (item) { read(item.spec.id); });
      return known;
    }

    var formats = {};
    function formatter(format) {
      if (formats[format]) return formats[format];
      var made;
      try {
        if (format === "integer") made = new Intl.NumberFormat(lang, { maximumFractionDigits: 0 });
        else if (format === "percent") made = new Intl.NumberFormat(lang, { style: "percent", maximumFractionDigits: 2 });
        else if (/^[A-Z]{3}$/.test(format)) made = new Intl.NumberFormat(lang, { style: "currency", currency: format });
        else made = new Intl.NumberFormat(lang, { maximumFractionDigits: 2 });
      } catch (error) { made = new Intl.NumberFormat("en", { maximumFractionDigits: 2 }); }
      formats[format] = made;
      return made;
    }

    function written(value, format) {
      if (format === "text") return value === null || value === undefined || value !== value ? "—" : String(value);
      if (typeof value === "string" && isNaN(Number(value))) return value || "—";
      var n = Number(value);
      if (!isFinite(n)) return "—";
      if (format === "date") {
        try {
          return new Date(Math.round(n) * 86400000).toLocaleDateString(lang, { year: "numeric", month: "long",
                                                                              day: "numeric", timeZone: "UTC" });
        } catch (error) { return isoOf(Math.round(n)); }
      }
      return formatter(format).format(format === "percent" ? n / 100 : n);
    }

    var speakTimer = 0;
    function draw(announce) {
      var known = compute();
      outputs.forEach(function (item) {
        if (!item.cell) return;
        var text = item.code.error ? "—" : written(known[item.spec.id], item.spec.format);
        item.cell.title = item.code.error ? Kit.t("The formula cannot be computed") + ": " + item.code.error : "";
        if (text === item.shown) return;
        item.shown = text;
        item.cell.textContent = text;
        if (!Kit.reduced()) {
          item.row.classList.remove("fm-tick");
          void item.row.offsetWidth;                                          // restart the animation
          item.row.classList.add("fm-tick");
        }
      });
      if (dock && outputs.length) {
        dock.firstChild.textContent = outputs[0].spec.label;
        dock.lastChild.textContent = outputs[0].shown;
      }
      if (announce && outputs.length) {
        clearTimeout(speakTimer);
        speakTimer = setTimeout(function () { Kit.say(live, outputs[0].spec.label + ": " + outputs[0].shown); }, 900);
      }
    }

    function showRange(field) {
      var out = field.box && field.box.querySelector(".fm-range-value");
      var node = field.node, low = Number(node.min || 0), high = Number(node.max || 100);
      node.style.setProperty("--p", high > low ? ((Number(node.value) - low) / (high - low) * 100) + "%" : "0%");
      if (out) out.textContent = formatter("number").format(Number(node.value));
    }

    function check(field) {
      if (field.spec.type !== "number") return;
      var bad = field.node.value.trim() !== "" && isNaN(typedNumber(field.node.value));
      if (bad) field.node.setAttribute("aria-invalid", "true"); else field.node.removeAttribute("aria-invalid");
      // said under the field (a phone has no hover), tied to it by aria-describedby and read when it appears
      var id = "e-" + field.spec.id, said = document.getElementById(id);
      var described = (field.node.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (one) { return one && one !== id; });
      if (bad && !said && field.box) {
        said = document.createElement("p");
        said.className = "fm-error";
        said.id = id;
        said.setAttribute("role", "alert");
        said.textContent = Kit.t("Not a number");
        field.box.appendChild(said);
      } else if (!bad && said) said.remove();
      if (bad) described.push(id);
      if (described.length) field.node.setAttribute("aria-describedby", described.join(" "));
      else field.node.removeAttribute("aria-describedby");
    }

    // ----- keeping the values ---------------------------------------------------------------------------------------

    var save = Kit.serial(function (values) {
      if (!store || !store.set) return null;
      return Promise.resolve(store.set(KEY, { sig: data.sig, values: values })).then(function () {
        if (note) { note.textContent = Kit.t("Saved"); setTimeout(function () { note.textContent = ""; }, 1500); }
      }, function () { store = null; });
    });
    var saveTimer = 0;
    function later() {
      clearTimeout(saveTimer);
      saveTimer = setTimeout(function () {
        var values = {};
        Object.keys(fields).forEach(function (id) { values[id] = rawOf(fields[id]); });
        save(values);
      }, 400);
    }

    function changed(event) {
      var field = event.target && fields[(event.target.id || "").slice(2)];
      if (!field) return;
      if (field.spec.type === "slider") showRange(field);
      check(field);
      draw(true);
      later();
    }

    function reset() {
      Object.keys(fields).forEach(function (id) {
        setRaw(fields[id], defaultOf(fields[id]));
        if (fields[id].spec.type === "slider") showRange(fields[id]);
        check(fields[id]);
      });
      draw(true);
      later();
    }

    function copy() {
      var text = outputs.map(function (item) { return item.spec.label + ": " + item.shown; }).join("\n");
      function done() { if (note) { note.textContent = Kit.t("Copied"); setTimeout(function () { note.textContent = ""; }, 1500); } }
      function fallback() {
        var area = document.createElement("textarea");
        area.value = text; area.setAttribute("readonly", ""); area.style.position = "fixed"; area.style.opacity = "0";
        document.body.appendChild(area); area.select();
        try { if (document.execCommand("copy")) done(); } catch (error) { /* the sandbox may refuse it */ }
        area.remove();
      }
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
      else fallback();
    }

    // ----- start --------------------------------------------------------------------------------------------------------

    Object.keys(fields).forEach(function (id) {
      var field = fields[id];
      if (field.spec.type === "date" && field.spec.default === "today" && !field.node.value) field.node.value = isoOf(F.today());
      if (field.spec.type === "slider") showRange(field);
    });
    var form = document.querySelector(".fm-fields");
    if (form) {
      form.addEventListener("input", changed);
      form.addEventListener("change", changed);
      form.addEventListener("submit", function (event) { event.preventDefault(); });
    }
    var actions = document.querySelector(".fm-actions");
    if (actions) {
      actions.hidden = false;
      actions.querySelector(".fm-reset").addEventListener("click", reset);
      actions.querySelector(".fm-copy").addEventListener("click", copy);
    }
    draw(false);
    // On a phone the results come after the fields: the first one stays in a bar at the bottom until they are in view
    var results = document.querySelector(".fm-results");
    if (dock && results && outputs.length && window.IntersectionObserver) {
      dock.hidden = false;
      new IntersectionObserver(function (seen) {
        dock.classList.toggle("fm-dock-on", !seen[0].isIntersecting && seen[0].boundingClientRect.top > 0);
      }).observe(results);
    }
    if (store && store.get) {
      Promise.resolve(store.get(KEY)).then(function (answer) {
        var kept = Kit.found(answer);
        if (!kept || kept.sig !== data.sig || !kept.values) return;
        Object.keys(kept.values).forEach(function (id) {
          if (!fields[id]) return;
          setRaw(fields[id], kept.values[id]);
          if (fields[id].spec.type === "slider") showRange(fields[id]);
          check(fields[id]);
        });
        draw(false);
      }, function () { store = null; });
    }
  }
})();
