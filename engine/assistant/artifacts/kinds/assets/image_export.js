// A drawing saved as an image from the page (the concept map, the project map): the SVG text as a file, or painted
// on a canvas and saved as PNG. The SVG must name its colours (no CSS variable reaches an image) and set its width
// and height. Nothing is fetched: the picture is a data: address (img-src data: in the page's policy).
//   CarlEgidImage.svg(text)                          a Blob of the SVG
//   CarlEgidImage.png(text, width, height, options)  a Promise of a PNG Blob; options {scale (2), background}; the
//                                                    longest side is kept under MAX_SIDE pixels
//   CarlEgidImage.name(title, extension)            a file name from the page's title
(function (root) {
  "use strict";
  var MAX_SIDE = 8000;

  function svg(text) { return new Blob([text], { type: "image/svg+xml" }); }

  function png(text, width, height, options) {
    options = options || {};
    var scale = Math.max(0.1, Math.min(options.scale || 2, MAX_SIDE / Math.max(width, height, 1)));
    return new Promise(function (resolve, reject) {
      var picture = new Image();
      picture.onload = function () {
        var canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(width * scale));
        canvas.height = Math.max(1, Math.round(height * scale));
        var context = canvas.getContext("2d");
        if (options.background) {
          context.fillStyle = options.background;
          context.fillRect(0, 0, canvas.width, canvas.height);
        }
        context.drawImage(picture, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) { if (blob) resolve(blob); else reject(new Error("PNG")); }, "image/png");
      };
      picture.onerror = function () { reject(new Error("PNG")); };
      picture.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(text);
    });
  }

  function name(title, extension) {
    var base = String(title || "").trim().replace(/[^\w\-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 80);
    return (base || "image") + "." + extension;
  }

  root.CarlEgidImage = { svg: svg, png: png, name: name };
})(window);
