"""
Storage isolation of the pages served on the artifacts origin without the opaque sandbox (docs/ARTIFACTS.md §2).

Every artifact of the origin shares ONE origin, so the browser would give them one localStorage, one IndexedDB and
the host's cookies. inject(html) puts a script first in the page, before the runtime bridge and the page's own
code, that keeps an honest page's data out of that shared storage:

  localStorage, sessionStorage   an in-memory store of this page load (the Storage methods and property access);
                                 nothing is written to the origin, so no other artifact can ever read it
  indexedDB, caches              refused with a SecurityError, as on the opaque origin the pages had before
  document.cookie                "" and writes ignored (CarlEgid uses no cookies; other services of this host might)
  BroadcastChannel               its name made private to this page load (like a unique opaque origin)
  navigator.serviceWorker        absent (the CSP worker-src 'none' refuses a registration anyway)

This is defence in depth, NOT a hard boundary: a hostile page can reach the origin's real storage through a new
same-origin realm (an about:blank frame). What keeps another artifact's data safe is that no honest page puts any
there; the supported store is the runtime `storage` capability (§4), kept per artifact by the engine. Pages of
another account (a share link) never get the real origin: they keep the opaque sandbox (serving.py).
"""

from __future__ import annotations

from engine.assistant.artifacts.runtime.bridge import DOCTYPE, HEAD, HTML

SOURCE = r"""(function () {
"use strict";
var define = function (target, name, descriptor) {
  try { Object.defineProperty(target, name, Object.assign({ configurable: false, enumerable: true }, descriptor)); }
  catch (error) { /* already fixed */ }
};
var refuse = function (name) {
  return function () { throw new DOMException("The operation is insecure: " + name + " is not available to an artifact (use window.carlegid.storage)", "SecurityError"); };
};
function memoryStorage() {
  var data = new Map();
  var api = {
    getItem: function (key) { key = String(key); return data.has(key) ? data.get(key) : null; },
    setItem: function (key, value) { data.set(String(key), String(value)); },
    removeItem: function (key) { data.delete(String(key)); },
    clear: function () { data.clear(); },
    key: function (index) { var keys = Array.from(data.keys()); return index >= 0 && index < keys.length ? keys[index] : null; }
  };
  return new Proxy(api, {
    get: function (target, name) {
      if (name === "length") return data.size;
      if (typeof name === "symbol" || Object.prototype.hasOwnProperty.call(api, name)) return target[name];
      return data.has(name) ? data.get(name) : undefined;
    },
    set: function (target, name, value) { if (typeof name !== "symbol") data.set(String(name), String(value)); return true; },
    deleteProperty: function (target, name) { data.delete(String(name)); return true; },
    has: function (target, name) { return Object.prototype.hasOwnProperty.call(api, name) || data.has(String(name)); },
    ownKeys: function () { return Array.from(data.keys()); },
    getOwnPropertyDescriptor: function (target, name) {
      return data.has(String(name)) ? { value: data.get(String(name)), enumerable: true, configurable: true, writable: true } : undefined;
    }
  });
}
var local = memoryStorage(), session = memoryStorage();
define(window, "localStorage", { get: function () { return local; } });
define(window, "sessionStorage", { get: function () { return session; } });
define(window, "indexedDB", { get: refuse("indexedDB") });
define(window, "caches", { get: refuse("caches") });
define(Document.prototype, "cookie", { get: function () { return ""; }, set: function () {} });
if (window.navigator) define(Navigator.prototype, "serviceWorker", { get: function () { return undefined; } });
if (typeof window.BroadcastChannel === "function") {
  var Native = window.BroadcastChannel, page = Math.random().toString(36).slice(2) + Date.now().toString(36);
  var Private = function BroadcastChannel(name) { return new Native(page + ":" + String(name)); };
  Private.prototype = Native.prototype;
  define(window, "BroadcastChannel", { value: Private, writable: false });
}
})();
"""


def script_tag() -> str:
    return f'<script data-carlegid-isolation="1">\n{SOURCE}</script>'


def inject(html: str) -> str:
    """The page with the isolation script as its very first script (call it after the bridge's own inject)."""
    tag = script_tag()
    for pattern in (HEAD, HTML, DOCTYPE):
        found = pattern.search(html)
        if found:
            return html[:found.end()] + tag + html[found.end():]
    return tag + html
