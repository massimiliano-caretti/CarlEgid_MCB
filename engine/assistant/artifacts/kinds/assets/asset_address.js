// The files of the AppliCE's asset store (pictures, audio) as this page opens them. A source names a file by its plain
// address, /a/<id>/_assets/<asset>; the artifacts origin opens one only under the page's own address, which carries the
// key (/a/<id>/@<key>/). The key expires: it is put in when a file is shown, and taken out of whatever is saved.
//   CarlEgidAssets.own(id)          the address of the page's file `id`
//   CarlEgidAssets.shown(address)   a plain address of this page's files as it opens here; any other as it is
//   CarlEgidAssets.stored(address)  the plain address again, for a source or a downloaded file
//   CarlEgidAssets.watch(scope)     the <img> under scope shown so, now and whenever the page adds or changes one
(function (root) {
  "use strict";
  var ASSET = /^\/a\/([A-Za-z0-9_-]{1,64})\/(?:@[^\/]+\/)?_assets\/([A-Za-z0-9_-]{1,64})$/;
  var page = /^\/a\/([^\/]+)\/(?:@[^\/]+\/)?/.exec(root.location.pathname);

  function own(id) { return (page ? page[0] : "./") + "_assets/" + encodeURIComponent(id); }
  function shown(address) {
    var found = page && ASSET.exec(address || "");
    return found && found[1] === page[1] ? own(found[2]) : address;
  }
  function stored(address) {
    var found = ASSET.exec(address || "");
    return found ? "/a/" + found[1] + "/_assets/" + found[2] : address;
  }

  function show(image) {
    var address = image.getAttribute("src"), open = shown(address);
    if (open !== address) image.setAttribute("src", open);
  }
  function showAll(node) {
    if (node.nodeType !== 1) return;
    if (node.nodeName === "IMG") show(node);
    else Array.prototype.forEach.call(node.querySelectorAll("img"), show);
  }
  function watch(scope) {
    if (!page || !scope) return;
    showAll(scope);
    new MutationObserver(function (changes) {
      changes.forEach(function (change) {
        if (change.type === "attributes") showAll(change.target);
        else Array.prototype.forEach.call(change.addedNodes, showAll);
      });
    }).observe(scope, { childList: true, subtree: true, attributes: true, attributeFilter: ["src"] });
  }

  root.CarlEgidAssets = { own: own, shown: shown, stored: stored, watch: watch };
})(window);
