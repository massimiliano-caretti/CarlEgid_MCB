// The mermaid kind: the diagram text (JSON island carlegid-source: {code, export}) drawn by the vendored Mermaid
// (securityLevel strict), light or dark as the page is, drawn again when the colour scheme changes. "SVG" downloads
// the drawing. In export mode (the server's headless export), labels are plain SVG text and the serialized SVG is
// left, base64, in #carlegid-svg-out. Errors are shown in #carlegid-error and thrown again for the error handler.
(function () {
  "use strict";
  var island = document.getElementById("carlegid-source");
  var source = JSON.parse((island && island.textContent) || "{}");
  var out = document.getElementById("diagram");
  var box = document.getElementById("carlegid-error");
  var save = document.querySelector("[data-action=svg]");
  var scheme = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var count = 0;

  function dark() {
    var forced = document.documentElement.getAttribute("data-theme");
    if (source["export"] || forced === "light") return false;
    return forced === "dark" || Boolean(scheme && scheme.matches);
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

  function render() {
    if (!window.mermaid) { report(new Error("Mermaid did not load (_vendor/mermaid.min.js missing)")); return; }
    var plain = Boolean(source["export"]);
    window.mermaid.initialize({
      startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true,
      theme: dark() ? "dark" : "default", htmlLabels: !plain, flowchart: { htmlLabels: !plain }, fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    });
    count += 1;
    window.mermaid.render("carlegid-mermaid-" + count, source.code || "").then(function (result) {
      out.innerHTML = result.svg;
      box.hidden = true;
      if (plain) {
        var done = document.createElement("div");
        done.id = "carlegid-svg-out";
        done.setAttribute("data-svg", btoa(unescape(encodeURIComponent(serialized()))));
        document.body.appendChild(done);
      }
    }, report);
  }

  if (save) {
    save.addEventListener("click", function () {
      var text = serialized();
      if (!text) return;
      var link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([text], { type: "image/svg+xml" }));
      link.download = (document.title || "diagram").replace(/[^\w\-]+/g, "_") + ".svg";
      document.body.appendChild(link);
      link.click();
      setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
    });
  }
  if (scheme && scheme.addEventListener && !source["export"]) scheme.addEventListener("change", render);
  if (!source["export"]) window.addEventListener("carlegid-theme", render);   // the interface's theme changed (bridge.py)
  render();
})();
