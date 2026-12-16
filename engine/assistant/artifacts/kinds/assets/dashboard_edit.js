// The dashboard kind's editor (kinds/dashboard.py, loaded for the owner or an editor by assets/edit_boot.js, on
// assets/edit_core.js): in a panel beside the dashboard, which is drawn again as you type (assets/dashboard.js
// CarlEgidDashboard.reconfigure, assets/dashboard_draw.js), the title and description; the data files as grids
// (cells written, rows and columns added, renamed and deleted, cells copied from a spreadsheet pasted in: tab
// separated, they fill the grid from the cell); the charts and KPIs (type, title, data, the x column, the value
// columns, how rows are combined, stacked, trend line, unit, full width) added, reordered, duplicated and deleted;
// the filters (a date range or a category on a column). Renaming a column renames it in the charts and filters.
// The connector sources and the db collections are kept as they are: their charts edit only their layout, and the
// panel says so. Saved as dashboard.json plus the data files that changed, each in its own format (CSV or JSON).
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, t = E.t, el = E.el, given = E.data || {};
  if (!document.querySelector("main.dashboard") || !root.CarlEgidDashboard) return;
  var MAX_TEXT = 120, MAX_CHARTS = 60, MAX_FILTERS = 6, MAX_COLUMNS = 40, PAGE = 100;
  var TYPES = [["bar", "Bars"], ["line", "Line"], ["area", "Area"], ["scatter", "Points"], ["pie", "Pie"], ["table", "Table"],
               ["kpi", "Indicator (KPI)"]];
  var AGGS = [["", "Each row"], ["sum", "Sum"], ["avg", "Average"], ["count", "Count"], ["min", "Minimum"], ["max", "Maximum"],
              ["last", "Last value"]];
  var KEYS = ["type", "title", "data", "collection", "source", "x", "y", "columns", "agg", "stacked", "trend", "unit", "wide"];
  var spec0 = given.spec || {}, shown = {}, pending = 0, lists = function () {}, fresh = !!given.fresh;
  var figures = {};                  // the styles (checked colours) and notes of the charts as the engine drew them
  Array.prototype.forEach.call(document.querySelectorAll("main.dashboard figure[data-chart]"), function (fig) {
    figures[fig.getAttribute("data-chart")] = { style: fig.getAttribute("style") || "", note: fig.querySelector(".chart-note") };
  });

  function text(value) { return value === null || value === undefined ? "" : String(value); }
  function clean(value, limit) { return text(value).split(/\s+/).join(" ").trim().slice(0, limit || MAX_TEXT); }
  function list(value) { return value === null || value === undefined || value === "" ? [] : Array.isArray(value) ? value.map(String) : [String(value)]; }
  function typed(value) {
    var s = text(value).trim().replace("−", "-");
    return /^[-+]?(\d[\d_]*\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(s) && isFinite(Number(s.replace(/_/g, ""))) ? Number(s.replace(/_/g, "")) : text(value);
  }
  function chartOf(chart, index) {
    var rest = {};
    Object.keys(chart).forEach(function (key) { if (KEYS.indexOf(key) < 0) rest[key] = chart[key]; });
    return { type: text(chart.type) || "bar", title: text(chart.title), data: text(chart.data), collection: text(chart.collection),
             source: text(chart.source), x: text(chart.x), y: list(chart.y), columns: list(chart.columns),
             agg: AGGS.some(function (a) { return a[0] === chart.agg; }) ? text(chart.agg) : "", stacked: !!chart.stacked,
             trend: !!chart.trend, unit: text(chart.unit), wide: !!chart.wide, rest: rest, fig: index };
  }
  var restSpec = {};
  Object.keys(spec0).forEach(function (key) { if (["title", "description", "charts", "filters"].indexOf(key) < 0) restSpec[key] = spec0[key]; });
  var tables0 = given.tables || {}, initial = {};
  var start = {
    title: text(spec0.title), description: text(spec0.description), rest: restSpec,
    charts: (Array.isArray(spec0.charts) ? spec0.charts : []).filter(function (c) { return c && typeof c === "object"; }).map(chartOf),
    filters: (Array.isArray(spec0.filters) ? spec0.filters : []).filter(function (f) { return f && typeof f === "object"; })
      .map(function (f) { return { type: f.type === "date" ? "date" : "category", column: text(f.column), label: text(f.label) }; }),
    tables: Object.keys(tables0).map(function (path) {
      var tb = tables0[path];
      return { path: path, columns: tb.columns.slice(), was: tb.columns.slice(), rows: tb.rows.map(function (r) { return r.slice(); }), json: !!tb.json };
    })
  };
  var viewed = {};                   // what the data views under the charts show
  start.tables.forEach(function (tb) { initial[tb.path] = viewed[tb.path] = JSON.stringify([tb.columns, tb.rows]); });
  var live = !!(spec0.sources && Object.keys(spec0.sources).length) || start.charts.some(function (c) { return c.source || c.collection; });

  // ----- the source files ------------------------------------------------------------------------------------------
  function filled(row) { return row.some(function (cell) { return text(cell).trim() !== ""; }); }
  function chartJson(c) {
    var out = { type: c.type };
    if (clean(c.title)) out.title = clean(c.title);
    if (c.source) out.source = c.source; else if (c.collection) out.collection = c.collection; else out.data = c.data;
    if (c.type === "table") { if (c.columns.length) out.columns = c.columns.slice(); }
    else {
      if (c.type !== "kpi" && c.x) out.x = c.x;
      var ys = c.type === "pie" || c.type === "kpi" ? c.y.slice(0, 1) : c.y;
      if (ys.length) out.y = ys.length === 1 ? ys[0] : ys.slice();
      if (c.agg && c.type !== "scatter") out.agg = c.agg;
    }
    if (c.type === "bar" && c.stacked) out.stacked = true;
    if (c.type === "scatter" && c.trend) out.trend = true;
    if (c.type === "kpi" && clean(c.unit, 20)) out.unit = clean(c.unit, 20);
    if (c.wide && c.type !== "kpi" && c.type !== "table") out.wide = true;
    Object.keys(c.rest).forEach(function (key) { if (!(key in out)) out[key] = c.rest[key]; });
    return out;
  }
  function specOf(model) {
    var out = {};
    if (clean(model.title)) out.title = clean(model.title);
    if (clean(model.description, 400)) out.description = clean(model.description, 400);
    out.charts = model.charts.map(chartJson);
    var filters = model.filters.filter(function (f) { return f.column; }).map(function (f) {
      var made = { type: f.type, column: f.column };
      if (clean(f.label)) made.label = clean(f.label);
      return made;
    });
    if (filters.length || "filters" in spec0) out.filters = filters;
    Object.keys(model.rest).forEach(function (key) { out[key] = model.rest[key]; });
    return out;
  }
  function csvCell(value) { value = text(value); return /[",\n\r]|^\s|\s$/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value; }
  function tableText(tb) {
    var rows = tb.rows.filter(filled);
    if (tb.json) {
      return JSON.stringify(rows.map(function (row) {
        var made = {};
        tb.columns.forEach(function (column, i) { made[column] = text(row[i]) === "" ? null : typed(row[i]); });
        return made;
      }), null, 1) + "\n";
    }
    return [tb.columns].concat(rows).map(function (row) { return row.map(csvCell).join(","); }).join("\n") + "\n";
  }
  function files(model) {
    var out = { "dashboard.json": JSON.stringify(specOf(model), null, 2) + "\n" };
    model.tables.forEach(function (tb) { if (initial[tb.path] !== JSON.stringify([tb.columns, tb.rows])) out[tb.path] = tableText(tb); });
    return out;
  }
  function saved(sent) {
    ed.model.tables.forEach(function (tb) { if (sent[tb.path] !== undefined) initial[tb.path] = JSON.stringify([tb.columns, tb.rows]); });
  }

  // ----- columns -----------------------------------------------------------------------------------------------
  function tableOf(model, path) { return model.tables.filter(function (tb) { return tb.path === path; })[0] || null; }
  function liveRows(c) { return c.source || c.collection ? root.CarlEgidDashboard.rows(chartJson(c)) : null; }
  function columnsOf(model, c) {
    var tb = c.data ? tableOf(model, c.data) : null;
    if (tb) return tb.columns.filter(Boolean);
    var rows = liveRows(c) || [];
    return rows.length ? Object.keys(rows[0]) : [];
  }
  function numeric(tb) {
    return tb.columns.filter(function (column, i) {
      var values = tb.rows.map(function (row) { return text(row[i]).trim(); }).filter(Boolean);
      return values.length && values.every(function (v) { return typeof typed(v) === "number"; });
    });
  }
  function allColumns(model) {
    var seen = {};
    model.tables.forEach(function (tb) { tb.columns.forEach(function (c) { if (c) seen[c] = true; }); });
    model.charts.forEach(function (c) { if (!c.data) columnsOf(model, c).forEach(function (name) { seen[name] = true; }); });
    return Object.keys(seen);
  }
  function badColumn(tb, i) {
    var name = clean(tb.columns[i]);
    return !name || tb.columns.some(function (other, j) { return j !== i && clean(other) === name; });
  }
  function rename(model, tb, before, after) {
    if (!before || before === after) return;
    model.charts.forEach(function (c) {
      if (c.data !== tb.path) return;
      if (c.x === before) c.x = after;
      c.y = c.y.map(function (y) { return y === before ? after : y; });
      c.columns = c.columns.map(function (y) { return y === before ? after : y; });
    });
    model.filters.forEach(function (f) { if (f.column === before) f.column = after; });
  }
  function problemOf(model, c) {
    if (c.type === "table") return "";
    return !c.y.length && c.agg !== "count" ? t("Choose the values of this chart") : "";
  }

  // ----- the live view ----------------------------------------------------------------------------------------
  function update(model) { cancelAnimationFrame(pending); pending = requestAnimationFrame(function () { draw(model); }); }
  function draw(model) {
    var main = document.querySelector("main.dashboard"), header = main && main.querySelector("header");
    if (!header) return;
    var h1 = header.querySelector("h1");
    if (h1) h1.textContent = clean(model.title) || given.title || t("Dashboard");
    var about = header.querySelector("p.muted:not(.live-state)");
    if (clean(model.description, 400)) {
      if (!about) { about = el("p", "muted"); h1.parentNode.insertBefore(about, h1.nextSibling); }
      about.textContent = clean(model.description, 400);
    } else if (about) about.remove();
    Array.prototype.forEach.call(main.querySelectorAll(":scope > .kpis, :scope > .grid"), function (node) { node.remove(); });
    var kpis = el("div", "kpis"), grid = el("div", "grid");
    model.charts.forEach(function (c, i) {
      var wide = (c.wide || c.type === "table") && c.type !== "kpi", fig = el("figure", "card chart" + (wide ? " wide" : "") + (c.type === "kpi" ? " kpi" : ""));
      fig.setAttribute("data-chart", String(i));
      var drawn = figures[String(c.fig)];
      if (drawn && drawn.style) fig.setAttribute("style", drawn.style);
      if (clean(c.title)) fig.appendChild(el("figcaption", "", clean(c.title)));
      fig.appendChild(el("div", "chart-body"));
      if (drawn && drawn.note) fig.appendChild(drawn.note.cloneNode(true));
      (c.type === "kpi" ? kpis : grid).appendChild(fig);
    });
    if (!model.charts.length) grid.appendChild(el("p", "muted", "No charts."));
    if (kpis.children.length) header.parentNode.insertBefore(kpis, header.nextSibling);
    header.parentNode.insertBefore(grid, (kpis.children.length ? kpis : header).nextSibling);
    var rows = {};
    model.tables.forEach(function (tb) {
      rows[tb.path] = tb.rows.filter(filled).map(function (row) {
        var made = {};
        tb.columns.forEach(function (column, i) { if (column) made[column] = typed(row[i]); });
        return made;
      });
    });
    var charts = model.charts.map(function (c, i) { var made = chartJson(c); made.index = i; return made; });
    root.CarlEgidDashboard.reconfigure({ charts: charts, filters: specOf(model).filters || [], rows: rows });
  }
  // the data views under the charts, drawn again for the files that changed, after the editor is closed
  function dataViews(model) {
    var main = document.querySelector("main.dashboard");
    model.tables.forEach(function (tb) {
      var rows = tb.rows.filter(filled), before = null;
      Array.prototype.forEach.call(main.querySelectorAll(":scope > .data-view"), function (node) { if (node.getAttribute("aria-label") === tb.path) before = node; });
      if (viewed[tb.path] === JSON.stringify([tb.columns, tb.rows])) return;
      if (before) before.remove();
      if (!rows.length) return;
      var section = el("section", "data-view"), head = el("header"), h2 = el("h2");
      section.setAttribute("aria-label", tb.path); section.setAttribute("data-path", tb.path);
      h2.appendChild(el("span", "", t("Data")));
      h2.appendChild(document.createTextNode(" · " + tb.path));
      var filter = el("input", "data-filter"); filter.type = "search";
      filter.setAttribute("aria-label", t("Filter rows"));
      [h2, filter, el("span", "data-count muted")].forEach(function (node) { head.appendChild(node); });
      var wrap = el("div", "table-wrap"), table = el("table", "data-table"), tr = table.createTHead().insertRow(), body = table.createTBody();
      tb.columns.forEach(function (column, i) {          // a column of numbers: written in the page's language
        var th = el("th", rows.every(function (row) { return text(row[i]).trim() === "" || typeof typed(row[i]) === "number"; }) ? "num" : "", column);
        th.scope = "col"; th.title = t("Sort by this column"); tr.appendChild(th); });
      rows.slice(0, 2000).forEach(function (row) {
        var line = body.insertRow();
        tb.columns.forEach(function (column, i) { var td = line.insertCell(); td.textContent = text(row[i]); if (typeof typed(row[i]) === "number") td.className = "num"; });
      });
      wrap.appendChild(table);
      [head, wrap].forEach(function (node) { section.appendChild(node); });
      main.appendChild(section);
      if (root.CarlEgidDashboardTable) root.CarlEgidDashboardTable.bind(section);
      viewed[tb.path] = JSON.stringify([tb.columns, tb.rows]);
    });
    Array.prototype.forEach.call(main.querySelectorAll(":scope > .data-view"), function (node) { node.removeAttribute("data-ce-hidden"); });
  }

  // ----- the panel: helpers ---------------------------------------------------------------------------------------
  function choice(label, key, options, current, run) {
    var wrap = el("label", "ce-field"), select = el("select");
    wrap.appendChild(el("span", "ce-label", label));
    select.setAttribute("data-k", key);
    if (current && !options.some(function (o) { return o[0] === current; })) options = options.concat([[current, current]]);
    options.forEach(function (o) { var option = el("option", "", o[1]); option.value = o[0]; option.selected = o[0] === current; select.appendChild(option); });
    select.addEventListener("change", function () { run(select.value); });
    wrap.appendChild(select);
    return wrap;
  }
  function tick(label, key, on, run) {
    var wrap = el("label", "de-tick"), box = el("input"); box.type = "checkbox"; box.checked = !!on;
    box.setAttribute("data-k", key);
    box.addEventListener("change", function () { run(box.checked); });
    wrap.appendChild(box);
    wrap.appendChild(el("span", "", label));
    return wrap;
  }
  function ticks(label, key, names, chosen, run) {
    var set = el("fieldset", "de-ticks");
    set.appendChild(el("legend", "ce-label", label));
    names.forEach(function (name, n) {
      set.appendChild(tick(name, key + "-" + n, chosen.indexOf(name) >= 0, function (on) {
        var next = names.filter(function (other) { return other === name ? on : chosen.indexOf(other) >= 0; });
        chosen.filter(function (other) { return names.indexOf(other) < 0; }).forEach(function (other) { next.push(other); });
        run(next);
      }));
    });
    return set;
  }
  function move(ed, items, index, delta, key) {
    var to = index + delta;
    if (to < 0 || to >= items.length) return;
    items.splice(to, 0, items.splice(index, 1)[0]);
    ed.changed();
    ed.redraw(key + to + "-title");
  }

  // ----- the panel: charts --------------------------------------------------------------------------------------
  function chartCard(ed, model, c, i) {
    var node = el("li", "ce-card de-card"), key = "c" + i;
    node.setAttribute("data-ce-move", "");
    node.ceMove = function (delta) { move(ed, model.charts, i, delta, "c"); };
    var head = el("div", "ce-card-head");
    head.appendChild(el("span", "ce-num", String(i + 1)));
    head.appendChild(ed.field({ label: t("Title"), value: c.title, key: key + "-title", max: MAX_TEXT, cls: "ce-grow",
                                onInput: function (v) { c.title = v; ed.changed(key + "title"); } }));
    head.appendChild(ed.tools({ first: i === 0, last: i === model.charts.length - 1,
      up: function () { move(ed, model.charts, i, -1, "c"); }, down: function () { move(ed, model.charts, i, 1, "c"); },
      copy: model.charts.length < MAX_CHARTS ? function () {
        var copy = JSON.parse(JSON.stringify(c));
        model.charts.splice(i + 1, 0, copy);
        ed.changed();
        ed.redraw("c" + (i + 1) + "-title");
      } : null,
      remove: function () {
        model.charts.splice(i, 1);
        ed.changed();
        ed.say(t("Deleted: {name}", { name: clean(c.title) || t(TYPES.filter(function (x) { return x[0] === c.type; }).concat([[c.type, c.type]])[0][1]) }));
        ed.redraw(model.charts.length ? "c" + Math.min(i, model.charts.length - 1) + "-title" : "add-chart");
      } }));
    node.appendChild(head);
    var row = el("div", "ce-cols");
    row.appendChild(choice(t("Chart type"), key + "-type", TYPES.map(function (x) { return [x[0], t(x[1])]; }), c.type, function (v) {
      c.type = v;
      var names = columnsOf(model, c), tb = c.data ? tableOf(model, c.data) : null, nums = tb ? numeric(tb) : [];
      if ((v === "pie" || v === "kpi") && c.y.length > 1) c.y = c.y.slice(0, 1);
      if (v !== "kpi" && v !== "table" && !c.x) c.x = names.filter(function (n) { return nums.indexOf(n) < 0; })[0] || names[0] || "";
      if (v === "kpi" && !c.agg) c.agg = "sum";
      if (!c.y.length && v !== "table" && nums.length) c.y = [nums[0]];
      ed.changed();
      ed.redraw(key + "-type");
    }));
    if (c.source || c.collection) {
      var where = el("p", "de-live"); where.appendChild(el("span", "ce-label", t("Data")));
      where.appendChild(el("span", "", t("Live source: {name}", { name: c.source || c.collection })));
      row.appendChild(where);
    } else {
      row.appendChild(choice(t("Data"), key + "-data", model.tables.map(function (tb) { return [tb.path, tb.path]; }), c.data, function (v) {
        c.data = v;
        var names = columnsOf(model, c);
        if (c.x && names.indexOf(c.x) < 0) c.x = "";
        c.y = c.y.filter(function (y) { return names.indexOf(y) >= 0; });
        c.columns = c.columns.filter(function (y) { return names.indexOf(y) >= 0; });
        ed.changed();
        ed.redraw(key + "-data");
      }));
    }
    node.appendChild(row);
    var names = columnsOf(model, c), known = names.length > 0;
    function pick(label, k, value, run) {               // a column: a list when the columns are known, else typed
      if (!known) return ed.field({ label: label, value: value, key: k, max: 80, onInput: function (v) { run(v.trim()); } });
      return choice(label, k, [["", "—"]].concat(names.map(function (n) { return [n, n]; })), value, function (v) { run(v); ed.redraw(k); });
    }
    var more = el("div", "ce-cols");
    if (c.type === "table") {
      if (known) node.appendChild(ticks(t("Columns shown (none ticked: all)"), key + "-cols", names, c.columns, function (next) { c.columns = next; ed.changed(); }));
    } else {
      if (c.type !== "kpi") more.appendChild(pick(t(c.type === "pie" ? "Labels" : "Categories (x)"), key + "-x", c.x, function (v) { c.x = v; ed.changed(key + "x"); }));
      if (c.type === "pie" || c.type === "kpi" || !known) {
        more.appendChild(pick(t(c.type === "pie" || c.type === "kpi" ? "Value" : "Values (y)"), key + "-y", c.y.join(", "), function (v) {
          c.y = v.split(",").map(function (s) { return s.trim(); }).filter(Boolean);
          ed.changed(key + "y");
          warn();
        }));
      }
      if (c.type !== "scatter") {
        more.appendChild(choice(t("Combine rows"), key + "-agg", AGGS.filter(function (a) { return a[0] || c.type !== "kpi"; }).map(function (a) { return [a[0], t(a[1])]; }),
                                c.agg, function (v) { c.agg = v; ed.changed(); warn(); }));
      }
      if (c.type === "kpi") more.appendChild(ed.field({ label: t("Unit"), value: c.unit, key: key + "-unit", max: 20, onInput: function (v) { c.unit = v; ed.changed(key + "unit"); } }));
    }
    node.appendChild(more);
    if (known && ["bar", "line", "area", "scatter"].indexOf(c.type) >= 0) {
      node.appendChild(ticks(t("Values (y)"), key + "-y", names.filter(function (n) { return n !== c.x; }), c.y, function (next) { c.y = next; ed.changed(); warn(); }));
    }
    var options = el("div", "de-options");
    if (c.type === "bar") options.appendChild(tick(t("Stacked"), key + "-stacked", c.stacked, function (on) { c.stacked = on; ed.changed(); }));
    if (c.type === "scatter") options.appendChild(tick(t("Trend line"), key + "-trend", c.trend, function (on) { c.trend = on; ed.changed(); }));
    if (c.type !== "kpi" && c.type !== "table") options.appendChild(tick(t("Full width"), key + "-wide", c.wide, function (on) { c.wide = on; ed.changed(); }));
    if (options.children.length) node.appendChild(options);
    var note = node.appendChild(el("p", "ce-warn"));
    function warn() { var found = problemOf(model, c); note.textContent = found; note.hidden = !found; }
    warn();
    return node;
  }
  function addChart(ed, model, kind) {
    var tb = model.tables[0], sources = model.rest.sources;
    var firstSource = Array.isArray(sources) ? sources[0] : sources && typeof sources === "object" ? { id: Object.keys(sources)[0] } : null;
    var c = chartOf({ type: kind }, -1);
    if (tb) {
      var nums = numeric(tb), names = tb.columns.filter(Boolean);
      c.data = tb.path;
      c.y = nums.slice(0, 1);
      if (kind !== "kpi") c.x = names.filter(function (n) { return nums.indexOf(n) < 0; })[0] || names[0] || "";
    } else if (firstSource && firstSource.id) c.source = String(firstSource.id);
    else { tb = newTable(model); c.data = tb.path; c.x = tb.columns[0]; c.y = [tb.columns[1]]; }
    if (kind === "kpi") c.agg = "sum";
    model.charts.push(c);
    ed.changed();
    ed.redraw("c" + (model.charts.length - 1) + "-title");
  }

  // ----- the panel: filters -------------------------------------------------------------------------------------
  function filterRow(ed, model, f, i) {
    var node = el("li", "ce-card de-filter"), key = "f" + i, row = el("div", "ce-cols");
    row.appendChild(choice(t("Type"), key + "-type", [["category", t("Category")], ["date", t("Date range")]], f.type, function (v) { f.type = v; ed.changed(); }));
    var names = allColumns(model);
    row.appendChild(choice(t("Column"), key + "-column", [["", "—"]].concat(names.map(function (n) { return [n, n]; })), f.column, function (v) { f.column = v; ed.changed(); }));
    row.appendChild(ed.field({ label: t("Label"), value: f.label, key: key + "-label", max: 80, onInput: function (v) { f.label = v; ed.changed(key + "label"); } }));
    node.appendChild(row);
    node.appendChild(ed.tools({ remove: function () { model.filters.splice(i, 1); ed.changed(); ed.redraw(model.filters.length ? "f0-column" : "add-filter"); } }));
    return node;
  }

  // ----- the panel: data grids ----------------------------------------------------------------------------------
  function newTable(model) {
    var n = 1, path = "data.csv";
    while (tableOf(model, path) || initial[path]) { n += 1; path = "data" + n + ".csv"; }
    var columns = [t("Label"), t("Value")];
    var tb = { path: path, columns: columns, was: columns.slice(), rows: [["", ""], ["", ""], ["", ""]], json: false };
    model.tables.push(tb);
    return tb;
  }
  function freeName(tb) {
    var n = tb.columns.length + 1;
    while (tb.columns.indexOf(t("Column {n}", { n: n })) >= 0) n += 1;
    return t("Column {n}", { n: n });
  }
  function addColumn(tb, name) {
    tb.columns.push(name || freeName(tb));
    tb.was.push(tb.columns[tb.columns.length - 1]);
    tb.rows.forEach(function (row) { row.push(""); });
  }
  function paste(ed, model, tb, ti, ri, ci, data) {
    var lines = data.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n").map(function (line) { return line.split("\t"); });
    if (ri < 0) {                                       // into a column name: the first line names the columns
      lines.shift().forEach(function (name, n) {
        while (ci + n >= tb.columns.length && tb.columns.length < MAX_COLUMNS) addColumn(tb);
        if (ci + n < tb.columns.length) { rename(model, tb, tb.was[ci + n], name.trim()); tb.columns[ci + n] = name.trim(); tb.was[ci + n] = name.trim(); }
      });
      ri = 0;
    }
    lines.forEach(function (cells, r) {
      while (ri + r >= tb.rows.length) tb.rows.push(tb.columns.map(function () { return ""; }));
      cells.forEach(function (value, n) {
        while (ci + n >= tb.columns.length && tb.columns.length < MAX_COLUMNS) addColumn(tb);
        if (ci + n < tb.columns.length) tb.rows[ri + r][ci + n] = value.trim();
      });
    });
    shown[tb.path] = Math.max(shown[tb.path] || PAGE, ri + lines.length);
    ed.changed();
    ed.redraw("t" + ti + "-r" + ri + "-c" + ci);
  }
  function gridInput(ed, value, key, label, onInput, onPaste) {
    var input = el("input"); input.type = "text"; input.value = text(value);
    input.setAttribute("data-k", key);
    input.setAttribute("aria-label", label);
    input.addEventListener("input", function () { onInput(input.value, input); });
    input.addEventListener("paste", function (event) {
      var data = event.clipboardData ? event.clipboardData.getData("text/plain") : "";
      if (!/[\t\n]/.test(data.replace(/\r?\n$/, ""))) return;
      event.preventDefault();
      onPaste(data);
    });
    return input;
  }
  function tableCard(ed, model, tb, ti) {
    var node = el("section", "ce-card de-table"), key = "t" + ti, limit = shown[tb.path] || PAGE;
    node.appendChild(el("h3", "de-path", tb.path));
    var wrap = el("div", "de-grid-wrap"), table = el("table", "de-grid"), head = table.createTHead().insertRow(), body = table.createTBody();
    head.appendChild(el("th", "de-corner"));
    tb.columns.forEach(function (name, ci) {
      var th = el("th"), box = el("div", "de-colhead");
      var input = gridInput(ed, name, key + "-h" + ci, t("Column {n}", { n: ci + 1 }), function (v, node) {
        tb.columns[ci] = v;
        var bad = badColumn(tb, ci);
        node.setAttribute("aria-invalid", String(bad));
        if (!bad) { rename(model, tb, tb.was[ci], clean(v)); tb.was[ci] = clean(v); lists(); }
        ed.changed(key + "h" + ci);
      }, function (data) { paste(ed, model, tb, ti, -1, ci, data); });
      input.setAttribute("aria-invalid", String(badColumn(tb, ci)));
      box.appendChild(input);
      var drop = ed.button("✕", "ce-icon ce-danger de-drop", function () {
        var gone = tb.was[ci];
        tb.columns.splice(ci, 1);
        tb.was.splice(ci, 1);
        tb.rows.forEach(function (row) { row.splice(ci, 1); });
        model.charts.forEach(function (c) {
          if (c.data !== tb.path) return;
          if (c.x === gone) c.x = "";
          c.y = c.y.filter(function (y) { return y !== gone; });
          c.columns = c.columns.filter(function (y) { return y !== gone; });
        });
        ed.changed();
        ed.say(t("Deleted: {name}", { name: gone }));
        ed.redraw(tb.columns.length ? key + "-h" + Math.min(ci, tb.columns.length - 1) : key + "-addcol");
      }, t("Delete the column"));
      drop.disabled = tb.columns.length <= 1;
      box.appendChild(drop);
      th.appendChild(box);
      head.appendChild(th);
    });
    tb.rows.slice(0, limit).forEach(function (row, ri) {
      var line = body.insertRow(), num = el("th", "de-rownum");
      num.scope = "row";
      num.appendChild(el("span", "", String(ri + 1)));
      num.appendChild(ed.button("✕", "ce-icon ce-danger de-drop", function () {
        tb.rows.splice(ri, 1);
        ed.changed();
        ed.redraw(tb.rows.length ? key + "-r" + Math.min(ri, tb.rows.length - 1) + "-c0" : key + "-addrow");
      }, t("Delete the row") + " " + (ri + 1)));
      line.appendChild(num);
      tb.columns.forEach(function (name, ci) {
        var td = line.insertCell();
        td.appendChild(gridInput(ed, row[ci], key + "-r" + ri + "-c" + ci, (name || t("Column {n}", { n: ci + 1 })) + " · " + (ri + 1), function (v) {
          row[ci] = v;
          ed.changed(key + "r" + ri + "c" + ci);
        }, function (data) { paste(ed, model, tb, ti, ri, ci, data); }));
      });
    });
    body.addEventListener("keydown", function (event) {              // Enter / arrows: the cell above or below
      var input = event.target, k = input.getAttribute && input.getAttribute("data-k"), m = k && /-r(\d+)-c(\d+)$/.exec(k);
      if (!m || event.altKey || event.ctrlKey || event.metaKey) return;
      var ri = +m[1], ci = +m[2], to = event.key === "ArrowUp" || (event.key === "Enter" && event.shiftKey) ? ri - 1
        : event.key === "ArrowDown" || event.key === "Enter" ? ri + 1 : -2;
      if (to === -2) return;
      event.preventDefault();
      if (to < 0) return;
      if (to >= tb.rows.length) {
        if (event.key !== "Enter") return;
        tb.rows.push(tb.columns.map(function () { return ""; }));
        shown[tb.path] = Math.max(limit, tb.rows.length);
        ed.changed();
        ed.redraw(key + "-r" + to + "-c" + ci);
        return;
      }
      if (to >= limit) { shown[tb.path] = limit + PAGE; ed.redraw(key + "-r" + to + "-c" + ci); return; }
      var next = node.querySelector('[data-k="' + key + "-r" + to + "-c" + ci + '"]');
      if (next) { next.focus(); next.select(); }
    });
    wrap.appendChild(table);
    node.appendChild(wrap);
    var add = el("div", "ce-add");
    var addRow = ed.button("+ " + t("Add a row"), "", function () {
      tb.rows.push(tb.columns.map(function () { return ""; }));
      shown[tb.path] = Math.max(limit, tb.rows.length);
      ed.changed();
      ed.redraw(key + "-r" + (tb.rows.length - 1) + "-c0");
    });
    addRow.setAttribute("data-k", key + "-addrow");
    add.appendChild(addRow);
    var addCol = ed.button("+ " + t("Add a column"), "", function () { addColumn(tb); ed.changed(); ed.redraw(key + "-h" + (tb.columns.length - 1)); });
    addCol.setAttribute("data-k", key + "-addcol");
    addCol.disabled = tb.columns.length >= MAX_COLUMNS;
    add.appendChild(addCol);
    if (tb.rows.length > limit) add.appendChild(ed.button(t("Show more rows") + " (" + (tb.rows.length - limit) + ")", "", function () { shown[tb.path] = limit + PAGE * 5; ed.redraw(key + "-r" + limit + "-c0"); }));
    node.appendChild(add);
    return node;
  }

  // ----- the panel --------------------------------------------------------------------------------------------
  function heading(name) { return el("h2", "de-head", name); }
  function panel(host, model, ed) {
    host.appendChild(ed.field({ label: t("Title"), value: model.title, key: "title", max: MAX_TEXT, onInput: function (v) { model.title = v; ed.changed("title"); } }));
    host.appendChild(ed.area({ label: t("Description"), value: model.description, key: "description", max: 400, rows: 2,
                               onInput: function (v) { model.description = v; ed.changed("description"); } }));
    if (live) host.appendChild(el("p", "ce-hint de-note", t("This dashboard reads live data (a connector or the database): here you change its layout, the live data stay as they are.")));
    if (model.tables.length) {
      host.appendChild(heading(t("Data")));
      host.appendChild(el("p", "ce-hint", t("Paste cells copied from a spreadsheet into a cell: they fill the table from there.")));
      model.tables.forEach(function (tb, ti) { host.appendChild(tableCard(ed, model, tb, ti)); });
    }
    var tables = el("div", "ce-add");
    tables.appendChild(ed.button("+ " + t("Add a data table"), "", function () { newTable(model); ed.changed(); ed.redraw("t" + (model.tables.length - 1) + "-r0-c0"); }));
    host.appendChild(tables);
    host.appendChild(heading(t("Charts")));
    if (!model.charts.length) host.appendChild(el("p", "ce-hint", t("Add at least one chart")));
    var charts = el("ol", "de-list"), filters = el("ol", "de-list"), later = 0;
    function fill() {                                   // also after a column is renamed: its lists show the new name
      charts.textContent = filters.textContent = "";
      model.charts.forEach(function (c, i) { charts.appendChild(chartCard(ed, model, c, i)); });
      model.filters.forEach(function (f, i) { filters.appendChild(filterRow(ed, model, f, i)); });
    }
    fill();
    lists = function () { cancelAnimationFrame(later); later = requestAnimationFrame(fill); };
    host.appendChild(charts);
    var adders = el("div", "ce-add"), add = ed.button("+ " + t("Add a chart"), model.charts.length ? "" : "ce-primary", function () { addChart(ed, model, "bar"); });
    add.setAttribute("data-k", "add-chart");
    add.disabled = model.charts.length >= MAX_CHARTS;
    adders.appendChild(add);
    var kpi = ed.button("+ " + t("Add a KPI"), "", function () { addChart(ed, model, "kpi"); });
    kpi.disabled = add.disabled;
    adders.appendChild(kpi);
    host.appendChild(adders);
    host.appendChild(heading(t("Filters")));
    host.appendChild(filters);
    var more = el("div", "ce-add"), addFilter = ed.button("+ " + t("Add a filter"), "", function () {
      model.filters.push({ type: "category", column: "", label: "" });
      ed.changed();
      ed.redraw("f" + (model.filters.length - 1) + "-column");
    });
    addFilter.setAttribute("data-k", "add-filter");
    addFilter.disabled = model.filters.length >= MAX_FILTERS;
    more.appendChild(addFilter);
    host.appendChild(more);
  }
  function check(model) {
    for (var ti = 0; ti < model.tables.length; ti++) {
      for (var ci = 0; ci < model.tables[ti].columns.length; ci++) {
        if (badColumn(model.tables[ti], ci)) return { key: "t" + ti + "-h" + ci, message: t("Each column needs its own name") };
      }
    }
    if (!model.charts.length) return { key: "add-chart", message: t("Add at least one chart") };
    for (var i = 0; i < model.charts.length; i++) {
      var found = problemOf(model, model.charts[i]);
      if (found) return { key: "c" + i + "-title", message: found };
    }
    return null;
  }

  // a click on a chart of the view opens its card in the panel
  document.querySelector("main.dashboard").addEventListener("click", function (event) {
    var fig = event.target.closest && event.target.closest("figure[data-chart]");
    if (!fig || !ed.isEditing() || event.target.closest("details")) return;
    var input = document.querySelector('[data-k="c' + fig.getAttribute("data-chart") + '-title"]');
    if (input) { input.focus(); input.scrollIntoView({ block: "nearest" }); }
  });
  var ed = E.mount({ name: "dashboard", model: start, view: [], live: true, files: files, draw: panel, update: update, check: check, saved: saved,
                     empty: !!given.fresh || (!start.charts.length && !start.tables.length),
                     opened: function () {
                       var cell = fresh && document.querySelector('[data-k="t0-r0-c0"]');      // a blank: its first cell
                       if (cell) { fresh = false; cell.focus(); cell.select(); }
                       Array.prototype.forEach.call(document.querySelectorAll("main.dashboard > .data-view"), function (node) { node.setAttribute("data-ce-hidden", ""); }); },
                     closed: function () { dataViews(ed.model); } });
})(window);
