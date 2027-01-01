// The mermaid kind: the diagram text (JSON island carlegid-source: {code, export}) drawn by the vendored Mermaid
// (securityLevel strict), light or dark as the page is, drawn again when the colour scheme changes. Zoom (the
// buttons, Ctrl+wheel, the keys + - 0), pan (drag, the wheel) and fit. The drawing keeps its natural size inside
// div.diagram-canvas, the one part that moves and scales; the first view (readable_view.js) shows it whole when its
// labels can be read so, else at its natural size capped to the width, from its first node; "Zoom to fit" (or 0) shows it
// whole. "SVG" and "PNG" download the PORTABLE drawing: drawn
// again in the light theme with plain SVG text labels (no foreignObject, which Inkscape and office programs do not
// draw), the same drawing as the server's svg export; the PNG on white, at twice the size. Where the frame's sandbox
// starts no download (applice_kit.js downloadable), the page says so. In export mode (the server's headless export)
// the serialized SVG is left, base64, in #carlegid-svg-out. Errors are shown in #carlegid-error and thrown again.
// The owner's source editor (mermaid_edit.js, loaded by edit_boot.js) draws through CarlEgidMermaid.draw(code): a
// promise of null when the code was drawn (the downloads then take it), else of Mermaid's error, the last good drawing
// kept; a drawing asked later replaces an earlier one still on its way (that one's promise gives false). refit(): the first view again (a new room).
(function () {
  "use strict";
  var Kit = window.CarlEgidKit;
  var island = document.getElementById("carlegid-source");
  var source = JSON.parse((island && island.textContent) || "{}");
  var out = document.getElementById("diagram");
  var box = document.getElementById("carlegid-error");
  var note = document.querySelector(".diagram-note");
  var level = document.querySelector(".zoom-level");
  var scheme = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var FONT = "system-ui, -apple-system, Segoe UI, Roboto, sans-serif", MIN_ZOOM = 0.2, MAX_ZOOM = 8, PNG_SCALE = 2;
  var count = 0, view = { x: 0, y: 0, z: 1 }, drag = null, canvas = null, natural = null, fitted = "first", latest = 0;
  var plain = Boolean(source["export"]);

  function dark() {
    var forced = document.documentElement.getAttribute("data-theme");
    if (plain || forced === "light") return false;
    return forced === "dark" || Boolean(scheme && scheme.matches);
  }
  function options(portable) {
    var text = portable || plain;
    return { startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true,
             theme: portable ? "default" : dark() ? "dark" : "default", htmlLabels: !text,
             flowchart: { htmlLabels: !text }, fontFamily: FONT };
  }

  function report(error) {
    box.textContent = "";
    var head = document.createElement("strong");
    head.textContent = "Diagram error";
    box.appendChild(head);
    box.appendChild(document.createTextNode("\n" + String((error && (error.message || error.str)) || error)));
    box.hidden = false;
    setTimeout(function () { throw error; });
  }

  function serialized() {
    var svg = out.querySelector("svg");
    return svg ? new XMLSerializer().serializeToString(svg) : "";
  }

  // the drawing's natural size (its viewBox, as Mermaid sizes it) and the size of most of its labels
  function measure(svg) {
    var parts = String((svg && svg.getAttribute("viewBox")) || "").split(/[\s,]+/).map(Number);
    var size = parts.length === 4 && parts[2] > 0 && parts[3] > 0 ? { w: parts[2], h: parts[3] } : null;
    if (!size && svg) { var rect = svg.getBoundingClientRect(); size = { w: rect.width || 800, h: rect.height || 600 }; }
    var labels = svg ? svg.querySelectorAll(".nodeLabel, .edgeLabel, .messageText, .actor, text") : [];
    var sizes = [];
    for (var i = 0; i < labels.length && i < 200; i++) {
      var words = (labels[i].textContent || "").trim().length;
      if (words) sizes.push({ size: parseFloat(getComputedStyle(labels[i]).fontSize) || 16, chars: words });
    }
    return { w: size ? size.w : 800, h: size ? size.h : 600, text: window.CarlEgidReadableView.mainText(sizes) || 16 };
  }

  // the centre of the first node Mermaid drew (a flowchart's start), in the drawing's natural px; null when none
  function start(svg) {
    var node = svg && svg.querySelector("g.node, g.actor, .task");
    if (!node) return null;
    var whole = svg.getBoundingClientRect(), part = node.getBoundingClientRect();
    if (!whole.width || !part.width) return null;
    var scale = natural.w / whole.width;
    return { x: (part.left + part.width / 2 - whole.left) * scale, y: (part.top + part.height / 2 - whole.top) * scale };
  }

  function render() {
    if (!window.mermaid) { report(new Error("Mermaid did not load (_vendor/mermaid.min.js missing)")); return; }
    draw(source.code || "").then(function (error) { if (error) report(error); });
  }
  function draw(code) {
    var token = latest += 1;
    window.mermaid.initialize(options(false));
    count += 1;
    return window.mermaid.render("carlegid-mermaid-" + count, code).then(function (result) {
      if (token !== latest) return false;
      source.code = code;
      out.textContent = "";
      canvas = document.createElement("div");
      canvas.className = "diagram-canvas";
      canvas.innerHTML = result.svg;
      out.appendChild(canvas);
      box.hidden = true;
      natural = measure(canvas.querySelector("svg"));
      canvas.style.width = natural.w + "px";
      canvas.style.height = natural.h + "px";
      natural.start = start(canvas.querySelector("svg"));
      if (fitted) fit(fitted === "whole"); else place();
      if (plain) {
        var done = document.createElement("div");
        done.id = "carlegid-svg-out";
        done.setAttribute("data-svg", btoa(unescape(encodeURIComponent(serialized()))));
        document.body.appendChild(done);
      }
      return null;
    }, function (error) { return token === latest ? error || new Error("Mermaid") : false; });
  }

  // ----- zoom, pan, fit ------------------------------------------------------------------------------------------
  function place() {
    if (canvas) canvas.style.transform = "translate(" + view.x + "px, " + view.y + "px) scale(" + view.z + ")";
    if (level) level.textContent = Math.round(view.z * 100) + "%";
  }
  function zoom(factor) {
    var z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, view.z * factor)), cx = out.clientWidth / 2, cy = out.clientHeight / 2;
    view.x = cx - (cx - view.x) * z / view.z;
    view.y = cy - (cy - view.y) * z / view.z;
    view.z = z;
    fitted = null;
    place();
  }
  // `whole` false: the first view (assets/readable_view.js), the labels readable; true: the whole drawing
  function fit(whole) {
    if (!natural) return;
    var made = window.CarlEgidReadableView.view({ x: 0, y: 0, w: natural.w, h: natural.h },
      { w: out.clientWidth || 800, h: out.clientHeight || 600 },
      { text: natural.text, pad: 8, min: MIN_ZOOM, max: 1, limit: MAX_ZOOM, whole: whole, anchor: natural.start });
    view = { x: made.x, y: made.y, z: made.z };
    view.y = Math.min(view.y, 8);                              // a drawing shorter than the area starts at its top
    fitted = whole ? "whole" : "first";
    place();
  }
  out.addEventListener("wheel", function (event) {
    event.preventDefault();
    if (event.ctrlKey || event.metaKey) { zoom(Math.exp(-event.deltaY * 0.0025)); return; }
    var unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? out.clientHeight : 1;
    view.x -= (event.shiftKey && !event.deltaX ? event.deltaY : event.deltaX) * unit;
    view.y -= (event.shiftKey && !event.deltaX ? 0 : event.deltaY) * unit;
    fitted = null;
    place();
  }, { passive: false });
  out.addEventListener("pointerdown", function (event) {
    if (event.button !== 0) return;
    drag = { sx: event.clientX, sy: event.clientY, x: view.x, y: view.y };
    out.classList.add("dragging");
    try { out.setPointerCapture(event.pointerId); } catch (error) { /* a synthetic pointer */ }
  });
  out.addEventListener("pointermove", function (event) {
    if (!drag) return;
    view.x = drag.x + event.clientX - drag.sx;
    view.y = drag.y + event.clientY - drag.sy;
    fitted = null;
    place();
  });
  function stop() { drag = null; out.classList.remove("dragging"); }
  out.addEventListener("pointerup", stop);
  out.addEventListener("pointercancel", stop);
  document.addEventListener("keydown", function (event) {
    var tag = event.target && event.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "+" || event.key === "=") zoom(1.25);
    else if (event.key === "-" || event.key === "_") zoom(0.8);
    else if (event.key === "0") fit(true);
  });

  // ----- downloads -----------------------------------------------------------------------------------------------
  // the portable drawing ({text, width, height}): Mermaid run again in the light theme with text labels
  function portable() {
    count += 1;
    window.mermaid.initialize(options(true));
    var drawn = window.mermaid.render("carlegid-mermaid-export-" + count, source.code || "");
    function back() { window.mermaid.initialize(options(false)); }
    return drawn.then(function (result) {
      back();
      var doc = new DOMParser().parseFromString(result.svg, "image/svg+xml"), svg = doc.documentElement;
      var parts = String(svg.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
      var width = parts.length === 4 && parts[2] > 0 ? parts[2] : 800, height = parts.length === 4 && parts[3] > 0 ? parts[3] : 600;
      svg.setAttribute("width", String(Math.ceil(width)));
      svg.setAttribute("height", String(Math.ceil(height)));
      svg.style.removeProperty("max-width");
      return { text: new XMLSerializer().serializeToString(doc), width: width, height: height };
    }, function (error) { back(); throw error; });
  }
  function onWhite(drawing) {
    return new Promise(function (resolve, reject) {
      var picture = new Image(), address = URL.createObjectURL(new Blob([drawing.text], { type: "image/svg+xml" }));
      picture.onload = function () {
        var canvas = document.createElement("canvas");
        canvas.width = Math.ceil(drawing.width * PNG_SCALE);
        canvas.height = Math.ceil(drawing.height * PNG_SCALE);
        var context = canvas.getContext("2d");
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(picture, 0, 0, canvas.width, canvas.height);
        URL.revokeObjectURL(address);
        canvas.toBlob(function (blob) { if (blob) resolve(blob); else reject(new Error("PNG")); }, "image/png");
      };
      picture.onerror = function () { URL.revokeObjectURL(address); reject(new Error("PNG")); };
      picture.src = address;
    });
  }
  function name(extension) { return (document.title || "diagram").replace(/[^\w\-]+/g, "_") + "." + extension; }
  function save(extension) {
    if (!Kit.downloadable()) { note.hidden = false; return; }
    portable().then(function (drawing) {
      if (extension === "svg") return Kit.download(name("svg"), new Blob([drawing.text], { type: "image/svg+xml" }));
      return onWhite(drawing).then(function (blob) { return Kit.download(name("png"), blob); });
    }).catch(report);
  }

  document.querySelector(".diagram-tools").addEventListener("click", function (event) {
    var button = event.target.closest("[data-action]");
    var action = button && button.getAttribute("data-action");
    if (action === "zoom-in") zoom(1.25);
    else if (action === "zoom-out") zoom(0.8);
    else if (action === "fit") fit(true);
    else if (action === "svg" || action === "png") save(action);
  });
  if (scheme && scheme.addEventListener && !plain) scheme.addEventListener("change", render);
  if (!plain) window.addEventListener("carlegid-theme", render);   // the interface's theme changed (bridge.py)
  window.addEventListener("resize", function () { if (fitted) fit(fitted === "whole"); });
  window.CarlEgidMermaid = {
    draw: function (code) { return window.mermaid ? draw(String(code)) : Promise.resolve(new Error("Mermaid did not load")); },
    refit: function () { if (fitted) fit(fitted === "whole"); }
  };
  render();
})();
