// The boot of the in-page editor (kinds/edit_kit.py): a reader's page carries only this. Once the page has loaded,
// it asks who is looking; for the owner or an editor (or a page opened alone, without the runtime bridge) it loads the
// version's data and the editor (the #ce-edit marker names both files). Nothing else happens for a reader.
(function (root) {
  "use strict";
  var spot = document.getElementById("ce-edit");
  if (!spot) return;
  var g = root.carlegid;
  function add(src) {
    return new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = src;
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }
  function allowed() {
    if (!g) return Promise.resolve(true);
    if (typeof g.capabilities !== "function" || typeof g.publish !== "function") return Promise.resolve(false);
    return Promise.resolve(g.capabilities()).then(function (info) {
      return !!info && (info.role === "owner" || info.role === "editor" || !!(info.viewer && info.viewer.is_owner));
    }, function () { return false; });
  }
  function start() {
    allowed().then(function (yes) {
      if (!yes) return;
      add(spot.getAttribute("data-data")).then(function () { return add(spot.getAttribute("data-code")); })
        .catch(function () { /* a page without its editor files (an export): it stays as it is */ });
    });
  }
  if (document.readyState === "complete") setTimeout(start, 0);
  else root.addEventListener("load", function () { setTimeout(start, 0); });
})(window);
