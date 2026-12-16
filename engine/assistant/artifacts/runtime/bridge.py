"""
The page side of the runtime: the `window.carlegid` bridge the viewer injects into an artifact's page, and the
message protocol it speaks with the interface.

The page runs in a sandboxed frame with an opaque origin: it can reach no network and no part of the interface.
Its only way out is postMessage to its parent, the interface, whose bridge (interface/js/components/
artifact_bridge.js) checks each message and answers it by calling the engine's runtime routes, where every call is
checked again against the artifact's declaration and the viewer's access.

Protocol (version PROTOCOL):

  page -> interface   {carlegid: 1, nonce, id, method, params}
  interface -> page   {carlegid: 1, id, ok: true, result}  |  {carlegid: 1, id, ok: false, error: {status, message}}

  nonce    a random token the interface puts in the frame's address (#carlegid-bridge=<nonce>) when it opens the
           page; the bridge reads it once and removes it from the address. A message without it is ignored, so a
           page the frame navigated to, or another frame, cannot speak for the artifact.
  method   one of METHODS (the capability it needs, None = none); anything else is refused by the interface.

  page -> interface   {carlegid: 1, nonce, id, method: "error", params: {message, where}}   a notice, never answered:
           an uncaught error or an unhandled rejection of the page (at most MAX_ERROR_NOTICES per load), which the
           interface shows as "This artifact has an error - Try fixing". Checked like a call (frame, origin, nonce).
  page -> interface   {carlegid: 1, nonce, id, method: "selection", params: {text, anchor?: {selector?, offset?},
           action?}} a notice: text the viewer selected and asked about (carlegid.selection(text, anchor, action), or
           the small "Ask CarlEgid" button the bridge shows over a selection in the kinds of SELECTION_KINDS, whose
           menu offers the quick actions of ACTIONS: improve, explain, shorten, translate, ask); the interface puts
           the instruction and the quote in the message box. At most MAX_SELECTION_CHARS of text,
           MAX_SELECTION_NOTICES per load. A CodiCEBook's cells also send the code actions of CODE_ACTIONS (refactor,
           tests, bugs, fix: notebook_assist.js), never offered by the button's menu.
  live     a page changed in place to a new version ("morph" -> "morphed") and the "Select an element" mode ("pick"):
           bridge_live.py, carried only by the kinds that use them.
  kernel   a CodiCEBook's machine kernel (runtime/kernel.py, the interface's artifact_kernel_bridge.js): the calls of
           KERNEL_METHODS, and interface -> page {carlegid: 1, nonce, event: "kernel", payload} for each event of the
           kernel (queued, busy, stream, output, update, clear, cut, done, closed; resync with every run kept), which
           carlegid.kernel.on(listener) receives. Only the owner of a notebook he switched on runs it (the engine checks):
           kernel.switch(on, language) is his "Run cells" switch for this notebook (runtime/kernel_switch.py; off by default).
           kernel.complete(code, pos): the running kernel's completion; kernel.network(open, language) / kernel.folder(choose):
           the owner's own dialogs in the interface, the page only asks for them (runtime/kernel_access.py).
           kernel.runs(run?) / kernel.redo(run): the run records and what "redo this" would run (they run nothing:
           runtime/provenance_view.py). kernel.environment(build?): the notebook's own environment
           (runtime/kernel_env.py); building asks the OWNER in the interface's dialog first (the page never approves).
           runtime/provenance_view.py). kernel.browser(op, params): the browser kernel (runtime/browser_kernel.py:
           open, exec {cell_id, code}, interrupt, close), whose events come the same way with backend "browser".
           kernel.comm(commId, data): a message to a widget the kernel opened (interface.notebook_widgets:
           runtime/kernel_widgets.py); the kernel's comms come as events of kind "comm" / "comm_output".
  run      a code AppliCE's own Run (kinds/assets/code_run.js; the interface's artifact_page_run.js): run.state()
           {on, python, seconds, memory_mb}; run.start(language, code, run) Python or JavaScript in the Run panel's
           opaque runner of the interface (never on this machine; only right after a click in the page: the
           browser's user activation); run.stop(). Its output comes as interface -> page {carlegid: 1, nonce,
           event: "run", payload: {run, type, ...}}, which carlegid.run.on(listener) receives. Any viewer of a code
           AppliCE (the interface checks the kind), no capability to declare.
  assist   assist.complete(prefix, suffix, language): the completion MODEL's suggestion for the owner's cell editor
           (interface.notebook_assistant; the interface's bridge calls POST /api/editor/complete): invented text, never
           what the kernel holds, and the page shows it apart (notebook_editor.js).
  theme    the interface's theme (docs/ARTIFACTS.md §7 "Theme"): "#carlegid-theme=light|dark" in the address (read at
           the bridge's first run, before the page's own scripts and its first paint), then
           interface -> page {carlegid: 1, nonce, event: "theme", theme: "light" | "dark" | ""} when the user changes
           it ("" = the system's). The page sets data-theme on <html> (the kinds' tokens read it, kinds/theme.py),
           rewrites its own prefers-color-scheme rules to match, sets its color-scheme when it offers both, and fires
           the window event "carlegid-theme" (the Mermaid kind draws again). Chrome answers prefers-color-scheme in a
           frame from the system, not from the <iframe>'s color-scheme (measured, Chrome 159), hence all this.
  export   carlegid.export(format) asks the interface for the engine's export of this page's version (the viewer's
           export route, artifact_export_bridge.js), which the INTERFACE saves (its top window starts the download
           even where the frame's sandbox cannot) and answers {name, size, type}; carlegid.exportFormats() lists the
           kind's formats, refused where the viewer may not export (a share link's reader, a page opened alone).
  downloads "#carlegid-downloads=off" in the address: the interface framed the page in a sandbox without
           allow-downloads (another account's page, or the artifacts origin off), where Chrome drops a download
           without a word; carlegid.downloads is then false, so the page says so instead of claiming a download.

The interface accepts a message only when it comes from ITS frame (event.source is the frame's window), from the
frame's origin (the string "null" for the sandboxed, opaque origin) and carries the nonce; the page accepts an answer
only from its parent. inject(html) puts the bridge first in the page's <head>, before the page's own scripts.
"""

from __future__ import annotations

import json
import re

from engine.assistant.artifacts.runtime import (ASK, CHAT_FILES, COMMENTS, CONNECTORS, DB, FILES, KERNEL, SPEECH, STORAGE,
                                                VIEWER)

PROTOCOL = 1
NONCE_PARAMETER = "carlegid-bridge"
CALL_TIMEOUT_MS = 30_000
ASK_TIMEOUT_MS = 180_000

# method -> the capability it needs (None: every artifact)
METHODS: dict[str, str | None] = {
    "capabilities": None,
    "viewer.get": VIEWER,
    "storage.get": STORAGE, "storage.set": STORAGE, "storage.delete": STORAGE, "storage.keys": STORAGE,
    "db.get": DB, "db.list": DB, "db.query": DB, "db.set": DB, "db.update": DB, "db.delete": DB, "db.batch": DB,
    "db.collections": DB,
    "ask": ASK,
    "files.add": FILES, "files.download": FILES,
    "files.list": CHAT_FILES, "files.read": CHAT_FILES,
    "comments.list": COMMENTS, "comments.create": COMMENTS, "comments.reply": COMMENTS, "comments.resolve": COMMENTS,
    "publish": None,                                  # the artifact's owner only (checked by the engine)
    # a form that collects responses (runtime/form_responses.py): anyone who may open it submits; its responses are
    # read and deleted by its owner and editors only (the engine checks the kind and the role)
    "form.submit": None, "form.responses": None, "form.delete": None,
    # the version this page shows exported by its kind (docx, pdf, xlsx, pptx...): whoever may export it from the
    # viewer may (the engine's export route checks the role and the kind's formats); format "" lists the formats
    "export": None,
    "connectors.call": CONNECTORS,                    # reads only, each connector allowed by the owner
    # text to speech (runtime/speech.py); record, clone, delete, share and the samples: the owner only (the engine
    # checks); samples / sample: his voices' WAVs and his recordings (runtime/speech_samples.py)
    "speech.voices": SPEECH, "speech.speak": SPEECH, "speech.job": SPEECH, "speech.cancel": SPEECH, "speech.preview": SPEECH,
    "speech.record": SPEECH, "speech.clone": SPEECH, "speech.delete": SPEECH, "speech.share": SPEECH,
    "speech.download": SPEECH, "speech.samples": SPEECH, "speech.sample": SPEECH,
    # a CodiCEBook's cells on this machine (runtime/kernel.py): its owner only, each notebook switched on by him
    # (switch: its Run cells switch, runtime/kernel_switch.py)
    # complete: the running kernel's completion; network / folder: only open the interface's own dialogs (the page
    # never decides the network nor names a folder: kernel_access.py)
    # browser: the browser kernel (op: open | exec | interrupt | close), run by the interface in the Run panel's
    # sandboxed Pyodide worker, never on this machine (runtime/browser_kernel.py, artifact_browser_kernel.js);
    # comm: a message to a widget the kernel opened (runtime/kernel_widgets.py, interface.notebook_widgets)
    **{f"kernel.{name}": KERNEL for name in ("state", "open", "exec", "interrupt", "close", "ack", "graph", "save",
                                             "complete", "network", "folder", "runs", "redo", "environment",
                                             "browser", "comm", "switch")},
    "assist.complete": KERNEL,                        # the completion model's suggestion, not the kernel's
    # a code AppliCE's Run: in the viewer's browser, in the interface's opaque runner (artifact_page_run.js)
    "run.state": None, "run.start": None, "run.stop": None,
}

# notices the page sends without waiting for an answer
# reload: the page asks for its current version; morphed / pick: live artifacts (bridge_live.py)
NOTICES: dict[str, str | None] = {"error": None, "selection": None, "reload": None, "morphed": None, "pick": None}
MAX_ERROR_NOTICES = 5
MAX_ERROR_CHARS = 2000
MAX_SELECTION_CHARS = 2000
MAX_SELECTION_NOTICES = 50
LABEL_PARAMETER = "carlegid-ask"                      # the button's label, in the viewer's language (the fragment)
ACTIONS_PARAMETER = "carlegid-actions"                # the quick actions' labels, "|" separated, in ACTIONS order
THEME_PARAMETER = "carlegid-theme"                    # the interface's theme, light | dark (artifact_theme.js)
DOWNLOADS_PARAMETER = "carlegid-downloads"            # "off": no download can start in this frame (artifacts_api.js)
ACTIONS = ("improve", "explain", "shorten", "translate", "ask")
CODE_ACTIONS = ("refactor", "tests", "bugs", "fix")   # sent by a CodiCEBook cell's own menu, not by the button
# the kinds whose pages are text a person reads and asks about (not a canvas, a chart or a picture)
SELECTION_KINDS = frozenset({"page", "document", "code", "slides", "react", "notebook"})

BRIDGE_SOURCE = """(function () {
  "use strict";
  if (window.carlegid) return;
  var PROTOCOL = %(protocol)d, TIMEOUT = %(timeout)d, ASK_TIMEOUT = %(ask_timeout)d;
  var MAX_NOTICES = %(max_notices)d, MAX_CHARS = %(max_chars)d;
  var MAX_SELECTION = %(max_selection)d, MAX_SELECTIONS = %(max_selections)d, selections = 0, lastSelection = 0;
  var nonce = "", askLabel = "", askActions = [], downloads = true, ACTIONS = %(actions)s, CODE_ACTIONS = %(code_actions)s;
  // the interface's theme ("light" / "dark"; "" = the system's, untouched): the page's [data-theme] rules, its
  // prefers-color-scheme rules (their media text rewritten, the original kept) and its color-scheme when it offers
  // both follow it. A page whose root element names its own data-theme keeps it. Only the page's own look changes.
  var themeDoc = typeof document !== "undefined" && document.documentElement && document.documentElement.hasAttribute ? document : null;
  var theme = "", ownTheme = !themeDoc || themeDoc.documentElement.hasAttribute("data-theme"), schemed = false, schemeWatch = null;
  var schemeTexts = typeof WeakMap === "function" ? new WeakMap() : null;
  var SCHEME = /\\(\\s*prefers-color-scheme\\s*:\\s*(light|dark)\\s*\\)/gi;
  function forceList(list) {
    if (!list || !schemeTexts) return;
    var was = schemeTexts.has(list) ? schemeTexts.get(list) : list.mediaText;
    if (!/prefers-color-scheme/i.test(was)) return;
    schemeTexts.set(list, was);
    var now = theme ? was.replace(SCHEME, function (all, which) {
      return which.toLowerCase() === theme ? "(min-width: 0px)" : "(max-width: -1px)";    // always / never
    }) : was;
    if (list.mediaText !== now) list.mediaText = now;
  }
  function forceRules(rules, depth) {
    if (!rules || depth > 8) return;
    for (var i = 0; i < rules.length; i++) {
      if (rules[i].media) forceList(rules[i].media);
      if (rules[i].styleSheet) forceSheet(rules[i].styleSheet, depth + 1);
      if (rules[i].cssRules) forceRules(rules[i].cssRules, depth + 1);
    }
  }
  function forceSheet(sheet, depth) {
    var rules = null;
    if (!sheet) return;
    forceList(sheet.media);
    try { rules = sheet.cssRules; } catch (error) { return; }          // another origin's style sheet
    forceRules(rules, depth);
  }
  function restyle() {
    var root = document.documentElement;
    if (ownTheme || !root) return;
    if (theme) root.setAttribute("data-theme", theme); else root.removeAttribute("data-theme");
    if (schemed) { root.style.colorScheme = ""; schemed = false; }
    var meta = document.querySelector('meta[name="color-scheme"]');
    var offered = String(getComputedStyle(root).colorScheme || "") + " " + String((meta && meta.getAttribute("content")) || "");
    if (theme && document.body && /light/.test(offered) && /dark/.test(offered)) { root.style.colorScheme = theme; schemed = true; }
    for (var i = 0; i < document.styleSheets.length; i++) forceSheet(document.styleSheets[i], 0);
    if (theme && !schemeWatch && typeof MutationObserver === "function" && document.head) {
      schemeWatch = new MutationObserver(function () { if (theme) restyle(); });     // a style the page adds later
      schemeWatch.observe(document.head, { childList: true });
    }
  }
  function setTheme(value) {
    value = value === "light" || value === "dark" ? value : "";
    if (value === theme) return;
    theme = value;
    restyle();
    try { window.dispatchEvent(new Event("carlegid-theme")); } catch (error) { /* an old browser */ }
  }
  function adopt() {          // the nonce of the address; again at a hash change while none (the page loaded first)
    var themed = /(^#|&)%(theme_parameter)s=(light|dark)(?=&|$)/.exec(location.hash || "");
    if (themed) setTheme(themed[2]);
    var blocked = /(^#|&)%(downloads_parameter)s=off(?=&|$)/.exec(location.hash || "");
    if (blocked) downloads = false;
    var found = /(^#|&)%(parameter)s=([A-Za-z0-9_-]{16,128})/.exec(location.hash || "");
    if (nonce || !found) return;
    nonce = found[2];
    var labelled = /(^#|&)%(label)s=([^&]{1,200})/.exec(location.hash || "");
    try { askLabel = labelled ? decodeURIComponent(labelled[2]).slice(0, 60) : ""; } catch (error) { askLabel = ""; }
    var acts = /(^#|&)%(actions_parameter)s=([^&]{1,600})/.exec(location.hash || "");
    try {
      var names = acts ? decodeURIComponent(acts[2]).split("|") : [];
      askActions = names.length === ACTIONS.length ? names.map(function (name, i) { return { action: ACTIONS[i], label: name.slice(0, 40) }; }) : [];
    } catch (error) { askActions = []; }
    try {
      var rest = location.hash.replace(found[0], found[1] === "#" ? "#" : "").replace(/^#&/, "#");
      if (labelled) rest = rest.replace(/(^#|&)%(label)s=[^&]*/, "$1").replace(/^#&/, "#").replace(/&&/, "&").replace(/&$/, "");
      if (acts) rest = rest.replace(/(^#|&)%(actions_parameter)s=[^&]*/, "$1").replace(/^#&/, "#").replace(/&&/, "&").replace(/&$/, "");
      if (themed) rest = rest.replace(/(^#|&)%(theme_parameter)s=[^&]*/, "$1").replace(/^#&/, "#").replace(/&&/, "&").replace(/&$/, "");
      if (blocked) rest = rest.replace(/(^#|&)%(downloads_parameter)s=[^&]*/, "$1").replace(/^#&/, "#").replace(/&&/, "&").replace(/&$/, "");
      history.replaceState(null, "", location.pathname + location.search + (rest === "#" ? "" : rest));
    } catch (error) { /* an opaque origin may refuse it: the nonce stays only in this page */ }
    var queued = waiting.splice(0);           // calls made before the nonce arrived (a page from the cache)
    for (var i = 0; i < queued.length; i++) queued[i]();
    var told = early.splice(0);               // notices of that time: an error thrown while the page loaded
    for (var j = 0; j < told.length; j++) notify(told[j][0], told[j][1]);
  }
  var waiting = [], early = [], WAIT_FOR_NONCE = 5000, kernelListeners = [], runListeners = [];
  adopt();
  window.addEventListener("hashchange", adopt);
  if (themeDoc) themeDoc.addEventListener("DOMContentLoaded", function () { if (theme) restyle(); });   // the page's styles are in
  window.addEventListener("load", function () { if (theme) restyle(); });
  var pending = {}, next = 1;
  window.addEventListener("message", function (event) {
    if (event.source !== window.parent || window.parent === window) return;
    var data = event.data;
    if (data && data.carlegid === PROTOCOL && data.event === "theme" && nonce && data.nonce === nonce) { setTheme(data.theme); return; }
    if (data && data.carlegid === PROTOCOL && (data.event === "kernel" || data.event === "run") && nonce && data.nonce === nonce) {
      (data.event === "run" ? runListeners : kernelListeners).slice().forEach(function (listener) {
        try { listener(data.payload); } catch (error) { reportError(error); }
      });
      return;
    }
    if (!data || data.carlegid !== PROTOCOL || typeof data.id !== "number" || !pending[data.id]) return;
    var call = pending[data.id];
    delete pending[data.id];
    clearTimeout(call.timer);
    if (data.ok) { call.resolve(data.result); return; }
    var failure = new Error((data.error && data.error.message) || "Refused by CarlEgid");
    failure.status = data.error && data.error.status;
    call.reject(failure);
  });
  function call(method, params, timeout) {
    return new Promise(function (resolve, reject) {
      if (window.parent === window) { reject(new Error("Open this page in CarlEgid to use window.carlegid")); return; }
      if (!nonce) {                            // loaded before the viewer added the nonce: wait for it a little
        var gave = false;
        var send = function () { if (!gave) { gave = true; call(method, params, timeout).then(resolve, reject); } };
        waiting.push(send);
        setTimeout(function () {
          if (gave) return;
          gave = true;
          reject(new Error("Open this page in CarlEgid to use window.carlegid"));
        }, WAIT_FOR_NONCE);
        return;
      }
      var id = next++;
      var timer = setTimeout(function () { delete pending[id]; reject(new Error("CarlEgid did not answer")); }, timeout || TIMEOUT);
      pending[id] = { resolve: resolve, reject: reject, timer: timer };
      window.parent.postMessage({ carlegid: PROTOCOL, nonce: nonce, id: id, method: method, params: params || {} }, "*");
    });
  }
  var notices = 0;
  function notify(method, params) {
    if (window.parent === window || notices >= MAX_NOTICES) return;
    // the page loads before the viewer adds the nonce to its address (live 2026-12-13: an error thrown at load never
    // reached the error bar, so neither did Fix): kept until the nonce comes, as many as a load may send
    if (!nonce) { if (early.length < MAX_NOTICES) early.push([method, params]); return; }
    notices += 1;
    try { window.parent.postMessage({ carlegid: PROTOCOL, nonce: nonce, id: next++, method: method, params: params }, "*"); }
    catch (error) { /* the parent is gone */ }
  }
  function selection(text, anchor, action) {
    var now = Date.now();
    text = String(text || "").trim().slice(0, MAX_SELECTION);
    if (!text || !nonce || window.parent === window || selections >= MAX_SELECTIONS || now - lastSelection < 300) return false;
    selections += 1;
    lastSelection = now;
    var place = {};
    if (anchor && typeof anchor === "object") {
      if (typeof anchor.selector === "string") place.selector = anchor.selector.slice(0, 300);
      if (typeof anchor.offset === "number" && isFinite(anchor.offset)) place.offset = Math.max(0, Math.floor(anchor.offset));
    }
    var params = { text: text, anchor: place };
    if (ACTIONS.indexOf(action) >= 0 || CODE_ACTIONS.indexOf(action) >= 0) params.action = action;
    try { window.parent.postMessage({ carlegid: PROTOCOL, nonce: nonce, id: next++, method: "selection", params: params }, "*"); }
    catch (error) { return false; }
    return true;
  }
  function reportError(failure, message, where) {
    var stack = failure && failure.stack ? String(failure.stack) : "";
    var text = String(message || (failure && failure.message) || failure || "Error");
    if (stack && stack.indexOf(text) < 0) text += "\\n" + stack; else if (stack) text = stack;
    notify("error", { message: text.slice(0, MAX_CHARS), where: String(where || "").slice(0, 300) });
  }
  window.addEventListener("error", function (event) {
    if (!event || (event.target && event.target !== window)) return;      // a resource that failed to load
    reportError(event.error, event.message, event.filename ? event.filename + ":" + event.lineno + ":" + event.colno : "");
  });
  window.addEventListener("unhandledrejection", function (event) {
    reportError(event && event.reason, event && event.reason && event.reason.message, "");
  });
  function collection(name) {
    return {
      get: function (id) { return call("db.get", { collection: name, id: id }); },
      set: function (id, data, options) { return call("db.set", { collection: name, id: id, data: data, if_version: options && options.ifVersion }); },
      update: function (id, data, options) { return call("db.update", { collection: name, id: id, data: data, if_version: options && options.ifVersion }); },
      delete: function (id, options) { return call("db.delete", { collection: name, id: id, if_version: options && options.ifVersion }); },
      list: function (options) { return call("db.list", { collection: name, after: options && options.after, limit: options && options.limit }); },
      query: function (filters, options) {
        options = options || {};
        return call("db.query", { collection: name, filters: filters || [], order_by: options.orderBy, descending: !!options.descending, limit: options.limit, offset: options.offset });
      }
    };
  }
  /*carlegid-live*/
  var api = {
    version: PROTOCOL,
    get downloads() { return downloads; },      // false: the frame's sandbox starts no download (DOWNLOADS_PARAMETER)
    capabilities: function () { return call("capabilities"); },
    viewer: function () { return call("viewer.get"); },
    storage: {
      get: function (key) { return call("storage.get", { key: key }); },
      set: function (key, value) { return call("storage.set", { key: key, value: value }); },
      delete: function (key) { return call("storage.delete", { key: key }); },
      keys: function () { return call("storage.keys"); }
    },
    db: {
      collection: collection,
      list: function (name, options) { return collection(name).list(options); },
      get: function (name, id) { return collection(name).get(id); },
      set: function (name, id, data, options) { return collection(name).set(id, data, options); },
      update: function (name, id, data, options) { return collection(name).update(id, data, options); },
      delete: function (name, id, options) { return collection(name).delete(id, options); },
      query: function (name, filters, options) { return collection(name).query(filters, options); },
      collections: function () { return call("db.collections"); },
      batch: function (operations) { return call("db.batch", { operations: operations }); }
    },
    publish: function (change) {
      change = change || {};
      var sent = { files: change.files || {}, label: change.label || "" };
      if (typeof change.base_version === "number") sent.base_version = change.base_version;   // else the viewer's
      if (typeof change.title === "string" && change.title.trim()) sent.title = change.title;   // a new name
      return call("publish", sent, ASK_TIMEOUT);
    },
    ask: function (question) { return call("ask", { question: question }, ASK_TIMEOUT); },
    export: function (format) { return call("export", { format: String(format || "") }, ASK_TIMEOUT); },
    exportFormats: function () { return call("export", { format: "" }).then(function (found) { return (found && found.formats) || []; }); },
    form: {
      submit: function (answers, files) { return call("form.submit", { answers: answers || {}, files: files || {} }, ASK_TIMEOUT); },
      responses: function (options) { return call("form.responses", { after: options && options.after, limit: options && options.limit }); },
      delete: function (id) { return call("form.delete", { id: id }); }
    },
    selection: selection,
    refresh: function () { notify("reload", {}); },
    get askLabel() { return askLabel; },          // read late: the nonce (and label) may come by a hash change
    get askActions() { return askActions.slice(); },
    connectors: {
      call: function (name, operation, args) { return call("connectors.call", { connector: name, operation: operation, args: args || {} }, ASK_TIMEOUT); }
    },
    files: {
      add: function (file) { return call("files.add", { file: file }, ASK_TIMEOUT); },
      download: function (name, content, type) { return call("files.download", { name: name, content: content, type: type || "" }); },
      list: function () { return call("files.list"); },
      read: function (name) { return call("files.read", { name: name }); }
    },
    speech: {
      voices: function () { return call("speech.voices"); },
      speak: function (options) { return call("speech.speak", options || {}); },
      job: function (id) { return call("speech.job", { job_id: id }); },
      cancel: function (id) { return call("speech.cancel", { job_id: id }); },
      preview: function (voice, engine) { return call("speech.preview", { voice: voice, engine: engine || "" }, ASK_TIMEOUT); },
      record: function (options) { return call("speech.record", options || {}, ASK_TIMEOUT); },
      clone: function (options) { return call("speech.clone", options || {}, ASK_TIMEOUT); },
      deleteVoice: function (name) { return call("speech.delete", { name: name }); },
      share: function (allowed) { return call("speech.share", { allowed: !!allowed }); },
      samples: function () { return call("speech.samples"); },
      sample: function (id) { return call("speech.sample", { id: id }, ASK_TIMEOUT); },
      download: function (assetId, format, name) { return call("speech.download", { asset_id: assetId, format: format || "wav", name: name || "" }, ASK_TIMEOUT); }
    },
    kernel: {
      state: function () { return call("kernel.state"); },
      open: function (options) { options = options || {}; return call("kernel.open", { code: String(options.code || ""), language: String(options.language || "python") }, ASK_TIMEOUT); },
      run: function (cellId, code) { return call("kernel.exec", { cell_id: String(cellId), code: String(code) }, ASK_TIMEOUT); },
      interrupt: function () { return call("kernel.interrupt"); },
      close: function (holder) { return call("kernel.close", { holder: String(holder || "") }); },
      ack: function (runs) { return call("kernel.ack", { runs: runs || [] }); },
      graph: function (cells) { return call("kernel.graph", { cells: cells || [] }); },
      save: function (file, name) { return call("kernel.save", { file: String(file), name: String(name || "") }); },
      complete: function (code, pos) { return call("kernel.complete", { code: String(code), pos: Number(pos) || 0 }); },
      network: function (open, language) { return call("kernel.network", { open: !!open, language: String(language || "python") }, ASK_TIMEOUT); },
      folder: function (choose) { return call("kernel.folder", { choose: !!choose }, ASK_TIMEOUT); },
      runs: function (run) { return call("kernel.runs", { run: String(run || "") }); },
      redo: function (run) { return call("kernel.redo", { run: String(run || "") }); },
      environment: function (build) { return call("kernel.environment", { build: !!build }, build ? ASK_TIMEOUT : undefined); },
      browser: function (op, params) { var p = {}, k; for (k in params || {}) p[k] = params[k]; p.op = String(op || ""); return call("kernel.browser", p, ASK_TIMEOUT); },
      comm: function (commId, data) { return call("kernel.comm", { comm_id: String(commId || ""), data: data || {} }); },
      switch: function (on, language) { return call("kernel.switch", { on: !!on, language: String(language || "python") }, ASK_TIMEOUT); },
      on: function (listener) { if (typeof listener === "function") kernelListeners.push(listener); }
    },
    run: {
      state: function () { return call("run.state"); },
      start: function (language, code, run) { return call("run.start", { language: String(language || ""), code: String(code || ""), run: String(run || "") }); },
      stop: function () { return call("run.stop"); },
      on: function (listener) { if (typeof listener === "function") runListeners.push(listener); }
    },
    assist: {
      complete: function (prefix, suffix, language) { return call("assist.complete", { prefix: String(prefix || ""), suffix: String(suffix || ""), language: String(language || "") }); }
    },
    comments: {
      list: function (options) { return call("comments.list", { include_resolved: !(options && options.open) }); },
      create: function (body, options) {
        options = options || {};
        return call("comments.create", { body: body, anchor: options.anchor || null, to_assistant: !!options.toAssistant });
      },
      reply: function (threadId, body, options) { return call("comments.reply", { thread_id: threadId, body: body, to_assistant: !!(options && options.toAssistant) }); },
      resolve: function (threadId, resolved) { return call("comments.resolve", { thread_id: threadId, resolved: resolved !== false }); }
    }
  };
  Object.freeze(api.storage); Object.freeze(api.db); Object.freeze(api.files); Object.freeze(api.comments);
  Object.freeze(api.connectors); Object.freeze(api.speech); Object.freeze(api.kernel); Object.freeze(api.assist);
  Object.freeze(api.run);
  Object.freeze(api.form);
  Object.defineProperty(window, "carlegid", { value: Object.freeze(api), writable: false, configurable: false });
})();
""" % {"protocol": PROTOCOL, "timeout": CALL_TIMEOUT_MS, "ask_timeout": ASK_TIMEOUT_MS,
       "parameter": NONCE_PARAMETER, "max_notices": MAX_ERROR_NOTICES, "max_chars": MAX_ERROR_CHARS,
       "max_selection": MAX_SELECTION_CHARS, "max_selections": MAX_SELECTION_NOTICES, "label": LABEL_PARAMETER,
       "actions_parameter": ACTIONS_PARAMETER, "actions": json.dumps(list(ACTIONS)), "theme_parameter": THEME_PARAMETER, "downloads_parameter": DOWNLOADS_PARAMETER,
       "code_actions": json.dumps(list(CODE_ACTIONS))}

# The "Ask CarlEgid" button over a selection: in a closed shadow root (the page's styles never reach it, its own
# never leak), shown only inside CarlEgid's frame with the bridge working. With the quick actions' labels (the
# interface's language) a click opens a small menu (Improve, Explain, Shorten, Translate, Ask...) whose entry sends the
# selection notice with its action; arrows move in it, Escape closes it. Without them a click sends the plain notice.
SELECTION_SOURCE = """(function () {
  "use strict";
  if (window.parent === window || !window.carlegid || window.__carlegidSelection) return;
  window.__carlegidSelection = true;
  var host = null, button = null, menu = null, shown = null;
  function selector(node) {
    var parts = [];
    while (node && node.nodeType === 1 && node !== document.body && parts.length < 8) {
      var index = 1, sibling = node;
      while ((sibling = sibling.previousElementSibling)) if (sibling.tagName === node.tagName) index += 1;
      parts.unshift(node.tagName.toLowerCase() + ":nth-of-type(" + index + ")");
      node = node.parentElement;
    }
    return parts.length ? "body > " + parts.join(" > ") : "body";
  }
  var PILL = "font:500 13px system-ui,sans-serif;padding:6px 12px;border:0;border-radius:999px;cursor:pointer;";
  function send(action) { if (shown && window.carlegid.selection(shown.text, shown.anchor, action)) hide(); }
  function entries() { return menu ? Array.prototype.slice.call(menu.querySelectorAll("button")) : []; }
  function openMenu() {
    var actions = window.carlegid.askActions || [];
    if (!actions.length) { send(); return; }
    menu.textContent = "";
    actions.forEach(function (item) {
      var entry = document.createElement("button");
      entry.type = "button";
      entry.setAttribute("role", "menuitem");
      entry.textContent = item.label;
      entry.style.cssText = PILL + "background:transparent;color:inherit;text-align:left;border-radius:8px;width:100%";
      entry.addEventListener("mousedown", function (event) { event.preventDefault(); });
      entry.addEventListener("mouseenter", function () { entry.style.background = "rgba(201,100,66,.14)"; });
      entry.addEventListener("mouseleave", function () { entry.style.background = "transparent"; });
      entry.addEventListener("click", function () { send(item.action); });
      menu.appendChild(entry);
    });
    menu.style.display = "flex";
    button.setAttribute("aria-expanded", "true");
  }
  function closeMenu() { if (menu) menu.style.display = "none"; if (button) button.setAttribute("aria-expanded", "false"); }
  function make() {
    host = document.createElement("carlegid-ask");
    host.style.cssText = "position:fixed;z-index:2147483647;left:0;top:0;display:none";
    var root = host.attachShadow({ mode: "closed" });
    button = document.createElement("button");
    button.type = "button";
    button.textContent = String(window.carlegid.askLabel || "") || "Ask CarlEgid";      // the interface's language
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    button.style.cssText = PILL + "background:#c96442;color:#fff;box-shadow:0 4px 14px rgba(0,0,0,.22)";
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });
    button.addEventListener("click", function () { if (menu.style.display === "flex") closeMenu(); else openMenu(); });
    menu = document.createElement("div");
    menu.setAttribute("role", "menu");
    menu.style.cssText = "display:none;flex-direction:column;gap:2px;margin-top:6px;padding:4px;min-width:150px;" +
      "background:#fffdf9;color:#2b2622;border:1px solid #e3ddd3;border-radius:12px;box-shadow:0 8px 24px rgba(0,0,0,.18)";
    root.addEventListener("keydown", function (event) {
      var list = entries(), at = list.indexOf(root.activeElement);
      if (event.key === "Escape") { closeMenu(); button.focus(); event.preventDefault(); }
      else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && list.length) {
        event.preventDefault();
        if (menu.style.display !== "flex") openMenu();
        list = entries();
        list[(at + (event.key === "ArrowDown" ? 1 : list.length - 1) + (at < 0 && event.key === "ArrowUp" ? 1 : 0)) % list.length].focus();
      }
    });
    root.appendChild(button);
    root.appendChild(menu);
    document.documentElement.appendChild(host);
  }
  function hide() { if (host) host.style.display = "none"; closeMenu(); shown = null; }
  function update() {
    var picked = window.getSelection && window.getSelection();
    var text = picked ? String(picked).trim() : "";
    if (document.querySelector(".office-ask")) { hide(); return; }     // an office editor shows its own button
    if (!text || text.length < 2 || !picked.rangeCount) { if (!host || host.style.display === "none" || !menu || menu.style.display !== "flex") hide(); return; }
    var range = picked.getRangeAt(0), box = range.getBoundingClientRect();
    if (!box || (!box.width && !box.height)) { hide(); return; }
    var start = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
    shown = { text: text, anchor: { selector: selector(start), offset: range.startOffset } };
    if (!host) make();
    closeMenu();
    host.style.display = "block";
    var top = box.top - 40 < 4 ? box.bottom + 8 : box.top - 40;
    if (top + 220 > window.innerHeight) top = Math.max(4, box.top - 40);
    host.style.transform = "translate(" + Math.max(4, Math.min(window.innerWidth - 170, box.left)) + "px," + top + "px)";
  }
  var timer = 0;
  document.addEventListener("selectionchange", function () { clearTimeout(timer); timer = setTimeout(update, 180); });
  window.addEventListener("scroll", hide, true);
})();
"""

HEAD = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
HTML = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
DOCTYPE = re.compile(r"^\s*<!doctype[^>]*>", re.IGNORECASE)


def script_tag(selection: bool = False, kind: str = "") -> str:
    """The bridge's <script>; a kind of bridge_live.MORPH_KINDS / PICK_KINDS also carries the live part."""
    extra = f"\n{SELECTION_SOURCE}" if selection else ""
    from engine.assistant.artifacts.runtime import bridge_live
    return f'<script data-carlegid-bridge="{PROTOCOL}">\n{BRIDGE_SOURCE.replace(bridge_live.MARK, bridge_live.source(kind))}{extra}</script>'


def inject(html: str, kind: str = "") -> str:
    """The page with the bridge as the first script: right after <head>, else after <html>, else after the doctype,
    else at the very start. A kind of SELECTION_KINDS also gets the "Ask CarlEgid" button over a selection."""
    tag = script_tag(kind in SELECTION_KINDS, kind)
    for pattern in (HEAD, HTML, DOCTYPE):
        found = pattern.search(html)
        if found:
            return html[:found.end()] + tag + html[found.end():]
    return tag + html
