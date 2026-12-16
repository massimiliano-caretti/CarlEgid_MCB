// The project map saved as an image (kinds/projectmap.py; after projectmap.js and image_export.js): the diagram as it
// is drawn (the open folders open, the folded ones folded, the selection lit), whole, not only the part in view, as
// SVG or PNG in the theme on screen. The drawing's colours come from CSS variables, which an image cannot read: each
// shape's computed fill, stroke, widths and type are written on a copy, colours as plain rgb().
(function () {
  "use strict";
  var kit = window.CarlEgidKit, Pic = window.CarlEgidImage;
  var shell = document.querySelector(".pm"), menu = shell && shell.querySelector(".pm-export");
  var svg = shell && shell.querySelector(".pm-svg");
  if (!kit || !Pic || !menu || !svg) return;
  var MARGIN = 24, PROPS = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "opacity",
    "fill-opacity", "stroke-opacity", "font-size", "font-weight", "font-family", "text-anchor", "dominant-baseline"];
  var paint = document.createElement("canvas").getContext("2d", { willReadFrequently: true }), colours = {};

  function rgb(value) {                                  // any CSS colour as rgb() / rgba(), through one pixel
    if (!value || value === "none" || value.indexOf("url(") === 0) return value;
    if (colours[value]) return colours[value];
    paint.clearRect(0, 0, 1, 1);
    paint.fillStyle = "#000";
    paint.fillStyle = value;
    paint.fillRect(0, 0, 1, 1);
    var px = paint.getImageData(0, 0, 1, 1).data;
    colours[value] = px[3] === 255 ? "rgb(" + px[0] + "," + px[1] + "," + px[2] + ")"
      : "rgba(" + px[0] + "," + px[1] + "," + px[2] + "," + (px[3] / 255).toFixed(3) + ")";
    return colours[value];
  }
  function picture() {
    var view = svg.querySelector(".pm-view");
    if (!view) return null;
    var box = view.getBBox(), copy = svg.cloneNode(true);
    var from = [svg].concat(Array.prototype.slice.call(svg.querySelectorAll("*")));
    var to = [copy].concat(Array.prototype.slice.call(copy.querySelectorAll("*")));
    from.forEach(function (node, index) {
      var style = getComputedStyle(node), target = to[index];
      if (style.display === "none") { target.setAttribute("display", "none"); return; }
      PROPS.forEach(function (name) {
        var value = style.getPropertyValue(name);
        if (!value) return;
        target.setAttribute(name, name === "fill" || name === "stroke" ? rgb(value) : value);
      });
      target.removeAttribute("class");
      target.removeAttribute("style");                     // the view's pan and zoom: the copy shows the whole map
      target.removeAttribute("tabindex");
    });
    var width = Math.ceil(box.width + 2 * MARGIN), height = Math.ceil(box.height + 2 * MARGIN);
    var x = Math.floor(box.x - MARGIN), y = Math.floor(box.y - MARGIN);
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("viewBox", [x, y, width, height].join(" "));
    copy.setAttribute("width", String(width));
    copy.setAttribute("height", String(height));
    copy.removeAttribute("role");
    var background = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    [["x", x], ["y", y], ["width", width], ["height", height], ["fill", rgb(getComputedStyle(document.body).backgroundColor)]]
      .forEach(function (pair) { background.setAttribute(pair[0], String(pair[1])); });
    copy.insertBefore(background, copy.firstChild);
    var title = document.createElementNS("http://www.w3.org/2000/svg", "title");
    title.textContent = (shell.querySelector("h1") || {}).textContent || "";
    copy.insertBefore(title, copy.firstChild);
    return { text: new XMLSerializer().serializeToString(copy), width: width, height: height };
  }
  function save(kind) {
    var note = shell.querySelector(".pm-live");
    if (!kit.downloadable()) {
      if (note) note.textContent = kit.t("Download is not available in this preview: open the AppliCE on its own page");
      var visible = shell.querySelector(".pm-status");
      if (visible) visible.textContent = kit.t("Download is not available in this preview: open the AppliCE on its own page");
      return;
    }
    var drawn = picture(), title = (shell.querySelector("h1") || {}).textContent || "project_map";
    if (!drawn) return;
    if (kind === "svg") { kit.download(Pic.name(title, "svg"), Pic.svg(drawn.text)); return; }
    Pic.png(drawn.text, drawn.width, drawn.height, { scale: 2 }).then(function (blob) {
      kit.download(Pic.name(title, "png"), blob);
    }, function () { if (note) note.textContent = kit.t("The image could not be made"); });
  }
  menu.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-export]");
    if (!button) return;
    menu.open = false;
    save(button.dataset.export);
  });
  document.addEventListener("click", function (event) { if (menu.open && !menu.contains(event.target)) menu.open = false; });
  window.CarlEgidProjectPicture = picture;
})();
