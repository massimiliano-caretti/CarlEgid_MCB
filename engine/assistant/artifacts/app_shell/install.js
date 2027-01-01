/**
 * The install page of an AppliCE (engine/assistant/artifacts/install_app.py, /a/<id>/@<key>/_app/): registers the
 * AppliCE's own service worker (sw.js, scope = the AppliCE's address), says how many files are kept for offline use,
 * offers the browser's own install prompt when it has one (otherwise its menu: "Install app", "Add to Home Screen"),
 * and removes the offline copy on request. Its texts come in the page's data-* attributes (no inline script).
 */
(function () {
  "use strict";
  var body = document.body;
  var data = body.dataset;
  var state = document.getElementById("state");
  var install = document.getElementById("install");
  var remove = document.getElementById("remove");
  var manual = document.getElementById("manual");
  var waiting = null;

  function say(text) { state.textContent = text || ""; }

  if (!("serviceWorker" in navigator) || !window.caches) {
    say(data.unsupported);
    manual.hidden = false;
    return;
  }

  function countKept() {
    return caches.open(data.cache).then(function (cache) { return cache.keys(); }).then(function (keys) {
      say(data.ready.replace("{count}", String(keys.length)));
      remove.hidden = false;
    });
  }

  say(data.preparing);
  navigator.serviceWorker.register("sw.js", { scope: data.scope })
    .then(function () { return navigator.serviceWorker.ready; })
    .then(countKept)
    .catch(function () { say(data.failed); });

  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    waiting = event;
    install.hidden = false;
    manual.hidden = true;
  });
  window.addEventListener("appinstalled", function () {
    install.hidden = true;
    say(data.installed);
  });
  install.addEventListener("click", function () {
    if (!waiting) return;
    waiting.prompt();
    waiting = null;
    install.hidden = true;
  });
  setTimeout(function () { if (!waiting) manual.hidden = false; }, 2500);

  remove.addEventListener("click", function () {
    navigator.serviceWorker.getRegistration(data.scope)
      .then(function (registration) { return registration ? registration.unregister() : false; })
      .then(function () { return caches.delete(data.cache); })
      .then(function () { remove.hidden = true; say(data.removed); })
      .catch(function () { say(data.failed); });
  });
})();
