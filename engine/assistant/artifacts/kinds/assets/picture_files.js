// A picture the user adds to a whiteboard or a design (a file picked, pasted or dropped): its size, and where it is
// kept. The AppliCE's asset store first (window.carlegid.files.add, checked by runtime/files.py); where the page has
// none (outside CarlEgid, an older bridge) the picture rides in the source as a data: PNG / JPEG of at most MAX_SIDE
// px and MAX_BYTES. Only PNG, JPEG, GIF and WebP are taken (never an SVG, which could carry script).
//
//   CarlEgidPictures.TYPES               the accepted types (a RegExp on file.type)
//   CarlEgidPictures.read(file, t)       -> Promise<{src, width, height}>; rejected with a translated message
(function (root) {
  "use strict";
  var TYPES = /^image\/(png|jpeg|gif|webp)$/, MAX_SIDE = 1600, MAX_BYTES = 1.5 * 1024 * 1024;

  function measure(file, t) {
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file), image = new Image();
      image.onload = function () { URL.revokeObjectURL(url); resolve(image); };
      image.onerror = function () { URL.revokeObjectURL(url); reject(new Error(t("Not an image"))); };
      image.src = url;
    });
  }
  function carried(image, file, t) {
    var scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
    var paint = document.createElement("canvas");
    paint.width = Math.max(1, Math.round(image.naturalWidth * scale));
    paint.height = Math.max(1, Math.round(image.naturalHeight * scale));
    paint.getContext("2d").drawImage(image, 0, 0, paint.width, paint.height);
    var url = paint.toDataURL(file.type === "image/png" ? "image/png" : "image/jpeg", 0.86);
    if (url.length * 0.75 > MAX_BYTES) url = paint.toDataURL("image/jpeg", 0.75);
    if (url.length * 0.75 > MAX_BYTES) throw new Error(t("The image is too large (at most {size} MB)", { size: 1.5 }));
    return url;
  }
  function stored(file) {
    var g = root.carlegid;
    if (!(g && g.files && typeof g.files.add === "function")) return Promise.resolve("");
    return Promise.resolve(g.files.add(file)).then(function (made) { return made && made.url ? String(made.url) : ""; },
                                                   function () { return ""; });
  }
  function read(file, t) {
    if (!file || !TYPES.test(file.type)) return Promise.reject(new Error(t("Not an image")));
    return measure(file, t).then(function (image) {
      return stored(file).then(function (url) {
        return { src: url || carried(image, file, t), width: image.naturalWidth || 1, height: image.naturalHeight || 1 };
      });
    });
  }

  root.CarlEgidPictures = { TYPES: TYPES, read: read };
})(window);
