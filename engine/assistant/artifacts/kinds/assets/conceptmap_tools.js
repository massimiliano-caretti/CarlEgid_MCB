// The concept map's tools for every viewer (kinds/conceptmap.py; after assets/conceptmap.js and image_export.js):
// find an idea (the search box, Ctrl+F: the matches are marked, their folded branches open, Enter / Shift+Enter go
// to the next / previous one and bring it to the middle, Escape clears) and save the whole map as an image (SVG or
// PNG: every idea, branches open, in the layout on screen, the light theme's colours written out) or as text (a
// Markdown outline, plain text with tabs).
(function () {
  "use strict";
  var kit = window.CarlEgidKit, map = window.CarlEgidMap, Pic = window.CarlEgidImage;
  if (!kit || !map) return;
  var shell = map.shell, data = map.data, layoutOf = window.CarlEgidMapLayout.layout;
  var box = shell.querySelector(".cm-find"), counter = shell.querySelector(".cm-find-count");
  var status = shell.querySelector(".cm-status"), menu = shell.querySelector(".cm-export");
  var query = "", hits = [], at = -1;

  // ----- find -------------------------------------------------------------------------------------------------
  function folded(text) {
    return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }
  function matching() {
    var found = [];
    if (!query) return found;
    (function walk(node, id) {
      if (folded(node.text).indexOf(query) >= 0) found.push(id);
      node.children.forEach(function (child, index) { walk(child, id + "." + index); });
    })(data.root, "0");
    return found;
  }
  function mark() {
    var set = {};
    hits.forEach(function (id) { set[id] = true; });
    shell.querySelectorAll(".cm-n").forEach(function (node) {
      node.classList.toggle("cm-hit", !!set[node.dataset.id]);
      node.classList.toggle("cm-hit-now", hits[at] === node.dataset.id);
    });
    if (!counter) return;
    counter.textContent = !query ? "" : hits.length ? kit.t("{i} of {n}", { i: at + 1, n: hits.length }) : kit.t("No idea matches");
  }
  function open(ids) {                                    // the folded branches holding the matches, opened
    var closed = map.folded(), changed = false;
    ids.forEach(function (id) {
      var parts = id.split(".");
      for (var end = 1; end < parts.length; end++) {
        var above = parts.slice(0, end).join(".");
        if (closed[above]) { delete closed[above]; changed = true; }
      }
    });
    if (changed) map.draw();
  }
  function go(step) {
    if (!hits.length) { mark(); return; }
    at = (at + step + hits.length) % hits.length;
    open([hits[at]]);
    map.setActive(hits[at]);
    map.centre(hits[at]);
    mark();
    kit.say(map.live, map.source(hits[at]).text + " · " + kit.t("{i} of {n}", { i: at + 1, n: hits.length }));
  }
  function search(text) {
    query = folded(text).trim();
    hits = matching();
    at = -1;
    open(hits);
    if (hits.length) go(1); else mark();
  }
  map.after(function () {                                // ids change after an edit: the marks follow the text
    if (!query) return;
    var current = hits[at];
    hits = matching();
    at = Math.min(Math.max(0, hits.indexOf(current)), hits.length - 1);
    mark();
  });
  if (box) {
    box.placeholder = kit.t("Find an idea");
    box.addEventListener("input", function () { search(box.value); });
    box.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { event.preventDefault(); go(event.shiftKey ? -1 : 1); }
      else if (event.key === "Escape") {
        event.preventDefault();
        box.value = "";
        search("");
        map.stage.focus({ preventScroll: true });
      }
    });
    document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === "f" || event.key === "F")) {
        event.preventDefault();
        box.focus();
        box.select();
      }
    });
  }

  // ----- the map as an image ----------------------------------------------------------------------------------
  function esc(text) {
    return String(text).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[c]; });
  }
  function mix(colour, base, share) {
    var a = [1, 3, 5].map(function (i) { return parseInt(colour.slice(i, i + 2), 16); });
    var b = [1, 3, 5].map(function (i) { return parseInt(base.slice(i, i + 2), 16); });
    return "#" + a.map(function (x, i) {
      var v = Math.round(x * share + b[i] * (1 - share));
      return (v < 16 ? "0" : "") + v.toString(16);
    }).join("");
  }
  // the whole map as SVG text, colours written out (kinds/conceptmap.py svg(written=True) draws the same)
  function drawing() {
    var light = data.light || {}, placed = layoutOf(data.root, map.mode(), {}), tint = map.tints();
    var x = placed.box[0], y = placed.box[1], w = placed.box[2], h = placed.box[3];
    function colour(index) { return light["s" + (index % 8 + 1)] || "#2a78d6"; }
    var edges = placed.edges.map(function (edge) {
      var width = edge.depth === 1 ? 3.2 : edge.depth === 2 ? 2.2 : 1.5;
      return '<path d="' + edge.d + '" fill="none" stroke="' + colour(edge.to in tint ? tint[edge.to] : edge.branch)
        + '" stroke-opacity="0.6" stroke-width="' + width + '" stroke-linecap="round"/>';
    }).join("");
    var nodes = placed.nodes.map(function (item) {
      var top = item.depth === 0, lineH = top ? 24 : 19, c = colour(item.id in tint ? tint[item.id] : item.branch);
      var fill = top ? light.ink : mix(c, light.surface, item.depth === 1 ? 0.24 : 0.1);
      var stroke = top ? light.ink : c, ink = top ? light.bg : light.ink;
      var first = -item.h / 2 + (item.h - item.lines.length * lineH) / 2;
      var spans = item.lines.map(function (line, index) {
        return '<tspan x="0" y="' + (first + (index + 0.5) * lineH).toFixed(1) + '">' + esc(line) + "</tspan>";
      }).join("");
      var radius = Math.min(item.h / 2, item.depth ? 14 : 22);
      return '<g transform="translate(' + item.x + " " + item.y + ')"><rect x="' + (-item.w / 2).toFixed(1) + '" y="'
        + (-item.h / 2).toFixed(1) + '" width="' + item.w + '" height="' + item.h + '" rx="' + radius.toFixed(1)
        + '" fill="' + fill + '" stroke="' + stroke + '" stroke-width="' + (item.depth < 2 ? 2 : 1.5) + '"/>'
        + '<text text-anchor="middle" dominant-baseline="central" fill="' + ink + '" font-size="' + item.font
        + '" font-weight="' + (item.depth === 0 ? 700 : item.depth === 1 ? 600 : 400) + '">' + spans + "</text></g>";
    }).join("");
    var text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="' + [x, y, w, h].join(" ") + '" width="' + w
      + '" height="' + h + '" font-family="system-ui, -apple-system, Segoe UI, Roboto, Noto Sans, sans-serif">'
      + "<title>" + esc(data.title || data.root.text) + '</title><rect x="' + x + '" y="' + y + '" width="' + w
      + '" height="' + h + '" fill="' + light.bg + '"/><g>' + edges + "</g><g>" + nodes + "</g></svg>";
    return { text: text, width: w, height: h };
  }
  function tell(text) { if (status) status.textContent = text; }
  // the whole map as text, every branch open: a Markdown outline (the root a heading, each idea a "- " line two
  // spaces deeper than its parent: a notes app or a mind-mapping program opens it as the same tree) or plain text
  // (one idea a line, a tab deeper than its parent)
  function outline(kind) {
    var lines = [];
    function line(text) { return String(text || "").replace(/\s+/g, " ").trim(); }
    (function walk(node, depth) {
      node.children.forEach(function (child) {
        lines.push(kind === "md" ? new Array(depth + 1).join("  ") + "- " + line(child.text)
                                 : new Array(depth + 2).join("\t") + line(child.text));
        walk(child, depth + 1);
      });
    })(data.root, 0);
    lines.unshift(kind === "md" ? "# " + line(data.root.text) + (lines.length ? "\n" : "") : line(data.root.text));
    return new Blob([lines.join("\n") + "\n"], { type: (kind === "md" ? "text/markdown" : "text/plain") + ";charset=utf-8" });
  }
  function save(kind) {
    if (!kit.downloadable()) { tell(kit.t("Download is not available in this preview: open the AppliCE on its own page")); return; }
    var title = data.title || data.root.text || "concept_map";
    if (kind === "md" || kind === "txt") { kit.download(Pic.name(title, kind), outline(kind)); return; }
    var picture = drawing();
    if (kind === "svg") { kit.download(Pic.name(title, "svg"), Pic.svg(picture.text)); return; }
    Pic.png(picture.text, picture.width, picture.height, { scale: 2 }).then(function (blob) {
      kit.download(Pic.name(title, "png"), blob);
    }, function () { tell(kit.t("The image could not be made")); });
  }
  if (menu) {
    menu.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("[data-export]");
      if (!button) return;
      menu.open = false;
      save(button.dataset.export);
    });
    document.addEventListener("click", function (event) { if (menu.open && !menu.contains(event.target)) menu.open = false; });
  }
  map.picture = drawing;

  // ----- the editor, for the owner and an editor only ---------------------------------------------------------
  // its code is a file of the version (#cm-edit-code's data-code, the kind's shared files: kind_code.py) or, in an
  // export, text in the page; it is loaded and run only for them: a reader's page fetches and parses none of it
  var g = window.carlegid, code = document.getElementById("cm-edit-code");
  if (!code || !g || typeof g.publish !== "function" || typeof g.capabilities !== "function") return;
  Promise.resolve(g.capabilities()).then(function (info) {
    if (!info || !(info.role === "owner" || info.role === "editor" || (info.viewer && info.viewer.is_owner))) return;
    var script = document.createElement("script"), src = code.getAttribute("data-code");
    if (src) script.src = src;
    else script.textContent = code.textContent;
    document.body.appendChild(script);
  }).catch(function () { return null; });
})();
