// The office kinds' shared page helpers (document, spreadsheet, whiteboard, slides): translated labels, saving a
// new version through the runtime bridge, the unsaved-changes dot, the "Ask CarlEgid" button over a selection and
// the notice of a newer version.
//
//   CarlEgidOffice.t(text, params)        the label in the page's language (the #carlegid-texts island, from the
//                                         interface catalogs), English otherwise; {name} placeholders filled
//   CarlEgidOffice.translate(root)        [data-t] text, [data-t-title], [data-t-label] (aria-label) translated,
//                                         [data-t-keys] shortcuts after the title
//   CarlEgidOffice.editor(options)        {files(): {path: text}, label, status, dot, onSave(version), ready()} ->
//                                         controller {changed(), clean(), isDirty(), save()}; Ctrl+S saves; ready: a
//                                         promise files() waits for (a script loaded on demand), a refusal not saved
//   CarlEgidOffice.asker()                -> {show(text, rect, anchor), hide()}: the floating "Ask CarlEgid" button
//   CarlEgidOffice.download(name, text, type)   true when the browser saves it; false where the frame's sandbox
//                                         starts no download (#carlegid-downloads=off, runtime/bridge.py)
//   CarlEgidOffice.NO_DOWNLOAD            what the page says then (never "downloaded", the unsaved dot stays)
// A newer version: the interface posts {carlegid: 1, event: "version", version} to the page; a clean page reloads,
// a page with unsaved changes asks "Reload" / "Keep my changes" (keeping them, the next save is merged with the newer
// version by the engine, or the interface asks Keep mine / Take theirs when both changed the same lines).
(function (root) {
  "use strict";
  var MAX_SELECTION = 2000;
  var texts = {};
  try {
    var island = document.getElementById("carlegid-texts");
    var all = island ? JSON.parse(island.textContent || "{}") : {};
    var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
    texts = all[lang] || {};
  } catch (error) { texts = {}; }

  function t(text, params) {
    var out = texts[text] || text;
    if (params) out = out.replace(/\{(\w+)\}/g, function (all, name) { return name in params ? String(params[name]) : all; });
    return out;
  }
  function translate(scope) {
    (scope || document).querySelectorAll("[data-t],[data-t-title],[data-t-label]").forEach(function (node) {
      if (node.hasAttribute("data-t")) node.textContent = t(node.getAttribute("data-t") || node.textContent);
      if (node.hasAttribute("data-t-title")) node.title = t(node.getAttribute("data-t-title")) + keys(node);
      if (node.hasAttribute("data-t-label")) node.setAttribute("aria-label", t(node.getAttribute("data-t-label")));
    });
  }
  // a button's shortcuts after its title (data-t-keys "Ctrl+Shift+J, Alt+Shift+J"; on a Mac as its keys read)
  function keys(node) {
    var shown = node.getAttribute("data-t-keys");
    if (!shown) return "";
    if (/Mac|iPhone|iPad/.test(navigator.platform || "")) shown = shown.replace(/Ctrl\+/g, "\u2318").replace(/Alt\+/g, "\u2325").replace(/Shift\+/g, "\u21e7");
    return " (" + shown + ")";
  }
  function bridge() { return root.carlegid && typeof root.carlegid.publish === "function" ? root.carlegid : null; }
  var NO_DOWNLOAD = "Download is not available in this preview: open the AppliCE on its own page";
  function downloadable() {
    var g = root.carlegid;
    if (g && g.downloads === false) return false;
    return !/(^#|&)carlegid-downloads=off(?=&|$)/.test(root.location.hash || "");
  }
  function download(name, text, type) {
    if (!downloadable()) return false;
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: type || "application/octet-stream" }));
    link.download = name;
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
    return true;
  }
  // the frame is loaded again by the interface (a fresh bridge); alone, the page reloads itself
  function reloadPage() {
    var g = root.carlegid;
    if (g && typeof g.refresh === "function") g.refresh(); else root.location.reload();
  }
  function notify(method, params) {
    var g = root.carlegid;
    if (g && typeof g.notify === "function") { g.notify(method, params); return true; }
    if (method === "selection" && g && typeof g.selection === "function") return g.selection(params.text, params.anchor) !== false;
    return false;
  }

  // ----- the newer-version notice ------------------------------------------------------------------------------
  function newerBar(onReload, onKeep) {
    var bar = document.createElement("div");
    bar.className = "office-newer";
    bar.setAttribute("role", "alertdialog");
    var text = document.createElement("span");
    text.textContent = t("There is a newer version");
    var reload = document.createElement("button");
    reload.type = "button";
    reload.className = "primary";
    reload.textContent = t("Reload");
    var keep = document.createElement("button");
    keep.type = "button";
    keep.textContent = t("Keep my changes");
    reload.addEventListener("click", function () { bar.remove(); onReload(); });
    keep.addEventListener("click", function () { bar.remove(); onKeep(); });
    bar.append(text, reload, keep);
    document.body.appendChild(bar);
    return bar;
  }

  function editor(options) {
    var dirty = false, saving = false, lastSaved = 0, bar = null;
    function say(text) { if (options.status) options.status.textContent = text; }
    function mark() {
      if (options.dot) {
        options.dot.classList.toggle("on", dirty);
        options.dot.title = dirty ? t("Unsaved changes") : "";
      }
    }
    function changed() { dirty = true; mark(); }
    function clean() { dirty = false; mark(); }
    function save() {
      if (saving) return Promise.resolve(null);
      if (!options.ready) return write();
      saving = true;
      say(t("Saving…"));
      return Promise.resolve(options.ready()).then(function () { saving = false; return write(); }, function (error) {
        saving = false;
        say(t("Not saved: {reason}", { reason: (error && error.message) || String(error) }));
        return null;
      });
    }
    function write() {
      var files = options.files(), g = bridge();
      if (!g) {
        var name = Object.keys(files)[0];
        if (!download(name, files[name], "application/json")) { say(t(NO_DOWNLOAD)); return Promise.resolve(null); }
        clean();
        say(t("Downloaded {name} (open it in CarlEgid to save versions)", { name: name }));
        return Promise.resolve(null);
      }
      saving = true;
      say(t("Saving…"));
      return Promise.resolve(g.publish({ files: files, label: options.label || "Edited in the page" }))
        .then(function (answer) {
          saving = false;
          lastSaved = answer && answer.version ? answer.version : lastSaved;
          clean();
          say(lastSaved ? t("Saved as version {version}", { version: lastSaved }) : t("Saved"));
          if (options.onSave) options.onSave(lastSaved);
          return answer;
        })
        .catch(function (error) {
          saving = false;
          say(t("Not saved: {reason}", { reason: (error && error.message) || String(error) }));
          return null;
        });
    }
    document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === "s" || event.key === "S")) {
        event.preventDefault();
        save();
      }
    });
    root.addEventListener("message", function (event) {
      var data = event.data;
      if (event.source !== root.parent || !data || data.carlegid !== 1 || data.event !== "version") return;
      if (typeof data.version === "number" && data.version <= lastSaved) return;      // our own save
      if (!dirty) { reloadPage(); return; }
      if (bar) bar.remove();
      bar = newerBar(function () { dirty = false; reloadPage(); }, function () { bar = null; });
    });
    root.addEventListener("beforeunload", function (event) { if (dirty) { event.preventDefault(); event.returnValue = ""; } });
    mark();
    return { changed: changed, clean: clean, save: save, isDirty: function () { return dirty; } };
  }

  // ----- "Ask CarlEgid" over a selection -----------------------------------------------------------------------
  function asker() {
    var button = document.createElement("button"), current = null;
    button.type = "button";
    button.className = "office-ask";
    button.hidden = true;
    button.textContent = t("Ask CarlEgid");
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });   // keeps the selection
    button.addEventListener("click", function () {
      if (!current) return;
      var params = { text: current.text.slice(0, MAX_SELECTION) };
      if (current.anchor) params.anchor = current.anchor;
      if (notify("selection", params)) {
        button.textContent = t("Sent to the chat");
        setTimeout(function () { button.hidden = true; button.textContent = t("Ask CarlEgid"); }, 1200);
      }
    });
    document.body.appendChild(button);
    return {
      show: function (text, rect, anchor) {
        var g = root.carlegid;
        if (!text || !rect || !(g && (typeof g.notify === "function" || typeof g.selection === "function"))) { button.hidden = true; current = null; return; }
        current = { text: String(text), anchor: anchor || null };
        button.hidden = false;
        var top = rect.top + root.scrollY - button.offsetHeight - 8;
        if (top < root.scrollY + 4) top = rect.bottom + root.scrollY + 8;
        var left = Math.min(Math.max(rect.left + root.scrollX, 8), root.scrollX + document.documentElement.clientWidth - button.offsetWidth - 8);
        button.style.top = top + "px";
        button.style.left = left + "px";
      },
      hide: function () { button.hidden = true; current = null; }
    };
  }

  // a page without edits of its own (slides): a newer version reloads it; selected text offers "Ask CarlEgid"
  function follow(scope) {
    var ask = asker();
    root.addEventListener("message", function (event) {
      var data = event.data;
      if (event.source === root.parent && data && data.carlegid === 1 && data.event === "version") reloadPage();
    });
    document.addEventListener("mouseup", function () {
      setTimeout(function () {
        var s = root.getSelection(), text = s && !s.isCollapsed ? s.toString().trim() : "";
        if (!text || !scope.contains(s.anchorNode)) { ask.hide(); return; }
        var holder = s.anchorNode.nodeType === 1 ? s.anchorNode : s.anchorNode.parentElement;
        var labelled = holder && holder.closest("[aria-label]");
        ask.show(text, s.getRangeAt(0).getBoundingClientRect(), labelled ? { selector: labelled.getAttribute("aria-label") } : null);
      }, 0);
    });
    return ask;
  }

  root.CarlEgidOffice = { follow: follow, t: t, translate: translate, editor: editor, asker: asker, download: download,
                          notify: notify, downloadable: downloadable, NO_DOWNLOAD: NO_DOWNLOAD,
                          MAX_SELECTION: MAX_SELECTION };
  translate(document);
})(window);
