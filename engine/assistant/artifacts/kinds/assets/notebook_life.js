// The notebook kind (CodiCEBook), its life as an AppliCE: who may edit (the owner and an editor; anybody else reads
// and comments), saving a new version through the bridge (Ctrl+S, the Save button, and by itself after AUTOSAVE_MS without typing),
// the unsaved draft kept per viewer (the storage capability) and offered back after a crash, the newer-version
// notice, comments on a cell, the contents list and the language of a notebook that has no code yet.
// Without the bridge (the exported page opened alone) Save downloads notebook.ipynb.
// A new CodiCEBook (metadata.codicebook_untitled, or still called "Untitled CodiCEBook") asks for its name at the
// first Save by hand; the autosave never asks, and keeps the mark until the owner names it.
(function (root) {
  "use strict";
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender, nb = root.CodiCEBook;
  var model = nb.model, page = document.querySelector(".nb");
  var DRAFT_KEY = "codicebook-draft", DRAFT_MS = 1200, AUTOSAVE_MS = 20000, MAX_DRAFT = 60000;
  var g = root.carlegid && typeof root.carlegid.publish === "function" ? root.carlegid : null;
  var dirty = false, saving = false, lastSaved = 0, pending = 0, base = "", draftTimer = 0, saveTimer = 0, threads = {};
  var status = document.querySelector(".nb-status"), dot = document.querySelector(".nb-unsaved");
  var saveButton = document.querySelector('[data-act="save"]'), saveBox = document.querySelector(".nb-save");
  var UNTITLED = "codicebook_untitled", MAX_NAME = 120, naming = false, heading = document.querySelector(".nb-top h1");

  // the hash of the version the page was loaded with (or last saved): a draft is offered back only on it
  var original = model.serialize();
  function baseHash() { if (!base) { base = kit.hash(original); original = ""; } return base; }

  function say(text) { if (status) status.textContent = text; }
  function markDirty(value) {
    dirty = value;
    if (dot) { dot.classList.toggle("on", dirty); dot.title = dirty ? t("Unsaved changes") : ""; }
    if (dirty) say(t("Unsaved changes"));
  }

  // ----- saving ----------------------------------------------------------------------------------------------
  function download(text) {
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "application/x-ipynb+json" }));
    link.download = "notebook.ipynb";
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
  }
  function save(title) {
    clearTimeout(saveTimer);
    if (saving || !dirty || (naming && !title)) return Promise.resolve(null);
    var text = model.serialize();
    if (!g) {
      download(text);
      model.commit();
      markDirty(false);
      say(t("Downloaded {name} (open it in CarlEgid to save versions)", { name: "notebook.ipynb" }));
      return Promise.resolve(null);
    }
    saving = true;
    say(t("Saving…"));
    var change = { files: { "notebook.ipynb": text }, label: "Edited in the page" };
    if (title) change.title = title;
    return Promise.resolve(g.publish(change)).then(function (answer) {
      saving = false;
      if (title) named(title);
      lastSaved = answer && answer.version ? answer.version : lastSaved;
      model.commit();
      base = kit.hash(text);
      markDirty(false);
      if (pending) { var heard = pending; pending = 0; newer(heard); }
      nb.emit("saved", answer);                                         // notebook_kernel.js: its runs are kept now
      say(lastSaved ? t("Saved as version {version}", { version: lastSaved }) : t("Saved"));
      if (g.storage) Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; });
      return answer;
    }).catch(function (error) {
      saving = false;
      if (pending) { var heard = pending; pending = 0; newer(heard); }
      say(t("Not saved: {reason}", { reason: (error && error.message) || String(error) }));
      return null;
    });
  }
  // ----- the name, asked at the first Save by hand ------------------------------------------------------------
  function untitled() {
    if (!g) return false;
    if (model.getNotebookMeta(UNTITLED) === true) return true;
    return !!heading && heading.textContent.trim() === t("Untitled {kind}", { kind: "CodiCEBook" });
  }
  // the file name the export gives it (base.slug: letters, digits, _ and -, at most 80)
  function fileName(name) {
    var stem = name.replace(/[^\p{L}\p{N}_\-]+/gu, "_").replace(/^_+|_+$/g, "").slice(0, 80);
    return (stem || "notebook") + ".ipynb";
  }
  // the first heading of the first Markdown cell, else nothing
  function suggested() {
    for (var i = 0; i < model.cells.length; i++) {
      if (model.type(i) !== "markdown") continue;
      var line = model.source(i).split("\n").map(function (row) { return row.trim(); })
        .filter(function (row) { return /^#{1,6}\s+\S/.test(row); })[0];
      if (line) return line.replace(/^#{1,6}\s+/, "").slice(0, MAX_NAME);
    }
    return "";
  }
  function named(title) {
    if (heading) heading.textContent = title;
    document.title = title;
  }
  function askName() {
    return new Promise(function (resolve) {
      var shade = R.el("div", "nb-name");
      var card = R.el("form", "nb-name-card");
      card.setAttribute("role", "dialog");
      card.setAttribute("aria-modal", "true");
      var head = R.el("h2", "", t("Name this CodiCEBook"));
      head.id = "nb-name-head";
      card.setAttribute("aria-labelledby", head.id);
      var label = R.el("label", "nb-name-label", t("Name"));
      var input = R.el("input");
      input.type = "text";
      input.maxLength = MAX_NAME;
      input.value = suggested();
      input.setAttribute("autocomplete", "off");
      label.appendChild(input);
      var file = R.el("p", "nb-name-file");
      var note = R.el("p", "nb-name-note", t("Python, Julia and R notebooks are all .ipynb files: the language is written inside the file."));
      var row = R.el("div", "nb-name-actions");
      var ok = R.el("button", "primary", t("Save"));
      ok.type = "submit";
      var cancel = R.el("button", "", t("Cancel"));
      cancel.type = "button";
      row.appendChild(cancel);
      row.appendChild(ok);
      [head, label, file, note, row].forEach(function (node) { card.appendChild(node); });
      shade.appendChild(card);
      function show() {
        var name = input.value.trim();
        file.textContent = t("Saved as the file {file}", { file: fileName(name) });
        ok.disabled = !name;
      }
      function done(value) {
        shade.remove();
        document.removeEventListener("keydown", escape, true);
        if (saveButton) saveButton.focus();
        resolve(value);
      }
      function escape(event) { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); done(null); } }
      input.addEventListener("input", show);
      card.addEventListener("submit", function (event) {
        event.preventDefault();
        var name = input.value.trim().replace(/\s+/g, " ").slice(0, MAX_NAME);
        if (name) done(name);
      });
      cancel.addEventListener("click", function () { done(null); });
      shade.addEventListener("mousedown", function (event) { if (event.target === shade) done(null); });
      document.addEventListener("keydown", escape, true);
      show();
      document.body.appendChild(shade);
      input.focus();
      input.select();
    });
  }
  // Save by hand (the button, Ctrl+S): a CodiCEBook not named yet asks for its name first
  function saveByHand() {
    if (!nb.editable || naming) return;
    nb.leave();
    if (!untitled()) { save(); return; }
    naming = true;
    clearTimeout(saveTimer);
    askName().then(function (name) {
      naming = false;
      if (!name) { say(t("Unsaved changes")); return; }
      model.setNotebookMeta(UNTITLED, undefined);
      markDirty(true);
      save(name);
    });
  }
  function writeDraft() {
    if (!dirty || !g || !g.storage) return;
    model.digest = baseHash();
    var draft = model.draft();
    if (JSON.stringify(draft).length > MAX_DRAFT) return;           // too large to keep: the autosave covers it
    Promise.resolve(g.storage.set(DRAFT_KEY, draft)).catch(function () { return null; });
  }
  nb.on("changed", function () {
    markDirty(true);
    clearTimeout(draftTimer);
    draftTimer = setTimeout(writeDraft, DRAFT_MS);
    clearTimeout(saveTimer);
    if (g) saveTimer = setTimeout(save, AUTOSAVE_MS);
    scheduleContents();
  });
  if (saveButton) saveButton.addEventListener("click", saveByHand);
  document.addEventListener("keydown", function (event) {
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === "s" || event.key === "S")) {
      event.preventDefault();
      saveByHand();
    }
  });
  root.addEventListener("beforeunload", function (event) { if (dirty) { writeDraft(); event.preventDefault(); event.returnValue = ""; } });
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden" && dirty) writeDraft(); });

  // ----- bars: a draft to restore, a newer version ---------------------------------------------------------
  function bar(text, actions) {
    var node = R.el("div", "nb-bar");
    node.setAttribute("role", "alertdialog");
    node.appendChild(R.el("span", "", text));
    actions.forEach(function (action, index) {
      var b = R.el("button", index === 0 ? "primary" : "", action[0]);
      b.type = "button";
      b.addEventListener("click", function () { node.remove(); action[1](); });
      node.appendChild(b);
    });
    var anchor = document.querySelector(".nb-layout");
    anchor.parentNode.insertBefore(node, anchor);
    return node;
  }
  function reloadPage() { if (g && typeof g.refresh === "function") g.refresh(); else root.location.reload(); }
  function newer(version) {
    if (typeof version === "number" && version <= lastSaved) return;                  // our own save
    if (!dirty) { reloadPage(); return; }
    bar(t("There is a newer version"), [[t("Reload"), function () { dirty = false; reloadPage(); }], [t("Keep my changes"), function () {}]]);
  }
  root.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== root.parent || !data || data.carlegid !== 1 || data.event !== "version") return;
    if (saving) { pending = Math.max(pending, Number(data.version) || 0); return; }   // decided when the save answers
    newer(data.version);
  });

  function offerDraft() {
    if (!g || !g.storage) return;
    Promise.resolve(g.storage.get(DRAFT_KEY)).then(function (answer) {
      var draft = kit.found(answer);
      if (!draft || !draft.cells) return;
      if (draft.digest !== baseHash()) { Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; }); return; }
      bar(t("Unsaved changes from your last visit"), [
        [t("Restore"), function () { model.digest = baseHash(); if (model.applyDraft(draft)) { nb.rebuild(); nb.emit("changed", { structure: true }); } }],
        [t("Discard"), function () { Promise.resolve(g.storage.delete(DRAFT_KEY)).catch(function () { return null; }); }]
      ]);
    }).catch(function () { return null; });
  }

  // ----- the language of a notebook without code ------------------------------------------------------------
  var picker = document.querySelector(".nb-lang"), kernelName = document.querySelector(".nb-kernel-name");
  function showLanguage() {
    if (!picker) return;
    picker.hidden = !(nb.editable && model.codeless());
    Array.prototype.forEach.call(picker.querySelectorAll("button"), function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === model.language));
    });
  }
  if (picker) picker.addEventListener("click", function (event) {
    var chosen = event.target.closest("[data-lang]");
    if (!chosen || !model.setLanguage(chosen.getAttribute("data-lang"))) return;
    if (kernelName) kernelName.textContent = model.kernel.display_name;
    page.setAttribute("data-language", model.language);
    for (var i = 0; i < model.cells.length; i++) nb.refresh(i);
    showLanguage();
    nb.emit("changed", { language: model.language });
  });
  nb.on("changed", showLanguage);

  // ----- comments on a cell ---------------------------------------------------------------------------------
  function anchorKey(thread) {
    var selector = thread && thread.anchor && thread.anchor.selector || "";
    var found = /^\[data-cell="([^"]+)"\]$/.exec(selector);
    return found ? found[1] : "";
  }
  function drawThreads() {
    Array.prototype.forEach.call(document.querySelectorAll(".nb-cell"), function (section) {
      var key = section.getAttribute("data-cell"), list = threads[key] || [], box = section.querySelector(".nb-threads");
      Array.prototype.forEach.call(box.querySelectorAll(".nb-thread"), function (node) { node.remove(); });
      list.forEach(function (thread) {
        var first = thread.comments && thread.comments[0];
        if (!first) return;
        var item = R.el("div", "nb-thread" + (thread.resolved ? " is-resolved" : ""));
        item.appendChild(R.el("b", "", first.author_name || "CarlEgid"));
        item.appendChild(document.createTextNode(first.body));
        if (thread.comments.length > 1) item.appendChild(R.el("span", "nb-replies", "+" + (thread.comments.length - 1)));
        box.insertBefore(item, box.querySelector(".nb-ask"));
      });
      var button = section.querySelector(".nb-comment");
      if (!button) return;
      button.hidden = false;
      var badge = button.querySelector(".nb-badge");
      var open = list.filter(function (thread) { return !thread.resolved; }).length;
      if (open && !badge) { badge = R.el("span", "nb-badge"); button.appendChild(badge); }
      if (badge) { badge.textContent = String(open); badge.hidden = !open; }
    });
  }
  function loadThreads() {
    if (!g || !g.comments) return Promise.resolve();
    return Promise.resolve(g.comments.list()).then(function (answer) {
      threads = {};
      (Array.isArray(answer) ? answer : (answer && answer.threads) || []).forEach(function (thread) {
        var key = anchorKey(thread);
        if (key) (threads[key] = threads[key] || []).push(thread);
      });
      drawThreads();
    }).catch(function () { return null; });
  }
  nb.on("comment", function (index) {
    var section = document.querySelector('.nb-cell[data-cell="' + nb.anchorOf(index) + '"]');
    if (!section || !g || !g.comments) return;
    var box = section.querySelector(".nb-threads"), form = box.querySelector(".nb-ask");
    if (form) { form.remove(); return; }
    form = R.el("div", "nb-ask");
    var area = document.createElement("textarea");
    area.placeholder = t("Write a comment");
    area.setAttribute("aria-label", t("Comment on this cell"));
    var row = R.el("div"), send = R.el("button", "primary", t("Send")), cancel = R.el("button", "", t("Cancel"));
    send.type = cancel.type = "button";
    row.appendChild(cancel);
    row.appendChild(send);
    form.appendChild(area);
    form.appendChild(row);
    box.appendChild(form);
    area.focus();
    cancel.addEventListener("click", function () { form.remove(); });
    function submit() {
      var body = area.value.trim();
      if (!body) return;
      var at = nb.indexOf(section), anchor = nb.anchorOf(at);
      var line = (model.source(at).split("\n").filter(function (l) { return l.trim(); })[0] || "").slice(0, 80);
      send.disabled = true;
      Promise.resolve(g.comments.create(body, { anchor: { selector: '[data-cell="' + anchor + '"]', label: t("Cell {n}", { n: at + 1 }), text: line } }))
        .then(function () { form.remove(); return loadThreads(); })
        .catch(function (error) { send.disabled = false; nb.toast((error && error.message) || String(error)); });
    }
    send.addEventListener("click", submit);
    area.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); submit(); }
      if (event.key === "Escape") { event.preventDefault(); form.remove(); }
    });
  });

  // ----- the contents (the headings of the text cells), on a wide window -------------------------------------
  var contents = document.querySelector(".nb-contents"), contentsTimer = 0, watcher = null;
  function drawContents() {
    if (!contents) return;
    var list = contents.querySelector("ol"), found = [];
    Array.prototype.forEach.call(document.querySelectorAll(".nb-cell .nb-md"), function (box) { found = found.concat(R.headings(box)); });
    page.classList.toggle("has-contents", found.length >= 3);
    list.textContent = "";
    if (watcher) watcher.disconnect();
    if (found.length < 3) return;
    var links = {};
    found.forEach(function (heading) {
      var item = R.el("li", "lv" + Math.min(heading.level, 3)), link = R.el("a", "", heading.text);
      link.href = "#" + heading.id;
      link.addEventListener("click", function (event) {
        event.preventDefault();
        var target = document.getElementById(heading.id);
        if (target) target.scrollIntoView({ behavior: kit.reduced() ? "auto" : "smooth", block: "start" });
      });
      links[heading.id] = link;
      item.appendChild(link);
      list.appendChild(item);
    });
    if (!root.IntersectionObserver) return;
    watcher = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting || !links[entry.target.id]) return;
        Object.keys(links).forEach(function (id) { links[id].classList.toggle("on", id === entry.target.id); });
      });
    }, { rootMargin: "-90px 0px -70% 0px" });
    found.forEach(function (heading) { var node = document.getElementById(heading.id); if (node) watcher.observe(node); });
  }
  function scheduleContents() { clearTimeout(contentsTimer); contentsTimer = setTimeout(drawContents, 400); }
  nb.on("leave", scheduleContents);

  // ----- who edits -------------------------------------------------------------------------------------------
  function start(editable) {
    nb.setEditable(editable);
    if (saveBox) saveBox.hidden = !editable;
    var note = document.querySelector(".nb-readonly");
    if (note) note.hidden = editable;
    showLanguage();
    if (editable) offerDraft();
  }
  nb.save = save;
  nb.on("built", function () {
    setTimeout(baseHash, 1500);                         // off the first paint; frees the copy of the text
    drawContents();
    loadThreads();
    if (!g) { start(true); return; }
    // the owner and an account it is shared with as an editor edit; the others read and comment
    var asked = typeof g.capabilities === "function" ? g.capabilities() : null;
    Promise.resolve(asked).then(function (info) {
      start(!!info && (info.role === "owner" || info.role === "editor" || !!(info.viewer && info.viewer.is_owner)));
    }).catch(function () { start(false); });
  });
})(window);
