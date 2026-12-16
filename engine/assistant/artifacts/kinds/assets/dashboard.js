// The dashboard kind, its live part (needs office.js and dashboard_draw.js first): every chart drawn again at its
// real width, the filters (a date range, categories) applied to every chart and data table with that column, and the
// data that are not in the page: a db "collection" of the artifact (window.carlegid.db, a 5 s poll while visible) and a "source",
// a READ through one of the owner's connectors (window.carlegid.connectors.call; the owner allows each connector per
// artifact at its first use). The last answer of each source is kept in the artifact's db (collection config.cache,
// written by the owner only), so the page opens with it at once and then refreshes. "Updated at hh:mm", Refresh and
// an auto-refresh choice (off by default; remembered in this browser when it can) sit in the header.
// A click on a bar, a slice or a point (Enter on it from the keyboard, dashboard_view.js) filters the other charts and
// the data tables by its category (cross-filtering): a chip says by what, its button or the same mark again clears it.
// CarlEgidDashboard.reconfigure({charts, filters, rows}) draws new charts, filters and file rows at once (the editor,
// assets/dashboard_edit.js, after it has put the chart cards in the page); .rows(spec) the rows a chart has now,
// .shown(spec) those it draws (filtered), .pick(mark) the cross-filter of a mark (null clears it).
(function () {
  "use strict";
  var island = document.getElementById("carlegid-source");
  var config = {};
  try { config = island ? JSON.parse(island.textContent || "{}") : {}; } catch (error) { config = {}; }
  var D = window.CarlEgidDashboardDraw, t = window.CarlEgidOffice.t;
  var charts = config.charts || [], sources = config.sources || [], filters = config.filters || [];
  var g = window.carlegid && typeof window.carlegid.db === "object" ? window.carlegid : null;
  var POLL_MS = 5000, MAX_CACHE_CHARS = 200000, CHOICES = [0, 60, 300, 900, 3600];
  var CHOICE_LABELS = ["Off", "Every minute", "Every 5 minutes", "Every 15 minutes", "Every hour"];
  var data = {}, chosen = { from: "", to: "", values: {} }, updated = null, timer = 0, owner = null;
  var state = document.querySelector(".live-state"), bar = document.querySelector(".dash-toolbar");
  Object.keys(config.rows || {}).forEach(function (path) { data["file:" + path] = config.rows[path]; });

  function keyOf(spec) {
    return spec.source ? "src:" + spec.source : spec.collection ? "db:" + spec.collection : "file:" + (spec.data || "");
  }
  function say(message) { if (state) { state.hidden = !message; state.textContent = message || ""; } }
  function clock(ms) { return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }

  // ----- filters ---------------------------------------------------------------------------------------------
  function dayOf(value) {
    if (value == null || value === "") return null;
    var text = String(value).trim(), m = /^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?/.exec(text);
    if (m) return Date.UTC(+m[1], +m[2] - 1, +(m[3] || 1));
    m = /^(\d{1,2})[\/.](\d{1,2})[\/.](\d{4})/.exec(text);
    if (m) return Date.UTC(+m[3], +m[2] - 1, +m[1]);
    var parsed = Date.parse(text);
    return isFinite(parsed) ? parsed : null;
  }
  // a row the filters keep; `index`: the chart asking (the chart a cross-filter came from keeps all its rows)
  function keep(row, index) {
    if (cross && cross.chart !== index && row && cross.column in row && D.cell(row[cross.column]) !== cross.value) return false;
    for (var i = 0; i < filters.length; i++) {
      var f = filters[i];
      if (!(f.column in row)) continue;
      if (f.type === "date") {
        var day = dayOf(row[f.column]);
        if ((chosen.from || chosen.to) && day === null) return false;
        if (chosen.from && day < dayOf(chosen.from)) return false;
        if (chosen.to && day > dayOf(chosen.to)) return false;
      } else if (chosen.values[f.column] && D.cell(row[f.column]) !== chosen.values[f.column]) {
        return false;
      }
    }
    return true;
  }
  function categories(column) {
    var seen = {};
    Object.keys(data).forEach(function (key) {
      (data[key] || []).forEach(function (row) { if (row && column in row && row[column] !== "") seen[D.cell(row[column])] = true; });
    });
    return Object.keys(seen).sort().slice(0, 300);
  }

  // ----- drawing ---------------------------------------------------------------------------------------------
  function drawAll(force) {
    charts.forEach(function (spec) {
      var rows = data[keyOf(spec)];
      var body = document.querySelector('[data-chart="' + spec.index + '"] .chart-body');
      if (!body || !rows) return;
      var width = Math.round(body.clientWidth || 0), shown = rows.filter(function (row) { return keep(row, spec.index); });
      var picked = cross && cross.chart === spec.index ? cross.value : null;
      var mark = width + ":" + shown.length + ":" + (rows.stamp || 0) + ":" + (picked === null ? "" : "\u0001" + picked);
      if (!force && body.getAttribute("data-drawn") === mark) return;
      var open = !!body.querySelector("details.chart-data[open]");
      D.draw(body, spec, shown, width || 640);
      body.setAttribute("data-drawn", mark);
      var svg = body.querySelector(".chart-svg");
      if (svg && picked !== null) {
        svg.classList.add("has-pick");
        svg.querySelectorAll("[data-x]").forEach(function (m) { if (m.getAttribute("data-x") === picked) m.classList.add("is-picked"); });
      }
      if (open) { var details = body.querySelector("details.chart-data"); if (details) details.open = true; }
    });
  }
  // a filter changed: the charts drawn again and the data tables told (dashboard_table.js hides the rows it drops)
  function filtered() {
    drawAll();
    document.dispatchEvent(new CustomEvent("carlegid-dashboard-filter"));
  }
  window.CarlEgidDashboard = { keep: keep, charts: charts };

  // ----- cross-filtering: a bar, a slice or a point clicked (or Enter on it) filters the other charts and the tables
  // by its category; the same mark again, or the chip's button, clears it ------------------------------------------
  var cross = null, chip = null;
  function chipShow() {
    if (!chip) {
      chip = node("div", { "class": "dash-cross", role: "status", "aria-live": "polite" });
      var head = document.querySelector("main.dashboard > header");
      if (head) head.appendChild(chip);
    }
    chip.textContent = "";
    chip.hidden = !cross;
    if (!cross) return;
    chip.appendChild(node("span", {}, t("Filtered by {column}: {value}", { column: cross.label, value: cross.value })));
    var off = node("button", { type: "button", "class": "dash-button dash-cross-off" }, "✕");
    off.setAttribute("aria-label", t("Clear the selection"));
    off.title = t("Clear the selection");
    off.addEventListener("click", function () { pick(null); });
    chip.appendChild(off);
  }
  function pick(mark) {
    var fig = mark && mark.closest("[data-chart]"), index = fig ? +fig.getAttribute("data-chart") : -1;
    var spec = charts.filter(function (c) { return c.index === index; })[0], value = mark ? mark.getAttribute("data-x") : null;
    var focused = fig && document.activeElement && fig.contains(document.activeElement);
    if (!spec || value === null || (cross && cross.chart === index && cross.value === value)) cross = null;
    else cross = { chart: index, column: String(spec.x), value: value, label: spec.x_title || String(spec.x) };
    filtered();
    chipShow();
    var svg = fig && fig.querySelector(".chart-svg");
    if (svg && focused) svg.focus();
    return svg && cross ? svg.querySelector('[data-x="' + CSS.escape(value) + '"]') : null;
  }
  window.CarlEgidDashboard.pick = pick;
  var view = document.querySelector("main.dashboard");
  if (view) view.addEventListener("click", function (event) {
    var mark = event.target.closest && event.target.closest(".chart-svg [data-x]");
    if (!mark) return;
    var again = pick(mark);                              // the view shows its label again (dashboard_view.js)
    document.dispatchEvent(new CustomEvent("carlegid-dashboard-picked", { detail: { mark: again } }));
  });
  function stamped(rows, at) { rows.stamp = at || Date.now(); return rows; }

  // ----- data from outside the page --------------------------------------------------------------------------
  function flat(row) {
    if (!row || typeof row !== "object" || Array.isArray(row)) return { value: row };
    var out = {};
    Object.keys(row).forEach(function (key) {
      var v = row[key];
      if (v && typeof v === "object" && !Array.isArray(v)) {
        Object.keys(v).forEach(function (inner) { var w = v[inner]; out[key + "." + inner] = w && typeof w === "object" ? JSON.stringify(w) : w; });
      } else out[key] = Array.isArray(v) ? v.join(", ") : v;
    });
    return out;
  }
  // A SQL connector's answer (DuckDB, MySQL, PostgreSQL...: connectors/drivers.py rows_of) is {columns, rows} with
  // each row a list: its rows become objects named by the columns, or no chart could name a column
  function tableRows(value) {
    if (!value || typeof value !== "object" || !Array.isArray(value.columns) || !Array.isArray(value.rows)) return null;
    var names = value.columns.map(String);
    return value.rows.map(function (row) {
      if (!Array.isArray(row)) return row;
      var out = {};
      names.forEach(function (name, i) { out[name] = row[i]; });
      return out;
    });
  }
  function rowsOfAnswer(value, path) {
    if (typeof value === "string") return [];                       // cut by CarlEgid: too large to chart
    String(path || "").split(".").filter(Boolean).forEach(function (part) { value = value && typeof value === "object" ? value[part] : undefined; });
    value = tableRows(value) || value;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      var names = ["items", "results", "data", "records", "rows", "tasks", "events", "issues", "values", "entries"];
      var key = names.filter(function (k) { return Array.isArray(value[k]); })[0] ||
        Object.keys(value).filter(function (k) { return Array.isArray(value[k]); })[0];
      value = key ? value[key] : [value];
    }
    return (Array.isArray(value) ? value : []).slice(0, 5000).map(flat);
  }
  function rowsOfDocs(answer) {
    var docs = Array.isArray(answer) ? answer : answer && (answer.documents || answer.docs || answer.items) || [];
    return docs.map(function (d) { return d && typeof d.data === "object" && d.data ? d.data : d; })
      .filter(function (d) { return d && typeof d === "object"; });
  }
  function isOwner() {
    if (owner === null) {
      owner = Promise.resolve(g.capabilities()).then(function (info) { return !!(info && info.viewer && info.viewer.is_owner); })
        .catch(function () { return false; });
    }
    return owner;
  }
  function saveCache(id, rows, at) {
    var kept = rows;
    while (kept.length && JSON.stringify(kept).length > MAX_CACHE_CHARS) kept = kept.slice(0, Math.floor(kept.length / 2));
    return isOwner().then(function (mine) {
      if (mine) return g.db.set(config.cache, id, { rows: kept, at: at });
    }).catch(function () { /* a full db: the page still works, it opens without the cache */ });
  }
  function readCaches() {
    return Promise.all(sources.map(function (src) {
      return Promise.resolve(g.db.get(config.cache, src.id)).then(function (doc) {
        var kept = doc && doc.data;
        if (kept && Array.isArray(kept.rows) && !data["src:" + src.id]) {
          data["src:" + src.id] = stamped(kept.rows, kept.at);
          updated = updated === null ? kept.at : Math.min(updated, kept.at);
        }
      }).catch(function () {});
    }));
  }
  function loadSource(src) {
    return Promise.resolve(g.connectors.call(src.connector, src.operation, src.args || {})).then(function (answer) {
      var rows = rowsOfAnswer(answer && answer.data, src.path), at = Date.now();
      data["src:" + src.id] = stamped(rows, at);
      return saveCache(src.id, rows, at);
    });
  }
  function loadCollection(name) {
    return Promise.resolve(g.db.list(name)).then(function (answer) { data["db:" + name] = stamped(rowsOfDocs(answer)); });
  }
  var collections = charts.map(function (spec) { return spec.collection; }).filter(function (name, i, all) {
    return name && all.indexOf(name) === i;
  });
  var running = null;
  function refresh() {
    if (!g || running) return running || Promise.resolve();
    var button = bar && bar.querySelector(".dash-refresh");
    if (button) { button.disabled = true; button.textContent = t("Refreshing…"); }
    running = Promise.all(sources.map(function (src) {
      return loadSource(src).then(function () { return null; }, function (error) { return error; });
    }).concat(collections.map(function (name) { return loadCollection(name).then(function () { return null; }, function (error) { return error; }); })))
      .then(function (errors) {
        var failed = errors.filter(Boolean)[0];
        if (!failed) updated = Date.now();
        say(failed ? t("Could not refresh: {error}", { error: failed.message || String(failed) }) : "");
        drawAll(true);
        controls();
      }).then(function () {
        running = null;
        if (button) { button.disabled = false; button.textContent = t("Refresh"); }
      });
    return running;
  }

  // ----- the header controls ---------------------------------------------------------------------------------
  function node(tag, attrs, label) {
    var made = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { made.setAttribute(k, attrs[k]); });
    if (label) made.textContent = label;
    return made;
  }
  function storedChoice() {
    try {
      var kept = localStorage.getItem("carlegid.dashboard.refresh:" + location.pathname);
      if (kept !== null && CHOICES.indexOf(+kept) >= 0) return +kept;
    } catch (error) { /* an opaque origin: no storage */ }
    return CHOICES.indexOf(+config.refresh) >= 0 ? +config.refresh : 0;
  }
  function every(seconds) {
    clearInterval(timer);
    timer = seconds ? setInterval(function () { if (document.visibilityState !== "hidden") refresh(); }, seconds * 1000) : 0;
  }
  var stampNode = null, selects = {};
  function controls() {
    if (stampNode) stampNode.textContent = updated ? t("Updated at {time}", { time: clock(updated) }) : "";
    filters.forEach(function (f) {
      var select = selects[f.column];
      if (!select) return;
      var current = select.value, values = categories(f.column);
      if (select.getAttribute("data-values") === values.join("\u0001")) return;
      select.setAttribute("data-values", values.join("\u0001"));
      select.textContent = "";
      select.appendChild(node("option", { value: "" }, t("All")));
      values.forEach(function (v) { var o = node("option", { value: v }, v); if (v === current) o.selected = true; select.appendChild(o); });
    });
  }
  function build() {
    if (!bar || (!filters.length && !sources.length && !collections.length)) return;
    bar.hidden = false;
    var group = node("div", { "class": "dash-filters", role: "group" });
    filters.forEach(function (f) {
      var name = f.label || f.column;
      if (f.type === "date") {
        ["from", "to"].forEach(function (end) {
          var input = node("input", { type: "date", "aria-label": name + " · " + t(end === "from" ? "From" : "To") });
          input.addEventListener("change", function () { chosen[end] = input.value; filtered(); });
          var label = node("label", { "class": "dash-field" }, t(end === "from" ? "From" : "To") + " ");
          label.appendChild(input);
          group.appendChild(label);
        });
      } else {
        var select = node("select", { "aria-label": name });
        select.addEventListener("change", function () { chosen.values[f.column] = select.value; filtered(); });
        selects[f.column] = select;
        var label = node("label", { "class": "dash-field" }, name + " ");
        label.appendChild(select);
        group.appendChild(label);
      }
    });
    if (filters.length) {
      var clear = node("button", { type: "button", "class": "dash-button" }, t("Clear filters"));
      clear.addEventListener("click", function () {
        chosen = { from: "", to: "", values: {} };
        cross = null;
        chipShow();
        group.querySelectorAll("input, select").forEach(function (input) { input.value = ""; });
        filtered();
      });
      group.appendChild(clear);
      bar.appendChild(group);
    }
    if (!g || (!sources.length && !collections.length)) return;
    var live = node("div", { "class": "dash-live" });
    stampNode = node("span", { "class": "dash-stamp muted", "aria-live": "polite" });
    var button = node("button", { type: "button", "class": "dash-button dash-refresh" }, t("Refresh"));
    button.addEventListener("click", function () { refresh(); });
    var auto = node("select", { "aria-label": t("Auto refresh"), title: t("Auto refresh") });
    CHOICES.forEach(function (seconds, i) { auto.appendChild(node("option", { value: String(seconds) }, t(CHOICE_LABELS[i]))); });
    auto.value = String(storedChoice());
    auto.addEventListener("change", function () {
      try { localStorage.setItem("carlegid.dashboard.refresh:" + location.pathname, auto.value); } catch (error) { /* not kept */ }
      every(+auto.value);
    });
    var autoLabel = node("label", { "class": "dash-field" }, t("Auto refresh") + " ");
    autoLabel.appendChild(auto);
    live.appendChild(stampNode);
    live.appendChild(button);
    live.appendChild(autoLabel);
    bar.appendChild(live);
    every(+auto.value);
  }

  build();
  controls();
  drawAll(true);
  var board = window.CarlEgidDashboard;              // {keep, charts} above, and for the editor:
  board.reconfigure = function (next) {
    charts = board.charts = next.charts || [];
    filters = next.filters || [];
    Object.keys(next.rows || {}).forEach(function (path) { data["file:" + path] = stamped(next.rows[path].slice()); });
    chosen = { from: "", to: "", values: {} };
    cross = null;
    if (chip) chipShow();
    selects = {};
    stampNode = null;
    if (bar) { bar.textContent = ""; bar.hidden = true; }
    build();
    controls();
    drawAll(true);
    document.dispatchEvent(new CustomEvent("carlegid-dashboard-filter"));
    document.dispatchEvent(new CustomEvent("carlegid-dashboard-cards"));
  };
  board.rows = function (spec) { return data[keyOf(spec)] || null; };
  // the rows a chart draws now (the filters and a cross-filter applied): its CSV download (dashboard_card.js)
  board.shown = function (spec) { return (data[keyOf(spec)] || []).filter(function (row) { return keep(row, spec.index); }); };
  if (typeof ResizeObserver === "function") {
    var pending = 0;
    new ResizeObserver(function () { clearTimeout(pending); pending = setTimeout(function () { drawAll(); }, 120); })
      .observe(document.querySelector("main.dashboard") || document.body);
  }
  if (!g) return;
  readCaches().then(function () {
    if (updated) say(t("Last saved data, from {time}", { time: clock(updated) }));
    drawAll(true);
    controls();
    return refresh();
  });
  collections.forEach(function (name) {
    if (typeof g.db.subscribe === "function") { g.db.subscribe(name, function () { loadCollection(name).then(function () { drawAll(true); }); }); return; }
    setInterval(function () {
      if (document.visibilityState !== "hidden") loadCollection(name).then(function () { drawAll(true); }, function () {});
    }, POLL_MS);
  });
})();
