// The Responses tab of a form that collects them (kinds/form.py): loaded with the editor's files, so only for the
// owner or an editor (assets/edit_boot.js); a respondent's page never carries it, and the engine answers the
// responses to nobody else (runtime/form_responses.py). Two tabs over the page: Form (the page as respondents see
// it) and Responses: their count, a summary per question (the answers of each choice with its share, a rating's
// average and spread, a number's average, the latest texts), every response in a table (newest first) with Delete
// (asked twice, in place: a sandboxed frame shows no dialog), and Download CSV (UTF-8 with a BOM for Excel, a cell
// starting with = + - @ given a leading ', as kinds/form_answers.py writes it; the AppliCE's Download menu offers
// the same file). The tabs move with the arrow keys. Text always goes in as text.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, Kit = root.CarlEgidKit, given = (E && E.data) || {}, page = document.querySelector(".fm-collect");
  var api = root.carlegid && root.carlegid.form;
  if (!E || !Kit || !page || !api || typeof api.responses !== "function" || !given.form) return;
  var t = E.t, el = E.el, spec = given.form, fields = spec.fields || [], MAX = 5000;
  var list = [], count = 0, limit = 0, loaded = false, busy = false;

  // ----- the tabs ----------------------------------------------------------------------------------------------------
  var bar = el("div", "fr-tabs");
  bar.setAttribute("role", "tablist");
  bar.setAttribute("aria-label", t("Form"));
  var formTab = tab(t("Form"), "fr-form-tab"), answersTab = tab(t("Responses"), "fr-answers-tab");
  var badge = el("span", "fr-badge", "");
  answersTab.appendChild(badge);
  bar.appendChild(formTab);
  bar.appendChild(answersTab);
  var panel = el("section", "fr-panel");
  panel.id = "fr-panel";
  panel.hidden = true;
  panel.setAttribute("role", "tabpanel");
  panel.setAttribute("aria-labelledby", "fr-answers-tab");
  page.parentNode.insertBefore(bar, page);
  page.parentNode.insertBefore(panel, page.nextSibling);
  answersTab.setAttribute("aria-controls", "fr-panel");
  function button(label, cls, run, title) {
    var node = el("button", cls || "", label);
    node.type = "button";
    node.addEventListener("click", run);
    if (title) { node.title = title; node.setAttribute("aria-label", title); }
    return node;
  }
  function tab(label, id) {
    var node = el("button", "fr-tab", label);
    node.type = "button";
    node.id = id;
    node.setAttribute("role", "tab");
    return node;
  }
  function choose(answers, focus) {
    formTab.setAttribute("aria-selected", String(!answers));
    answersTab.setAttribute("aria-selected", String(answers));
    formTab.tabIndex = answers ? -1 : 0;
    answersTab.tabIndex = answers ? 0 : -1;
    var shown = document.querySelector(".fm");                  // the editor's live view replaces the page's .fm
    if (shown) shown.hidden = answers;
    panel.hidden = !answers;
    if (focus) (answers ? answersTab : formTab).focus();
    if (answers) load();
  }
  formTab.addEventListener("click", function () { choose(false); });
  answersTab.addEventListener("click", function () { choose(true); });
  bar.addEventListener("keydown", function (event) {
    if (["ArrowLeft", "ArrowRight", "Home", "End"].indexOf(event.key) < 0) return;
    event.preventDefault();
    choose(event.key === "ArrowRight" || event.key === "End" ? true : false, true);
  });
  choose(false);

  // ----- reading them -------------------------------------------------------------------------------------------------
  function load(again) {
    if (busy || (loaded && !again)) { draw(); return; }
    busy = true;
    list = [];
    panel.textContent = "";
    panel.appendChild(el("p", "fr-note", t("Loading…")));
    (function next(after) {
      Promise.resolve(api.responses({ after: after, limit: 500 })).then(function (answer) {
        list = list.concat(answer.responses || []);
        count = answer.count || list.length;
        limit = answer.limit || 0;
        if (answer.next && list.length < MAX) { next(answer.next); return; }
        busy = false;
        loaded = true;
        badge.textContent = String(count);
        draw();
      }, function (error) {
        busy = false;
        panel.textContent = "";
        panel.appendChild(el("p", "fr-note fr-bad", t("The responses could not be read: {reason}", { reason: (error && error.message) || String(error) })));
      });
    })(null);
  }
  Promise.resolve(api.responses({ limit: 1 })).then(function (answer) { count = answer.count || 0; badge.textContent = String(count); }, function () { return null; });

  // ----- what an answer says ----------------------------------------------------------------------------------------
  function labelOf(field, value) {
    var found = (field.options || []).filter(function (o) { return String(o.value) === String(value); })[0];
    return found ? found.label : String(value);
  }
  function shown(field, value) {
    if (value === null || value === undefined || value === "") return "";
    if (Array.isArray(value)) return value.map(function (one) { return labelOf(field, one); }).join("; ");
    if (field.type === "select" || field.type === "radio") return labelOf(field, value);
    if (field.type === "check") return value === true ? t("Yes") : t("No");
    if (field.type === "file" && typeof value === "object") return value.name || "";
    return String(value);
  }
  function when(stamp) {
    try { return new Date(stamp).toLocaleString(Kit.lang(), { dateStyle: "medium", timeStyle: "short" }); } catch (error) { return String(stamp || ""); }
  }

  // ----- the summary ------------------------------------------------------------------------------------------------
  function bars(box, rows, total) {
    var chart = el("div", "fr-bars");
    rows.forEach(function (row) {
      var line = el("div", "fr-bar"), share = total ? Math.round(row[1] / total * 100) : 0;
      line.appendChild(el("span", "fr-bar-label", row[0]));
      var track = el("span", "fr-track"), fill = el("span", "fr-fill");
      fill.style.width = share + "%";
      track.appendChild(fill);
      line.appendChild(track);
      line.appendChild(el("span", "fr-bar-value", row[1] + " · " + share + "%"));
      chart.appendChild(line);
    });
    box.appendChild(chart);
  }
  function summary(field) {
    var box = el("article", "fr-card"), values = list.map(function (r) { return (r.answers || {})[field.id]; });
    var answered = values.filter(function (v) { return !(v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)); });
    box.appendChild(el("h3", "", field.label));
    box.appendChild(el("p", "fr-note", t("{count} answers", { count: answered.length })));
    var number = new Intl.NumberFormat(Kit.lang(), { maximumFractionDigits: 2 });
    if (["select", "radio", "multi"].indexOf(field.type) >= 0) {
      bars(box, (field.options || []).map(function (o) {
        return [o.label, answered.filter(function (v) { return Array.isArray(v) ? v.map(String).indexOf(String(o.value)) >= 0 : String(v) === String(o.value); }).length];
      }), answered.length);
    } else if (field.type === "rating") {
      var top = field.max || 5, sum = answered.reduce(function (a, v) { return a + Number(v); }, 0);
      if (answered.length) box.appendChild(el("p", "fr-big", t("Average: {value}", { value: number.format(sum / answered.length) }) + " / " + top));
      var rows = [];
      for (var point = top; point >= 1; point--) rows.push([String(point), answered.filter(function (v) { return Number(v) === point; }).length]);
      bars(box, rows, answered.length);
    } else if (field.type === "check") {
      bars(box, [[t("Yes"), values.filter(function (v) { return v === true; }).length], [t("No"), values.filter(function (v) { return v !== true; }).length]], values.length);
    } else if (field.type === "number" || field.type === "slider") {
      var numbers = answered.map(Number).filter(isFinite);
      if (numbers.length) box.appendChild(el("p", "fr-big", t("Average: {value}", { value: number.format(numbers.reduce(function (a, b) { return a + b; }, 0) / numbers.length) })
        + "  ·  " + number.format(Math.min.apply(null, numbers)) + " – " + number.format(Math.max.apply(null, numbers))));
    } else if (field.type !== "file") {
      var latest = el("ul", "fr-latest");
      answered.slice(-3).reverse().forEach(function (v) { latest.appendChild(el("li", "", shown(field, v))); });
      box.appendChild(latest);
    }
    return box;
  }

  // ----- the table --------------------------------------------------------------------------------------------------
  function remove(response, cellNode) {
    cellNode.textContent = "";
    var sure = button(t("Delete this response?"), "ce-danger fr-sure", function () {
      sure.disabled = true;
      Promise.resolve(api.delete(response.id)).then(function () {
        list = list.filter(function (one) { return one.id !== response.id; });
        count = Math.max(0, count - 1);
        badge.textContent = String(count);
        draw();
        say(t("Response deleted"));
      }, function (error) { say(t("Not deleted: {reason}", { reason: (error && error.message) || String(error) })); draw(); });
    });
    cellNode.appendChild(sure);
    cellNode.appendChild(button(t("Cancel"), "", function () { draw(); }));
    sure.focus();
  }
  function table() {
    var wrap = el("div", "fr-scroll"), grid = el("table", "fr-table"), head = el("tr");
    [t("Submitted"), t("Account")].concat(fields.map(function (f) { return f.label; })).concat([""]).forEach(function (name) {
      var th = el("th", "", name);
      th.scope = "col";
      head.appendChild(th);
    });
    var thead = el("thead");
    thead.appendChild(head);
    grid.appendChild(thead);
    var body = el("tbody");
    list.slice().reverse().forEach(function (response) {
      var row = el("tr");
      row.appendChild(el("td", "fr-when", when(response.submitted_at)));
      row.appendChild(el("td", "", response.name || ""));
      fields.forEach(function (field) {
        var value = (response.answers || {})[field.id], td = el("td");
        if (field.type === "file" && value && value.asset) {
          var link = el("a", "", value.name || t("File"));
          link.href = "_assets/" + encodeURIComponent(value.asset);
          link.download = value.name || "file";
          td.appendChild(link);
        } else td.textContent = shown(field, value);
        row.appendChild(td);
      });
      var tools = el("td", "fr-tools");
      tools.appendChild(button("✕", "ce-icon ce-danger", function () { remove(response, tools); }, t("Delete the response")));
      row.appendChild(tools);
      body.appendChild(row);
    });
    grid.appendChild(body);
    wrap.appendChild(grid);
    return wrap;
  }

  // ----- CSV --------------------------------------------------------------------------------------------------------
  function csvCell(text) {
    var value = String(text === null || text === undefined ? "" : text);
    if (/^[=+\-@\t\r]/.test(value)) value = "'" + value;
    return /[",\r\n]/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value;
  }
  function csv() {
    var rows = [[t("Submitted"), t("Account")].concat(fields.map(function (f) { return f.label; }))];
    list.forEach(function (response) {
      rows.push([response.submitted_at, response.name || ""].concat(fields.map(function (f) { return shown(f, (response.answers || {})[f.id]); })));
    });
    return "﻿" + rows.map(function (row) { return row.map(csvCell).join(","); }).join("\r\n") + "\r\n";
  }
  function download() {
    var name = (String(spec.title || given.title || "form").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "") || "form") + "-responses.csv";
    if (!Kit.download(name, new Blob([csv()], { type: "text/csv;charset=utf-8" })))
      say(t("Download is not available in this preview: open the AppliCE on its own page"));
  }

  // ----- drawing ----------------------------------------------------------------------------------------------------
  var note = null;
  function say(text) { if (note) note.textContent = text; }
  function draw() {
    panel.textContent = "";
    var head = el("div", "fr-head");
    head.appendChild(el("h2", "", t("{count} responses", { count: count })));
    if (limit) head.appendChild(el("span", "fr-note", t("at most {limit}", { limit: limit })));
    var tools = el("span", "fr-actions");
    tools.appendChild(button("↻ " + t("Refresh"), "", function () { load(true); }));
    var csvButton = button("⤓ " + t("Download CSV"), "ce-primary", download);
    csvButton.disabled = !list.length;
    tools.appendChild(csvButton);
    head.appendChild(tools);
    panel.appendChild(head);
    note = el("p", "fr-note fr-said");
    note.setAttribute("aria-live", "polite");
    panel.appendChild(note);
    if (!list.length) { panel.appendChild(el("p", "fr-empty", t("No responses yet."))); return; }
    panel.appendChild(el("h3", "fr-sub", t("Summary")));
    var cards = el("div", "fr-cards");
    fields.forEach(function (field) { cards.appendChild(summary(field)); });
    panel.appendChild(cards);
    panel.appendChild(el("h3", "fr-sub", t("All responses")));
    panel.appendChild(table());
  }
})(window);
