// The in-page editor's shared core (kinds/edit_kit.py): loaded only for the owner or an editor (assets/edit_boot.js),
// it gives a small kind (quiz, timeline, tracker, code, form, dashboard) what the document and the CodiCEBook editors
// have: an Edit button, an editing bar (Undo, Redo, the status, the unsaved dot, Save, Done), Save and Ctrl+S, an
// autosave AUTOSAVE_MS after the last change, the draft kept per viewer (the storage capability) and offered back on
// the next visit, the newer-version notice, and the publish through the runtime bridge. Without the bridge (the page
// opened alone) Save downloads the source file and says so; where the frame starts no download it says that instead.
//
//   CarlEgidEdit.mount(spec) -> ed     spec: {name, model, files(model) -> {path: text | null}, draw(host, model, ed),
//                                      view: [elements hidden while editing], live: true to keep them shown beside
//                                      the editor (redrawn by spec.update(model)), empty: true to open at once,
//                                      undo / redo: the kind's own history (a code editor), check(model) -> null
//                                      or {key, message}: Done waits for that part to be complete or deleted,
//                                      hold() -> true: the autosave waits (a source that does not draw yet),
//                                      saved(files): after a publish, the files it sent}
//   ed.model                           the data being edited (replaced by undo / redo / a restored draft)
//   ed.changed(key)                    after a change: history (changes with the same key in a row are one step),
//                                      the dot, the draft, the autosave, spec.update
//   ed.redraw(focusKey)                spec.draw again; the focus goes back to [data-k=focusKey] (or where it was)
//   ed.t, ed.el, ed.button, ed.field, ed.area, ed.tools(...), ed.say   helpers; text always goes in as text
// It never builds markup from text.
(function (root) {
  "use strict";
  var AUTOSAVE_MS = 20000, DRAFT_MS = 1200, HISTORY = 200, MERGE_MS = 1500, MAX_DRAFT = 400000;
  var NO_DOWNLOAD = "Download is not available in this preview: open the AppliCE on its own page";
  var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
  var own = (root.CarlEgidEditTexts || {})[lang] || {}, pageTexts = {};
  try {
    var island = document.getElementById("carlegid-texts");
    pageTexts = (island ? JSON.parse(island.textContent || "{}") : {})[lang] || {};
  } catch (error) { pageTexts = {}; }
  function t(text, params) {
    var out = own[text] || pageTexts[text] || text;
    return out.replace(/\{(\w+)\}/g, function (whole, name) {
      return params && Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole;
    });
  }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function hash(text) {
    var h = 2166136261, s = String(text);
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return h.toString(36);
  }
  function bridge() { return root.carlegid && typeof root.carlegid.publish === "function" ? root.carlegid : null; }
  function downloadable() {
    var g = root.carlegid;
    if (g && g.downloads === false) return false;
    return !/(^#|&)carlegid-downloads=off(?=&|$)/.test(root.location.hash || "");
  }
  function download(name, text) {
    if (!downloadable()) return false;
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    link.download = name;
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
    return true;
  }
  function button(label, cls, run, title) {
    var b = el("button", cls || "", label);
    b.type = "button";
    if (title) { b.title = title; b.setAttribute("aria-label", title); }
    if (run) b.addEventListener("click", run);
    return b;
  }
  // a labelled input: {label, value, key, type, placeholder, onInput(value, node)}
  function field(options, tag) {
    var wrap = el("label", "ce-field" + (options.cls ? " " + options.cls : ""));
    if (options.label) wrap.appendChild(el("span", "ce-label", options.label));
    var input = el(tag || "input");
    if (!tag || tag === "input") input.type = options.type || "text";
    input.value = options.value === undefined || options.value === null ? "" : String(options.value);
    if (options.key) input.setAttribute("data-k", options.key);
    if (options.placeholder) input.placeholder = options.placeholder;
    if (options.max) input.maxLength = options.max;
    if (options.onInput) input.addEventListener("input", function () { options.onInput(input.value, input); });
    if (tag === "textarea") { input.rows = options.rows || 2; autosize(input); input.addEventListener("input", function () { autosize(input); }); }
    wrap.appendChild(input);
    return wrap;
  }
  function area(options) { return field(options, "textarea"); }
  function autosize(node) {
    requestAnimationFrame(function () { node.style.height = "auto"; node.style.height = Math.min(node.scrollHeight + 2, 420) + "px"; });
  }
  // the item buttons: move up / down, duplicate, delete ({up, down, copy, remove, name})
  function itemTools(options) {
    var box = el("span", "ce-itools");
    if (options.up) { var up = button("↑", "ce-icon", options.up, t("Move up")); up.disabled = !!options.first; box.appendChild(up); }
    if (options.down) { var down = button("↓", "ce-icon", options.down, t("Move down")); down.disabled = !!options.last; box.appendChild(down); }
    if (options.copy) box.appendChild(button("⧉", "ce-icon", options.copy, t("Duplicate")));
    if (options.remove) box.appendChild(button("✕", "ce-icon ce-danger", options.remove, t("Delete")));
    return box;
  }

  function mount(spec) {
    var g = bridge();
    var original = JSON.stringify(spec.model), base = hash(original);
    var history = [original], at = 0, lastKey = "", lastTime = 0, revision = 0, savedRevision = 0;
    var dirty = false, saving = false, savedAny = false, lastSaved = 0, pending = 0, editing = false;
    var draftTimer = 0, saveTimer = 0, gone = {}, newerBar = null;
    var views = (spec.view || []).filter(Boolean);
    var DRAFT_KEY = "ce-draft-" + spec.name;

    var bar = el("div", "ce-bar");
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", t("Edit"));
    var editButton = button("✎ " + t("Edit"), "ce-edit-btn", function () { open(); });
    var tools = el("span", "ce-tools");
    tools.hidden = true;
    var heading = el("strong", "ce-heading", t("Editing"));
    var undoButton = button("↶", "ce-icon", function () { undo(); }, t("Undo"));
    var redoButton = button("↷", "ce-icon", function () { redo(); }, t("Redo"));
    var status = el("span", "ce-status");
    status.setAttribute("aria-live", "polite");
    var dot = el("span", "ce-dot");
    dot.setAttribute("aria-hidden", "true");
    var saveButton = button(t("Save"), "ce-save", function () { save(); });
    var doneButton = button(t("Done"), "ce-done", function () { done(); });
    [heading, undoButton, redoButton, status, dot, saveButton, doneButton].forEach(function (node) { tools.appendChild(node); });
    bar.appendChild(editButton);
    bar.appendChild(tools);
    var host = el("div", "ce-host ce-" + spec.name);
    host.hidden = true;
    document.body.insertBefore(host, document.body.firstChild);
    document.body.insertBefore(bar, host);

    var ed = { model: JSON.parse(original), host: host, t: t, el: el, button: button, field: field, area: area,
               tools: itemTools, say: say, autosize: autosize, changed: changed, redraw: redraw, save: save,
               isEditing: function () { return editing; }, open: function () { open(); }, bridge: g };

    function say(text) { status.textContent = text; }
    function markDirty(value) {
      dirty = value;
      dot.classList.toggle("on", dirty);
      dot.title = dirty ? t("Unsaved changes") : "";
      if (dirty) say(t("Unsaved changes"));
    }
    function buttons() {
      if (spec.undo) return;
      undoButton.disabled = at <= 0;
      redoButton.disabled = at >= history.length - 1;
    }

    // ----- history -------------------------------------------------------------------------------------------
    function changed(key) {
      var snapshot = spec.undo ? "" : JSON.stringify(ed.model), now = Date.now();   // a kind with its own history
      if (!spec.undo && snapshot !== history[at]) {
        history = history.slice(0, at + 1);
        if (key && key === lastKey && now - lastTime < MERGE_MS && at > 0) history[at] = snapshot;
        else { history.push(snapshot); at = history.length - 1; }
        if (history.length > HISTORY) { history.shift(); at -= 1; }
        lastKey = key || "";
        lastTime = now;
      }
      revision += 1;
      touched();
    }
    function touched() {
      markDirty(true);
      buttons();
      if (spec.update) spec.update(ed.model);
      clearTimeout(draftTimer);
      draftTimer = setTimeout(writeDraft, DRAFT_MS);
      clearTimeout(saveTimer);
      if (g) saveTimer = setTimeout(function () { if (!(spec.hold && spec.hold())) save(); }, AUTOSAVE_MS);
    }
    function jump(to) {
      if (to < 0 || to >= history.length || to === at) return;
      at = to;
      lastKey = "";
      ed.model = JSON.parse(history[at]);
      revision += 1;
      redraw();
      touched();
    }
    function undo() { if (spec.undo) { spec.undo(); return; } jump(at - 1); }
    function redo() { if (spec.redo) { spec.redo(); return; } jump(at + 1); }

    function redraw(focusKey) {
      var active = document.activeElement, key = focusKey || (active && host.contains(active) ? active.getAttribute("data-k") : "");
      var start = null, end = null;
      if (!focusKey && active && typeof active.selectionStart === "number") { try { start = active.selectionStart; end = active.selectionEnd; } catch (e) { start = null; } }
      var scroll = host.scrollTop, page = root.scrollY;
      host.textContent = "";
      spec.draw(host, ed.model, ed);
      host.scrollTop = scroll;
      if (root.scrollY !== page) root.scrollTo(root.scrollX, page);
      if (!key) return;
      var target = host.querySelector('[data-k="' + key.replace(/["\\]/g, "\\$&") + '"]');
      if (!target) return;
      target.focus({ preventScroll: !focusKey });
      if (focusKey && target.scrollIntoView) target.scrollIntoView({ block: "nearest" });
      if (start !== null && typeof target.setSelectionRange === "function") { try { target.setSelectionRange(start, end); } catch (e) { /* not a text box */ } }
    }

    // ----- open / leave ----------------------------------------------------------------------------------------
    function open() {
      if (editing) return;
      editing = true;
      document.body.classList.add("ce-editing");
      document.body.classList.toggle("ce-live", !!spec.live);
      if (!spec.live) views.forEach(function (node) { node.setAttribute("data-ce-hidden", ""); });
      editButton.hidden = true;
      tools.hidden = false;
      host.hidden = false;
      buttons();
      redraw();
      if (spec.update) spec.update(ed.model);
      var first = host.querySelector("[data-first], input, textarea, select, button");
      if (first) first.focus({ preventScroll: true });
      if (spec.opened) spec.opened();
    }
    function leave() {
      editing = false;
      document.body.classList.remove("ce-editing", "ce-live");
      views.forEach(function (node) { node.removeAttribute("data-ce-hidden"); });
      editButton.hidden = false;
      tools.hidden = true;
      host.hidden = true;
      if (spec.closed) spec.closed();
      editButton.focus({ preventScroll: true });
      if (g && savedAny) reloadPage();                     // the page drawn again from the saved version
    }
    function done() {
      var problem = spec.check ? spec.check(ed.model) : null;      // {key, message}: a part not complete yet
      if (problem) { redraw(problem.key); say(problem.message); return; }
      if (!dirty) { leave(); return; }
      save().then(function (answer) { if (answer || !g) leave(); });
    }

    // ----- saving ----------------------------------------------------------------------------------------------
    function save() {
      clearTimeout(saveTimer);
      if (saving) return Promise.resolve(null);
      if (spec.flush) spec.flush();
      var files = spec.files(ed.model), sent = {};
      Object.keys(files).forEach(function (path) { if (files[path] !== null || !gone[path]) sent[path] = files[path]; });
      if (!g) {
        var name = Object.keys(sent).filter(function (path) { return sent[path] !== null; })[0];
        if (!download(name, sent[name])) { say(t(NO_DOWNLOAD)); return Promise.resolve(null); }
        markDirty(false);
        say(t("Downloaded {name} (open it in CarlEgid to save versions)", { name: name }));
        return Promise.resolve(null);
      }
      saving = true;
      var started = revision;
      say(t("Saving…"));
      return Promise.resolve(g.publish({ files: sent, label: t("Edited in the page") })).then(function (answer) {
        saving = false;
        savedAny = true;
        Object.keys(sent).forEach(function (path) { gone[path] = sent[path] === null; });
        lastSaved = answer && answer.version ? answer.version : lastSaved;
        savedRevision = started;
        if (spec.saved) spec.saved(sent);
        markDirty(revision !== savedRevision);
        say(lastSaved ? t("Saved as version {version}", { version: lastSaved }) : t("Saved"));
        if (g.storage && !dirty) Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; });
        if (pending) { var heard = pending; pending = 0; newer(heard); }
        return answer || {};
      }).catch(function (error) {
        saving = false;
        say(t("Not saved: {reason}", { reason: (error && error.message) || String(error) }));
        if (pending) { var heard = pending; pending = 0; newer(heard); }
        return null;
      });
    }
    function writeDraft() {
      if (!dirty || !g || !g.storage) return;
      var draft = { base: base, model: ed.model };
      if (JSON.stringify(draft).length > MAX_DRAFT) return;
      Promise.resolve(g.storage.set(DRAFT_KEY, draft)).catch(function () { return null; });
    }

    // ----- bars: a draft to restore, a newer version -------------------------------------------------------------
    function notice(text, actions) {
      var node = el("div", "ce-notice");
      node.setAttribute("role", "alertdialog");
      node.appendChild(el("span", "", text));
      actions.forEach(function (action, index) {
        node.appendChild(button(action[0], index === 0 ? "ce-primary" : "", function () { node.remove(); action[1](); }));
      });
      bar.parentNode.insertBefore(node, bar.nextSibling);
      return node;
    }
    function reloadPage() {
      var b = root.carlegid;
      if (b && typeof b.refresh === "function") b.refresh(); else root.location.reload();
    }
    function newer(version) {
      if (typeof version === "number" && version <= lastSaved) return;              // our own save
      if (!dirty) { reloadPage(); return; }
      if (newerBar) newerBar.remove();
      newerBar = notice(t("There is a newer version"), [[t("Reload"), function () { dirty = false; reloadPage(); }],
                                                        [t("Keep my changes"), function () { newerBar = null; }]]);
    }
    root.addEventListener("message", function (event) {
      var data = event.data;
      if (event.source !== root.parent || !data || data.carlegid !== 1 || data.event !== "version") return;
      if (saving) { pending = Math.max(pending, Number(data.version) || 0); return; }
      newer(data.version);
    });
    function offerDraft() {
      if (!g || !g.storage) return;
      Promise.resolve(g.storage.get(DRAFT_KEY)).then(function (answer) {
        var draft = answer && typeof answer === "object" && "found" in answer ? (answer.found ? answer.value : null) : answer;
        if (!draft || !draft.model) return;
        if (draft.base !== base || JSON.stringify(draft.model) === original) {
          Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; });
          return;
        }
        notice(t("Unsaved changes from your last visit"), [
          [t("Restore"), function () { ed.model = draft.model; open(); changed("restore"); redraw(); }],
          [t("Discard"), function () { Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; }); }]]);
      }).catch(function () { return null; });
    }

    // ----- keys --------------------------------------------------------------------------------------------------
    document.addEventListener("keydown", function (event) {
      var ctrl = (event.ctrlKey || event.metaKey) && !event.altKey;
      if (!ctrl) return;
      var key = event.key.toLowerCase();
      if (key === "s") { event.preventDefault(); event.stopPropagation(); if (editing || dirty) save(); return; }
      if (!editing || spec.undo) return;
      if (key === "z" && !event.shiftKey) { event.preventDefault(); event.stopPropagation(); undo(); }
      else if ((key === "z" && event.shiftKey) || key === "y") { event.preventDefault(); event.stopPropagation(); redo(); }
    }, true);
    // the page's own keys (a quiz's 1-9, a timeline's arrows) stay with the page, not with the editor
    host.addEventListener("keydown", function (event) {
      if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
        var item = event.target.closest("[data-ce-move]");
        if (item && item.ceMove) { event.preventDefault(); item.ceMove(event.key === "ArrowUp" ? -1 : 1); }
      }
      event.stopPropagation();
    });
    bar.addEventListener("keydown", function (event) { event.stopPropagation(); });
    root.addEventListener("beforeunload", function (event) { if (dirty) { writeDraft(); event.preventDefault(); event.returnValue = ""; } });
    document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden" && dirty) writeDraft(); });

    buttons();
    if (spec.empty) open();
    offerDraft();
    return ed;
  }

  root.CarlEgidEdit = { mount: mount, t: t, el: el, hash: hash, data: root.CarlEgidEditData };
})(window);
