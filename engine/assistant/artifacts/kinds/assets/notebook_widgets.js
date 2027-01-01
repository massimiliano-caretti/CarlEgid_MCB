// The notebook kind (CodiCEBook), widgets (interface.notebook_widgets, off by default): the ipywidgets of the owner's
// machine kernel drawn by this page (notebook_widget_controls.js) and kept in step with the kernel over the Jupyter
// comms, carried by carlegid.kernel (comm events in, kernel.comm out; the engine checks every message:
// engine/tools/code/notebook_comms.py, runtime/kernel_widgets.py).
//
//   CodiCEBookWidgets.view(spec, data)   the view of a widget-view output (notebook_render.js), null when it is not
//                                        known here (the output then says it needs a running kernel, as before)
//   CodiCEBookWidgets.html(text)         an R htmlwidget (a self-contained HTML output) in a closed frame, or what is
//                                        missing; null for any other HTML (its scripts are never run)
//   the models   opened by the kernel this visit (live), given back by the engine when the page comes back to a
//                running kernel (its resync), or as saved in the notebook (metadata.widgets, Jupyter's own format):
//                those are drawn disabled and said to be saved, until the cell runs again
//   saving       the models the notebook's outputs show, written into metadata.widgets as Jupyter writes them (the
//                file stays portable), by whoever may edit it, with the next save; a moved slider alone saves nothing
// A widget whose JavaScript this page does not have (plotly's FigureWidget, ipyleaflet, bqplot...) names its library
// and says it cannot be shown: never an empty rectangle. Nothing runs on open; a control sends only when used.
(function (root) {
  "use strict";
  var nb = root.CodiCEBook, R = root.CodiCEBookRender, C = root.CodiCEBookControls, kit = root.CarlEgidKit;
  if (!nb || !R || !C || !kit) return;
  var t = kit.t, doc = nb.model;
  var g = root.carlegid && root.carlegid.kernel && typeof root.carlegid.kernel.comm === "function" ? root.carlegid : null;
  var VIEW = "application/vnd.jupyter.widget-view+json", STATE = "application/vnd.jupyter.widget-state+json";
  var REF = /^IPY_MODEL_(.+)$/, CORE = /^@jupyter-widgets\/(controls|base|output)$/;
  var SEND_MS = 50, SAVE_MS = 600, MAX_LOG = 50, MAX_EARLY = 2000;
  var LAYOUT = ["width", "height", "min_width", "max_width", "min_height", "max_height", "margin", "padding", "border",
                "flex", "flex_flow", "justify_content", "align_items", "align_content", "overflow", "order",
                "grid_template_columns", "grid_template_rows", "grid_gap", "visibility"];
  var on = null, models = {}, cache = {}, early = [], saveTimer = 0, toldAt = 0;

  function el(tag, cls, text) { return R.el(tag, cls, text); }
  function refOf(value) { var found = REF.exec(String(value || "")); return found ? found[1] : ""; }
  function report(error) {
    if (Date.now() - toldAt < 4000) return;
    toldAt = Date.now();
    nb.toast(error && error.message ? error.message : String(error || ""));
  }

  // ----- the models ---------------------------------------------------------------------------------------------
  function make(id, state, buffers, live) {
    var found = models[id] || { id: id, state: {}, buffers: {}, log: [], pending: null, timer: 0, wasLive: false };
    found.state = Object.assign({}, state || {});
    found.view = String(found.state._view_name || "");
    found.buffers = Object.assign({}, buffers || {});
    found.live = !!live;
    found.wasLive = found.wasLive || !!live;
    found.closed = false;
    models[id] = found;
    return found;
  }
  function buffersOf(paths, data) {
    var found = {};
    (Array.isArray(paths) ? paths : []).forEach(function (path, at) { if (data && data[at] !== undefined) found[JSON.stringify(path)] = String(data[at]); });
    return found;
  }
  function live(m) { return !!(on && g && m.live && !m.closed); }
  function styleOf(m) { var style = models[refOf(m.state.style)]; return style ? style.state : {}; }

  function adopt(saved, alive) {           // {state: {id: {state, buffers}}}: Jupyter's saved format, or the engine's
    var state = saved && typeof saved === "object" ? saved.state || {} : {};
    Object.keys(state).forEach(function (id) {
      var entry = state[id] || {};
      if (models[id] && models[id].live && !alive) return;
      var buffers = {};
      (entry.buffers || []).forEach(function (part) { if (part && Array.isArray(part.path)) buffers[JSON.stringify(part.path)] = String(part.data || ""); });
      make(id, entry.state, buffers, alive);
    });
    return Object.keys(state).length > 0;
  }
  function stored() {
    try { return ((JSON.parse(doc.head + doc.tail).metadata || {}).widgets || {})[STATE] || null; } catch (error) { return null; }
  }

  // ----- the views: kept per model and moved back in when a cell is drawn again ----------------------------------------
  function viewOf(id) {
    var m = models[id];
    if (!m) return null;
    var list = cache[id] = cache[id] || [];
    for (var i = 0; i < list.length; i++) if (!list[i].wrap.isConnected) { list[i].update(); return list[i].wrap; }
    var made = create(m);
    list.push(made);
    made.update();
    return made.wrap;
  }

  function create(m) {
    var wrap = el("div", "nb-w-view"), note = el("p", "nb-w-note"), log = el("div", "nb-w-log"), drawn = null;
    wrap.setAttribute("data-model", m.id);
    if (C.known(m.view)) {
      drawn = C.draw({ model: m, get state() { return m.state; }, live: function () { return live(m); },
                       set: function (patch, now) { set(m, patch, now); }, custom: function (content) { custom(m, content); },
                       child: function (ref) { var id = refOf(ref); return id ? viewOf(id) || missingChild() : null; },
                       style: function () { return styleOf(m); },
                       buffer: function (path) { return m.buffers[JSON.stringify(path)] || ""; } });
      wrap.appendChild(drawn.node);
    } else wrap.appendChild(unknown(m));
    wrap.appendChild(log);
    wrap.appendChild(note);
    function update() {
      if (drawn) { drawn.update(); layout(drawn.node, m); }
      wrap.hidden = !!m.closed;
      wrap.classList.toggle("is-stored", !live(m));
      note.hidden = live(m) || !drawn;
      note.textContent = m.wasLive ? t("The kernel stopped: run the cell again to use this control")
        : t("Saved state of this widget: run its cell to use it");
      log.hidden = !m.log.length;
      if (m.log.length && log.getAttribute("data-count") !== String(m.log.length)) {
        log.textContent = "";
        R.outputs({ outputs: m.log }).forEach(function (item) { log.appendChild(item); });
        log.setAttribute("data-count", String(m.log.length));
      }
    }
    return { wrap: wrap, update: update };
  }

  function unknown(m) {
    var library = String(m.state._view_module || m.state._model_module || "?");
    var name = String(m.state._model_name || m.state._view_name || "?");
    return el("p", "nb-w nb-w-unknown", CORE.test(library) ? t("CodiCEBook does not draw this control yet: {model}", { model: name })
      : t("This widget needs the JavaScript of {library} ({model}), which CodiCEBook does not include: it cannot be shown here",
          { library: library, model: name }));
  }
  function missingChild() { return el("p", "nb-w nb-w-unknown", t("Not shown: it needs a running kernel")); }

  function layout(node, m) {
    var found = models[refOf(m.state.layout)], values = found ? found.state : {};
    LAYOUT.forEach(function (name) {
      var value = values[name], key = name.replace(/_(\w)/g, function (all, c) { return c.toUpperCase(); });
      if (key === "gridGap") key = "gap";
      node.style[key] = typeof value === "string" ? value : "";
    });
    node.style.display = values.display === "none" ? "none" : "";
  }

  function refresh(m) {
    (cache[m.id] || []).forEach(function (made) { made.update(); });
    if (m.view === "LayoutView" || m.view === "StyleView" || /Style|Layout/.test(String(m.state._model_name || ""))) {
      Object.keys(models).forEach(function (id) {
        var other = models[id];
        if (other !== m && (refOf(other.state.layout) === m.id || refOf(other.state.style) === m.id)) (cache[id] || []).forEach(function (made) { made.update(); });
      });
    }
  }

  // ----- to the kernel: a control's change (throttled) and a button's click ----------------------------------------
  function set(m, patch, now) {
    Object.assign(m.state, patch);
    refresh(m);
    schedule();
    if (!live(m)) return;
    m.pending = Object.assign(m.pending || {}, patch);
    if (m.timer && !now) return;
    clearTimeout(m.timer);
    flush(m);
    (function rearm() {
      m.timer = setTimeout(function () { m.timer = 0; if (m.pending) { flush(m); rearm(); } }, SEND_MS);
    })();
  }
  function flush(m) {
    var patch = m.pending;
    m.pending = null;
    g.kernel.comm(m.id, { method: "update", state: patch, buffer_paths: [] }).catch(report);
  }
  function custom(m, content) {
    if (live(m)) g.kernel.comm(m.id, { method: "custom", content: content }).catch(report);
  }

  // ----- from the kernel ------------------------------------------------------------------------------------------
  function apply(event) {
    if ((event.backend || "machine") !== "machine") return;
    if (on === null) { if (early.length < MAX_EARLY) early.push(event); return; }
    if (!on) return;
    var kind = event.kind;
    if (kind === "comm") comm(event);
    else if (kind === "comm_output") {
      var m = models[event.comm];
      if (!m) return;
      m.log.push(event.output || {});
      m.log.splice(0, Math.max(0, m.log.length - MAX_LOG));
      refresh(m);
    } else if (kind === "resync" && event.widgets) { adopt(event.widgets, true); redraw(); schedule(); }
    else if (kind === "closed" || kind === "lost") {
      Object.keys(models).forEach(function (id) { if (models[id].live) { models[id].live = false; refresh(models[id]); } });
    }
  }

  function comm(event) {
    var data = event.data || {}, m = models[event.comm];
    if (event.op === "open" && event.target === "jupyter.widget") {
      m = make(event.comm, data.state, buffersOf(data.buffer_paths, event.buffers), true);
      refresh(m);
    } else if (event.op === "msg" && m && (data.method === "update" || data.method === "echo_update")) {
      Object.assign(m.state, data.state || {});
      Object.assign(m.buffers, buffersOf(data.buffer_paths, event.buffers));
      refresh(m);
    } else if (event.op === "close" && m) {
      m.closed = true;
      m.live = false;
      refresh(m);
    } else if (event.op === "too_large") report(new Error(t("A widget's message was too large to reach this page")));
    else return;
    schedule();
  }

  // the cells showing a widget drawn again (after the saved models, or the engine's, arrived), or an htmlwidget
  var HTML_WIDGET = /class=["'][^"']*html-widget|htmlwidget/i;
  function shows(output) {
    var data = output && output.data;
    return !!data && (!!data[VIEW] || (data["text/html"] !== undefined && HTML_WIDGET.test(R.joined(data["text/html"]))));
  }
  function redraw() {
    for (var i = 0; i < doc.cells.length; i++) if (((doc.cell(i) || {}).outputs || []).some(shows)) nb.refresh(i);
  }

  // ----- saving: the models the outputs show, as Jupyter writes them ----------------------------------------------------
  function schedule() { clearTimeout(saveTimer); saveTimer = setTimeout(write, SAVE_MS); }
  function collect(value, into) {
    if (typeof value === "string") { var id = refOf(value); if (id) into.push(id); return; }
    if (!value || typeof value !== "object") return;
    if (value[VIEW] && value[VIEW].model_id) into.push(String(value[VIEW].model_id));
    Object.keys(value).forEach(function (key) { collect(value[key], into); });
  }
  function write() {
    clearTimeout(saveTimer);
    if (!on || !nb.editable) return;
    var queue = [], seen = {}, state = {};
    for (var i = 0; i < doc.cells.length; i++) if (doc.type(i) === "code") collect((doc.cell(i) || {}).outputs || [], queue);
    while (queue.length) {
      var id = queue.shift(), m = models[id];
      if (seen[id] || !m || m.closed) continue;
      seen[id] = true;
      var entry = { model_name: m.state._model_name, model_module: m.state._model_module || "",
                    model_module_version: m.state._model_module_version || "", state: JSON.parse(JSON.stringify(m.state)) };
      var paths = Object.keys(m.buffers);
      if (paths.length) entry.buffers = paths.map(function (path) { return { path: JSON.parse(path), data: m.buffers[path], encoding: "base64" }; });
      state[id] = entry;
      collect(m.state, queue);
    }
    var widgets = null;
    try { widgets = Object.assign({}, (JSON.parse(doc.head + doc.tail).metadata || {}).widgets || {}); } catch (error) { return; }
    if (Object.keys(state).length) widgets[STATE] = { version_major: 2, version_minor: 0, state: state };
    else delete widgets[STATE];
    doc.setNotebookMeta("widgets", Object.keys(widgets).length ? widgets : undefined);
  }

  // ----- R's htmlwidgets: a self-contained HTML output in a closed frame ----------------------------------------------
  function decoded(uri) {
    var found = /^data:[^;,]*(;charset=[^;,]*)?(;base64)?,(.*)$/i.exec(uri);
    if (!found) return null;
    try {
      if (!found[2]) return decodeURIComponent(found[3]);
      var bytes = Uint8Array.from(atob(found[3]), function (c) { return c.charCodeAt(0); });
      return new TextDecoder("utf-8").decode(bytes);
    } catch (error) { return null; }
  }
  function html(text) {
    if (!on || !HTML_WIDGET.test(text)) return null;
    var missing = [];
    var page = text.replace(/<script\b([^>]*)\bsrc=["']([^"']+)["']([^>]*)>\s*<\/script>/gi, function (all, before, src) {
      var body = /^data:/i.test(src) ? decoded(src) : null;
      if (body === null) { missing.push(src.slice(0, 80)); return ""; }
      return "<script>" + body.replace(/<\/script/gi, "<\\/script") + "<\/script>";
    }).replace(/<link\b[^>]*\bhref=["'](data:[^"']+)["'][^>]*>/gi, function (all, href) {
      var css = decoded(href);
      return css === null ? "" : "<style>" + css.replace(/<\/style/gi, "<\\/style") + "<\/style>";
    });
    if (missing.length) {
      return el("p", "nb-note", t("This HTML widget needs JavaScript that is not inside the output ({sources}): a CodiCEBook page loads nothing from the network, so it cannot be shown here",
        { sources: missing.slice(0, 3).join(", ") }));
    }
    var box = el("div", "nb-htmlwidget"), frame = document.createElement("iframe");
    frame.setAttribute("sandbox", "allow-scripts");                     // an opaque origin: never this page, never the bridge
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.title = t("HTML widget");
    frame.srcdoc = page;
    box.appendChild(frame);
    box.appendChild(el("p", "nb-note", t("An HTML widget of this output, drawn in a closed frame: its scripts reach neither this page nor the network. A drawn value is not a measurement.")));
    return box;
  }

  // ----- start: only with the switch on (the engine's state) --------------------------------------------------------
  root.CodiCEBookWidgets = {
    view: function (spec, data) {
      if (!on || !spec || !spec.model_id || !models[String(spec.model_id)]) return null;
      var node = viewOf(String(spec.model_id)), holder = el("div", "nb-w-top");
      holder.appendChild(node);
      var m = models[String(spec.model_id)];
      if (!C.known(m.view) && data && data["text/plain"] !== undefined) holder.appendChild(R.textBlock(R.joined(data["text/plain"]), "nb-text"));
      return holder;
    },
    html: html,
    models: models,
    write: write
  };

  if (g) g.kernel.on(apply);
  nb.on("changed", function (info) { if (info && info.ran) write(); });
  nb.on("state", function (state) {
    if (on !== null) return;
    on = !!(state && state.widgets);
    var waiting = early.splice(0);
    if (!on) return;
    adopt(stored(), false);
    waiting.forEach(apply);
    redraw();
    var bar = document.querySelector(".nb-run-bar");
    if (state.widgets_reason && bar) bar.appendChild(el("span", "nb-run-why nb-w-missing", state.widgets_reason));
  });
})(window);
