// A form that collects responses (kinds/form_collect.py draws every field; this script checks the answers and sends
// them). Each answer is checked when the respondent leaves its field and again on Submit, as the engine checks it
// (kinds/form_answers.py): required, e-mail, number and its bounds, length, the author's pattern, a file's type and
// size. The error is written under its field, tied to it (aria-invalid, aria-describedby); Submit with errors puts
// the focus on the first one and says how many there are. Submit sends {field id: answer} and the files through
// window.carlegid.form.submit (runtime/form_responses.py); nothing is sent or kept before it (no draft per viewer).
// While the owner edits the form (body.ce-editing) Submit only checks: the preview sends nothing.
// CarlEgidCollect.start() runs it again on a new .fm-collect (the editor's live view, assets/form_edit.js).
(function () {
  "use strict";
  if (window.CarlEgidCollect) return;               // the page's own copy runs; the editor's files carry another
  window.CarlEgidCollect = { start: start };
  start();
  function start() {
    var Kit = window.CarlEgidKit, island = document.getElementById("fm-data");
    var root = document.querySelector(".fm-collect");
    if (!Kit || !island || !root) return;
    var data = JSON.parse(island.textContent || "{}");
    if (!data.collect) return;
    function t(text, params) { var E = window.CarlEgidEdit; return E && E.t ? E.t(text, params) : Kit.t(text, params); }
    var form = root.querySelector(".fm-fields"), done = root.querySelector(".fm-done");
    var status = root.querySelector(".fm-status"), live = root.querySelector(".fm-live");
    var bar = root.querySelector(".fm-progress span"), submit = root.querySelector(".fm-submit");
    var tried = false, sending = false, fields = [];
    var EMAIL = /^[^\s@<>()[\],;:"]+@[^\s@<>()[\],;:"]+\.[^\s@<>()[\],;:"]{2,}$/;
    if (!form) return;

    (data.fields || []).forEach(function (spec) {
      var box = root.querySelector('.fm-field[data-id="' + CSS.escape(spec.id) + '"]');
      if (box) fields.push({ spec: spec, box: box, node: document.getElementById("f-" + spec.id), touched: false });
    });

    // ----- reading the answers -------------------------------------------------------------------------------------
    function typedNumber(text) {
      var s = String(text).replace(/[\s  ']/g, "").replace("−", "-");
      if (!s) return NaN;
      var comma = s.lastIndexOf(","), dot = s.lastIndexOf(".");
      if (comma >= 0 && dot >= 0) s = comma > dot ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
      else if (comma >= 0) s = (s.match(/,/g).length > 1) ? s.replace(/,/g, "") : s.replace(",", ".");
      return /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(s) ? Number(s) : NaN;
    }
    function ticked(field) {
      return Array.prototype.filter.call(field.box.querySelectorAll("input"), function (input) { return input.checked; });
    }
    function valueOf(field) {
      var spec = field.spec, node = field.node;
      if (spec.type === "radio") { var one = ticked(field)[0]; return one ? spec.options[Number(one.value)] : null; }
      if (spec.type === "multi") return ticked(field).map(function (input) { return spec.options[Number(input.value)]; });
      if (spec.type === "rating") { var point = ticked(field)[0]; return point ? Number(point.value) : null; }
      if (spec.type === "check") return !!node.checked;
      if (spec.type === "file") return node.files && node.files[0] ? node.files[0] : null;
      if (spec.type === "select") return node.value === "" ? null : spec.options[Number(node.value)];
      var text = spec.type === "long" ? node.value.trim() : node.value.replace(/\s+/g, " ").trim();
      if (text === "") return null;
      if (spec.type === "number" || spec.type === "slider") { var n = typedNumber(text); return isNaN(n) ? text : n; }
      return text;
    }
    function empty(value) { return value === null || value === false || (Array.isArray(value) && !value.length); }

    // ----- checking --------------------------------------------------------------------------------------------------
    function problem(field) {
      var spec = field.spec, value = valueOf(field);
      if (empty(value)) return spec.required ? t("This answer is required") : "";
      if (spec.type === "number" || spec.type === "slider") {
        if (typeof value !== "number") return t("Not a number");
        if (spec.min !== null && value < spec.min) return t("At least {value}", { value: spec.min });
        if (spec.max !== null && value > spec.max) return t("At most {value}", { value: spec.max });
      }
      if (spec.type === "text" || spec.type === "long" || spec.type === "email") {
        if (spec.type === "email" && !EMAIL.test(value)) return t("Enter a valid e-mail address");
        if (spec.min && value.length < spec.min) return t("At least {count} characters", { count: spec.min });
        var limit = Math.min(spec.max || (spec.type === "long" ? data.long : data.short), spec.type === "long" ? data.long : data.short);
        if (value.length > limit) return t("At most {count} characters", { count: limit });
        if (spec.pattern) {
          var pattern = null;
          try { pattern = new RegExp("^(?:" + spec.pattern + ")$", "u"); } catch (error) { pattern = null; }
          if (pattern && !pattern.test(value)) return t("The answer does not have the expected format");
        }
      }
      if (spec.type === "file") {
        var extension = (value.name.split(".").length > 1 ? value.name.split(".").pop() : "").toLowerCase();
        var accepted = spec.accept && spec.accept.length ? spec.accept : null;
        if (accepted && accepted.indexOf(extension) < 0 && !(extension === "jpeg" && accepted.indexOf("jpg") >= 0))
          return t("Accepted files: {types}", { types: accepted.join(", ").toUpperCase() });
        var size = Math.min(spec.max || data.maxFile, data.maxFile);
        if (value.size > size * 1024 * 1024) return t("The file is larger than {size} MB", { size: size });
      }
      return "";
    }
    function target(field) { return field.box.tagName === "FIELDSET" ? field.box : field.node; }
    function show(field, text) {
      var node = target(field), id = "e-" + field.spec.id, said = document.getElementById(id);
      var described = (node.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (one) { return one && one !== id; });
      if (text) {
        if (!said) {
          said = document.createElement("p");
          said.className = "fm-error";
          said.id = id;
          field.box.appendChild(said);
        }
        said.textContent = text;
        node.setAttribute("aria-invalid", "true");
        described.push(id);
      } else {
        if (said) said.remove();
        node.removeAttribute("aria-invalid");
      }
      if (described.length) node.setAttribute("aria-describedby", described.join(" ")); else node.removeAttribute("aria-describedby");
    }
    function checkOne(field) { var text = problem(field); show(field, text); return text; }

    // ----- what the respondent sees as he answers --------------------------------------------------------------------
    function progress() {
      if (!bar || !fields.length) return;
      var answered = fields.filter(function (field) { return !empty(valueOf(field)); }).length;
      bar.style.setProperty("--done", Math.round(answered / fields.length * 100) + "%");
      bar.parentNode.title = t("{done} of {total} answered", { done: answered, total: fields.length });
    }
    function light(field, upTo) {
      Array.prototype.forEach.call(field.box.querySelectorAll(".fm-point"), function (point, index) {
        point.classList.toggle("fm-lit", index < upTo);
      });
    }
    function ratingOf(field) { var value = valueOf(field); return value || 0; }
    function showRange(field) {
      var node = field.node, out = field.box.querySelector(".fm-range-value"), low = Number(node.min || 0), high = Number(node.max || 100);
      node.style.setProperty("--p", high > low ? ((Number(node.value) - low) / (high - low) * 100) + "%" : "0%");
      if (out) out.textContent = node.value;
    }
    function fieldOf(node) {
      var box = node && node.closest(".fm-field");
      for (var i = 0; i < fields.length; i++) if (fields[i].box === box) return fields[i];
      return null;
    }
    function onInput(event) {
      var field = fieldOf(event.target);
      if (!field) return;
      if (field.spec.type === "rating") light(field, ratingOf(field));
      if (field.spec.type === "slider") showRange(field);
      field.touched = true;
      // a choice, a file, a box: checked at once; typed text once it was wrong or Submit was tried
      var at = ["radio", "multi", "rating", "check", "file", "select"].indexOf(field.spec.type) >= 0;
      if (at || tried || document.getElementById("e-" + field.spec.id)) checkOne(field);
      progress();
    }
    form.addEventListener("input", onInput);
    form.addEventListener("change", onInput);
    form.addEventListener("focusout", function (event) {
      var field = fieldOf(event.target);
      if (field && field.box.contains(event.relatedTarget)) return;            // still inside a group of choices
      if (event.relatedTarget === submit) return;     // Submit checks it: an error shown now would move the button away
      if (field && (field.touched || tried) && !empty(valueOf(field))) checkOne(field);
    });
    fields.forEach(function (field) {
      if (field.spec.type !== "rating") return;
      light(field, ratingOf(field));
      Array.prototype.forEach.call(field.box.querySelectorAll(".fm-point"), function (point, index) {
        point.addEventListener("mouseenter", function () { light(field, index + 1); });
      });
      field.box.querySelector(".fm-scale").addEventListener("mouseleave", function () { light(field, ratingOf(field)); });
    });
    fields.forEach(function (field) { if (field.spec.type === "slider") showRange(field); });

    // ----- sending -------------------------------------------------------------------------------------------------
    function say(text, bad) {
      status.textContent = text;
      status.classList.toggle("fm-bad", !!bad);
    }
    function send(event) {
      event.preventDefault();
      if (sending) return;
      tried = true;
      var wrong = fields.filter(function (field) { return !!checkOne(field); });
      if (wrong.length) {
        say(wrong.length === 1 ? t("One answer needs attention") : t("{count} answers need attention", { count: wrong.length }), true);
        var first = target(wrong[0]);
        var focusable = first.tagName === "FIELDSET" ? first.querySelector("input:checked, input") : first;
        if (focusable) focusable.focus();
        return;
      }
      if (document.body.classList.contains("ce-editing")) { say(t("This is a preview: nothing was sent")); return; }
      var api = window.carlegid && window.carlegid.form;
      if (!api || typeof api.submit !== "function") { say(t("Open this form in CarlEgid to send it"), true); return; }
      var answers = {}, files = {};
      fields.forEach(function (field) {
        var value = valueOf(field);
        if (field.spec.type === "file") { if (value) files[field.spec.id] = value; }
        else answers[field.spec.id] = value;
      });
      sending = true;
      submit.disabled = true;
      say(t("Sending…"));
      Promise.resolve(api.submit(answers, files)).then(function () {
        sending = false;
        submit.disabled = false;
        say("");
        form.hidden = true;
        if (bar) bar.parentNode.hidden = true;
        done.hidden = false;
        done.focus();
        var heading = done.querySelector("h2"), message = done.querySelector(".fm-message");
        Kit.say(live, (heading ? heading.textContent + ". " : "") + (message ? message.textContent : ""));
      }, function (error) {
        sending = false;
        submit.disabled = false;
        say(t("Not sent: {reason}", { reason: (error && error.message) || String(error) }), true);
      });
    }
    form.addEventListener("submit", send);
    var again = done && done.querySelector(".fm-again");
    if (again) again.addEventListener("click", function () {
      form.reset();
      tried = false;
      fields.forEach(function (field) {
        field.touched = false;
        show(field, "");
        if (field.spec.type === "rating") light(field, ratingOf(field));
        if (field.spec.type === "slider") showRange(field);
      });
      say("");
      done.hidden = true;
      form.hidden = false;
      if (bar) bar.parentNode.hidden = false;
      progress();
      var first = form.querySelector("input, textarea, select");
      if (first) first.focus();
    });
    progress();
  }
})();
