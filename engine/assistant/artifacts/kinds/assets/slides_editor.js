// The slides kind, the editor in the page: the thumbnail strip (select, drag to reorder, Alt+arrows, add, duplicate,
// delete), the slide being edited (click a title, a text, a quote to type in it; a small toolbar for bold, italic,
// lists, alignment and text size), layouts, images (the artifact's own files, or one from this computer), speaker
// notes, theme and accent colour, undo / redo; Save (Ctrl+S) writes slides.md (or slides.json for a JSON deck)
// through window.carlegid.publish (assets/office.js). Selected text offers "Ask CarlEgid"; Present / Presenter view
// open assets/slides_show.js. Text the user types or pastes goes in as text, never as markup.
(function () {
  "use strict";
  var Office = window.CarlEgidOffice, Model = window.CarlEgidSlideModel, Show = window.CarlEgidSlideShow;
  var t = Office.t;
  var MAX_IMAGE_BYTES = 4 * 1024 * 1024, MAX_IMAGE_SIDE = 1600, HISTORY = 100, TYPING_MS = 700;
  var data = JSON.parse(document.getElementById("carlegid-source").textContent || "{}");
  var rootBox = document.querySelector(".sl-root"), bar = rootBox.querySelector(".sl-bar");
  var strip = rootBox.querySelector(".sl-thumbs"), canvas = rootBox.querySelector(".sl-canvas");
  var notesEdit = rootBox.querySelector(".sl-notes-edit"), live = rootBox.querySelector(".sl-live");
  var deckBox = rootBox.querySelector(".deck");
  var deck = Model.create(data), at = 0, past = [], future = [], typingTimer = 0, dragFrom = -1, pop = null;

  window.CarlEgidAssets.watch(document.body);

  // the regions' HTML of the engine's render, taken from the deck's own sections
  Array.prototype.forEach.call(deckBox.querySelectorAll(":scope > .slide"), function (section, index) {
    var slide = deck.slides[index];
    if (!slide) return;
    section.querySelectorAll("[data-region]").forEach(function (node) {
      if (node.getAttribute("data-region") !== "image") slide.html[node.getAttribute("data-region")] = node.innerHTML;
    });
    var notes = section.querySelector(".notes");
    slide.notesHtml = notes ? notes.innerHTML : "";
    section.querySelectorAll(":scope > .sl-objects > .sl-obj").forEach(function (node, at) {     // charts, shapes
      if (slide.objects && slide.objects[at]) slide.objects[at].html = node.outerHTML;
    });
  });
  if (!deck.slides.length) deck.slides.push(Model.blank("title"));

  function placeholder(name) { return t((data.placeholders || {})[name] || (name === "image" ? "Click to add an image" : "Click to add text")); }
  function slideLabel(number) { return t("Slide {number}", { number: number }); }
  function say(text) { live.textContent = text; }

  // ----- Markdown of what the user edited ----------------------------------------------------------------------
  var parser = document.implementation.createHTMLDocument("");       // inert: nothing in it runs or loads
  function markdownOf(html, inline) {
    var box = parser.createElement("div");
    box.innerHTML = html || "";
    var text = window.CarlEgidMarkdown.fromNode(box).trim();
    return inline ? text.replace(/\s*\n+\s*/g, " ").replace(/\\$/, "") : text;
  }
  function settle() {
    var inline = Model.INLINE();
    deck.slides.forEach(function (slide) {
      Object.keys(slide.stale).forEach(function (name) {
        if (name === "notes") slide.notes = markdownOf(slide.notesHtml, false);
        else slide.md[name] = markdownOf(slide.html[name], !!inline[name]);
      });
      slide.stale = {};
    });
  }
  function files() {
    settle();
    if (deck.format === "json") return { "slides.json": JSON.stringify(Model.toJSON(deck), null, 2) + "\n" };
    return { "slides.md": Model.toMarkdown(deck) };
  }
  var editor = Office.editor({ files: files, label: t("Edited in the slides"), status: bar.querySelector(".office-status"),
                               dot: bar.querySelector(".office-dot") });

  // ----- history -----------------------------------------------------------------------------------------------
  function snapshot() { return JSON.stringify({ deck: deck, at: at }); }
  function remember() { past.push(snapshot()); if (past.length > HISTORY) past.shift(); future = []; paintUndo(); }
  function restore(text) { var saved = JSON.parse(text); deck = saved.deck; at = saved.at; changed(true); }
  function undo() { flushTyping(); if (past.length) { future.push(snapshot()); restore(past.pop()); } paintUndo(); }
  function redo() { if (future.length) { past.push(snapshot()); restore(future.pop()); } paintUndo(); }
  function paintUndo() {
    bar.querySelector('[data-act="undo"]').disabled = !past.length;
    bar.querySelector('[data-act="redo"]').disabled = !future.length;
  }
  var typingSnapshot = null;
  function typing() {
    if (typingSnapshot === null) typingSnapshot = snapshot();
    clearTimeout(typingTimer);
    typingTimer = setTimeout(flushTyping, TYPING_MS);
  }
  function flushTyping() {
    clearTimeout(typingTimer);
    if (typingSnapshot === null) return;
    past.push(typingSnapshot); typingSnapshot = null; future = [];
    if (past.length > HISTORY) past.shift();
    paintUndo();
    paintStrip();
    syncDeck();
  }

  // ----- painting ----------------------------------------------------------------------------------------------
  function current() { return deck.slides[at]; }
  function applyTheme() {
    rootBox.className = rootBox.className.replace(/\bsl-theme-[\w-]+/g, "").trim() + " sl-theme-" + deck.theme;
    if (deck.accent) {
      rootBox.style.setProperty("--sl-accent", deck.accent);
      rootBox.style.setProperty("--sl-on-accent", onColour(deck.accent));
    } else {
      rootBox.style.removeProperty("--sl-accent");
      rootBox.style.removeProperty("--sl-on-accent");
    }
    bar.querySelector('[data-act="theme"]').value = deck.theme;
    var accent = bar.querySelector('[data-act="accent"]');
    accent.value = deck.accent || getComputedStyle(rootBox).getPropertyValue("--sl-accent").trim() || "#ae5630";
  }
  function onColour(hex) {
    var h = hex.replace("#", "");
    if (h.length === 3) h = h.split("").map(function (c) { return c + c; }).join("");
    var lin = [0, 2, 4].map(function (i) { var c = parseInt(h.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); });
    var l = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    return (l + 0.05) / 0.05 > 1.05 / (l + 0.05) ? "#1a1714" : "#ffffff";
  }
  function thumb(slide, index) {
    var item = document.createElement("li");
    item.className = "sl-thumb-item" + (index === at ? " current" : "");
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", index === at ? "true" : "false");
    item.setAttribute("draggable", "true");
    item.tabIndex = index === at ? 0 : -1;
    item.setAttribute("data-index", String(index));
    var number = document.createElement("span");
    number.className = "sl-thumb-number";
    number.textContent = String(index + 1);
    var frame = document.createElement("div");
    frame.className = "sl-thumb";
    var section = Model.element(document, slide, index, { slideLabel: slideLabel });
    section.classList.add("current");
    section.setAttribute("aria-hidden", "true");
    frame.appendChild(section);
    item.setAttribute("aria-label", section.getAttribute("aria-label"));
    var tools = document.createElement("span");
    tools.className = "sl-thumb-tools";
    tools.appendChild(toolButton("duplicate", t("Duplicate slide"), "⎘"));
    tools.appendChild(toolButton("delete", t("Delete slide"), "×"));
    item.append(number, frame, tools);
    return item;
  }
  function toolButton(action, label, glyph) {
    var made = document.createElement("button");
    made.type = "button";
    made.setAttribute("data-thumb-act", action);
    made.title = label;
    made.setAttribute("aria-label", label);
    made.textContent = glyph;
    return made;
  }
  function paintStrip() {
    strip.textContent = "";
    deck.slides.forEach(function (slide, index) { strip.appendChild(thumb(slide, index)); });
  }
  function paintCanvas() {
    canvas.textContent = "";
    var slide = current();
    var section = Model.element(document, slide, at, { editable: true, placeholder: placeholder, slideLabel: slideLabel });
    section.classList.add("current", "editing");
    canvas.appendChild(section);
    notesEdit.innerHTML = slide.notesHtml || "";
    notesEdit.setAttribute("data-ph", t("Click to add speaker notes"));
    bar.querySelector('[data-act="layout"]').value = slide.layout;
    ["left", "center", "right"].forEach(function (side) {
      bar.querySelector('[data-act="align-' + side + '"]').setAttribute("aria-pressed", slide.align === side ? "true" : "false");
    });
    bar.querySelector('[data-act="smaller"]').disabled = slide.size <= -2;
    bar.querySelector('[data-act="larger"]').disabled = slide.size >= 3;
    bar.querySelector('[data-act="delete"]').disabled = deck.slides.length <= 1;
  }
  function syncDeck() {          // the deck's sections (printing, the page's text) follow the edits
    deckBox.textContent = "";
    deck.slides.forEach(function (slide, index) { deckBox.appendChild(Model.element(document, slide, index, { slideLabel: slideLabel })); });
  }
  function changed(structural) {
    applyTheme();
    paintStrip();
    paintCanvas();
    syncDeck();
    editor.changed();
    if (structural) paintUndo();
  }
  function select(index, focusThumb) {
    flushTyping();
    at = Math.min(Math.max(index, 0), deck.slides.length - 1);
    paintStrip();
    paintCanvas();
    if (focusThumb) { var item = strip.children[at]; if (item) item.focus(); }
  }

  // ----- slide operations ---------------------------------------------------------------------------------------
  function edit(change) { flushTyping(); remember(); change(); changed(true); }
  function add(layout) { edit(function () { deck.slides.splice(at + 1, 0, Model.blank(layout)); at += 1; }); }
  function duplicate(index) { edit(function () { deck.slides.splice(index + 1, 0, Model.copy(deck.slides[index])); at = index + 1; }); }
  function remove(index) {
    if (deck.slides.length <= 1) { say(t("A deck keeps one slide")); return; }
    edit(function () { deck.slides.splice(index, 1); at = Math.min(index, deck.slides.length - 1); });
    say(t("Slide deleted"));
  }
  function move(from, to) {
    if (to < 0 || to >= deck.slides.length || from === to) return;
    edit(function () { var slide = deck.slides.splice(from, 1)[0]; deck.slides.splice(to, 0, slide); at = to; });
    say(t("Moved to position {number}", { number: to + 1 }));
  }

  // ----- the slide's regions ------------------------------------------------------------------------------------
  canvas.addEventListener("input", function (event) {
    var region = event.target.closest("[data-region]");
    if (!region) return;
    typing();
    var name = region.getAttribute("data-region");
    current().html[name] = region.innerHTML;
    current().stale[name] = true;
    editor.changed();
  });
  notesEdit.addEventListener("input", function () {
    typing();
    current().notesHtml = notesEdit.innerHTML;
    current().stale.notes = true;
    editor.changed();
  });
  function pastePlain(event) {
    event.preventDefault();
    var text = (event.clipboardData || window.clipboardData).getData("text/plain");
    var region = event.target.closest && event.target.closest("[data-region]");
    if (region && Model.INLINE()[region.getAttribute("data-region")]) text = text.replace(/\s*\n+\s*/g, " ");
    document.execCommand("insertText", false, text);
  }
  canvas.addEventListener("paste", pastePlain);
  notesEdit.addEventListener("paste", pastePlain);
  canvas.addEventListener("drop", function (event) { event.preventDefault(); });
  canvas.addEventListener("keydown", function (event) {
    var region = event.target.closest("[data-region]");
    if (region && event.key === "Enter" && Model.INLINE()[region.getAttribute("data-region")]) event.preventDefault();
    if (region && event.key === "Escape") { region.blur(); var item = strip.children[at]; if (item) item.focus(); }
  });
  canvas.addEventListener("click", function (event) {
    var figure = event.target.closest('[data-region="image"]');
    if (figure) imagePicker(figure);
  });
  canvas.addEventListener("keydown", function (event) {
    var figure = event.target.closest('[data-region="image"]');
    if (figure && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); imagePicker(figure); }
  });
  function focusedRegion() {
    var node = document.activeElement;
    return node && canvas.contains(node) && node.closest("[data-region]") ? node.closest("[data-region]") : null;
  }
  function command(name) {
    var region = focusedRegion();
    if (!region) return;
    if ((name === "insertUnorderedList" || name === "insertOrderedList") && Model.INLINE()[region.getAttribute("data-region")]) return;
    document.execCommand(name, false, null);
    region.dispatchEvent(new Event("input", { bubbles: true }));
  }

  // ----- popovers (add a slide with a layout, choose an image) ------------------------------------------------
  function closePop() { if (pop) { pop.remove(); pop = null; } }
  function popover(anchor, fill) {
    closePop();
    pop = document.createElement("div");
    pop.className = "sl-pop";
    pop.setAttribute("role", "dialog");
    fill(pop);
    rootBox.appendChild(pop);
    var r = anchor.getBoundingClientRect();
    pop.style.top = Math.min(r.bottom + 6 + window.scrollY, window.innerHeight - pop.offsetHeight - 8) + "px";
    pop.style.left = Math.max(8, Math.min(r.left, document.documentElement.clientWidth - pop.offsetWidth - 8)) + "px";
    var first = pop.querySelector("button, input");
    if (first) first.focus();
  }
  function popButton(label, onClick, cls) {
    var made = document.createElement("button");
    made.type = "button";
    made.textContent = label;
    if (cls) made.className = cls;
    made.addEventListener("click", onClick);
    return made;
  }
  function layoutMenu(anchor) {
    popover(anchor, function (box) {
      box.classList.add("sl-layouts");
      bar.querySelectorAll('[data-act="layout"] option').forEach(function (option) {
        var choice = popButton(option.textContent, function () { closePop(); add(option.value); }, "sl-layout-choice");
        var sketch = document.createElement("span");
        sketch.className = "sl-sketch";
        sketch.setAttribute("data-layout", option.value);
        sketch.innerHTML = "<i></i><i></i><i></i>";
        choice.prepend(sketch);
        box.appendChild(choice);
      });
    });
  }
  function setImage(src, alt) {
    edit(function () {
      var slide = current();
      if (slide.layout !== "image-text") Model.setLayout(slide, "image-text");
      slide.image = src;
      slide.image_alt = alt || "";
    });
  }
  function readImage(file) {
    return new Promise(function (resolve, reject) {
      if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type)) { reject(new Error(t("Not an image"))); return; }
      var g = window.carlegid;
      var asset = g && g.files && typeof g.files.add === "function" ? Promise.resolve(g.files.add(file)) : Promise.reject(new Error("no files"));
      asset.then(function (made) {
        if (made && made.url) resolve(made.url); else throw new Error("no url");
      }).catch(function () {                       // no asset store for this artifact: the picture goes in the deck
        var reader = new FileReader();
        reader.onerror = function () { reject(new Error(t("Not an image"))); };
        reader.onload = function () {
          var image = new Image();
          image.onerror = function () { reject(new Error(t("Not an image"))); };
          image.onload = function () {
            var scale = Math.min(1, MAX_IMAGE_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
            var paint = document.createElement("canvas");
            paint.width = Math.max(1, Math.round(image.naturalWidth * scale));
            paint.height = Math.max(1, Math.round(image.naturalHeight * scale));
            paint.getContext("2d").drawImage(image, 0, 0, paint.width, paint.height);
            var url = paint.toDataURL(file.type === "image/png" ? "image/png" : "image/jpeg", 0.86);
            if (url.length * 0.75 > MAX_IMAGE_BYTES) url = paint.toDataURL("image/jpeg", 0.75);
            if (url.length * 0.75 > MAX_IMAGE_BYTES) reject(new Error(t("The image is too large (at most {size} MB)", { size: 4 })));
            else resolve(url);
          };
          image.src = reader.result;
        };
        reader.readAsDataURL(file);
      });
    });
  }
  function imagePicker(anchor) {
    popover(anchor, function (box) {
      box.classList.add("sl-images");
      var head = document.createElement("strong");
      head.textContent = t("Choose an image");
      box.appendChild(head);
      var alt = document.createElement("input");
      alt.type = "text";
      alt.placeholder = t("Description");
      alt.setAttribute("aria-label", t("Description"));
      alt.value = current().image_alt || "";
      if ((data.images || []).length) {
        var label = document.createElement("div");
        label.className = "sl-muted";
        label.textContent = t("Images of this AppliCE");
        var list = document.createElement("div");
        list.className = "sl-image-list";
        data.images.forEach(function (path) {
          var choice = popButton("", function () { closePop(); setImage(path, alt.value); });
          var picture = document.createElement("img");
          picture.src = path;
          picture.alt = "";
          var name = document.createElement("span");
          name.textContent = path;
          choice.append(picture, name);
          list.appendChild(choice);
        });
        box.append(label, list);
      }
      var file = document.createElement("input");
      file.type = "file";
      file.accept = "image/png,image/jpeg,image/gif,image/webp";
      file.hidden = true;
      var status = document.createElement("div");
      status.className = "sl-muted";
      file.addEventListener("change", function () {
        if (!file.files[0]) return;
        readImage(file.files[0]).then(function (src) { closePop(); setImage(src, alt.value); })
          .catch(function (error) { status.textContent = error.message; });
      });
      var actions = document.createElement("div");
      actions.className = "sl-pop-actions";
      actions.append(popButton(t("From this computer"), function () { file.click(); }, "primary"));
      if (current().image) actions.append(popButton(t("Remove image"), function () { closePop(); edit(function () { current().image = ""; }); }));
      actions.append(popButton(t("Cancel"), closePop));
      box.append(alt);
      if (current().image) {                       // shown whole (contain) or filling the frame, its edges cropped
        var fill = document.createElement("label"), check = document.createElement("input");
        fill.className = "sl-check";
        check.type = "checkbox";
        check.checked = current().fit === "cover";
        check.addEventListener("change", function () { edit(function () { current().fit = check.checked ? "cover" : "contain"; }); });
        fill.append(check, document.createTextNode(" " + t("Fill the frame (crops the edges)")));
        box.append(fill);
      }
      box.append(file, actions, status);
    });
  }
  document.addEventListener("mousedown", function (event) {
    if (pop && !pop.contains(event.target) && !event.target.closest('[data-act="add"], [data-region="image"], [data-act="image"]')) closePop();
  });

  // ----- the toolbar -------------------------------------------------------------------------------------------
  function present(presenter) {
    flushTyping();
    settle();
    Show.open({ slides: function () {
      return deck.slides.map(function (slide, index) { return Model.element(document, slide, index, { slideLabel: slideLabel }); });
    }, start: at, presenter: !!presenter, say: say, onClose: function (index) { select(index); } });
  }
  bar.addEventListener("mousedown", function (event) {
    if (event.target.closest("button") && !event.target.closest('[data-act="save"]')) event.preventDefault();    // keeps the text selection
  });
  bar.addEventListener("click", function (event) {
    var target = event.target.closest("button[data-act]");
    if (!target) return;
    var act = target.getAttribute("data-act"), slide = current();
    if (act === "undo") undo();
    else if (act === "redo") redo();
    else if (act === "add") layoutMenu(target);
    else if (act === "duplicate") duplicate(at);
    else if (act === "delete") remove(at);
    else if (act === "bold") command("bold");
    else if (act === "italic") command("italic");
    else if (act === "bullets") command("insertUnorderedList");
    else if (act === "numbers") command("insertOrderedList");
    else if (act.indexOf("align-") === 0) edit(function () { slide.align = act.slice(6); });
    else if (act === "smaller") edit(function () { slide.size = Math.max(-2, (slide.size | 0) - 1); });
    else if (act === "larger") edit(function () { slide.size = Math.min(3, (slide.size | 0) + 1); });
    else if (act === "image") imagePicker(target);
    else if (act === "accent-reset") edit(function () { deck.accent = ""; });
    else if (act === "notes") {
      var pane = rootBox.querySelector(".sl-notes-pane");
      pane.hidden = !pane.hidden;
      target.setAttribute("aria-pressed", pane.hidden ? "false" : "true");
    } else if (act === "present") present(false);
    else if (act === "presenter") present(true);
    else if (act === "save") { flushTyping(); editor.save(); }
  });
  rootBox.querySelector(".sl-add").addEventListener("click", function (event) { layoutMenu(event.currentTarget); });
  bar.querySelector('[data-act="layout"]').addEventListener("change", function (event) {
    var layout = event.target.value;
    edit(function () { Model.setLayout(current(), layout); });
  });
  bar.querySelector('[data-act="theme"]').addEventListener("change", function (event) {
    var theme = event.target.value;
    edit(function () { deck.theme = theme; });
  });
  var accentInput = bar.querySelector('[data-act="accent"]'), accentBefore = null;
  accentInput.addEventListener("input", function () {
    if (accentBefore === null) { flushTyping(); accentBefore = snapshot(); }
    deck.accent = accentInput.value;
    applyTheme();
    editor.changed();
  });
  accentInput.addEventListener("change", function () {
    if (accentBefore !== null) { past.push(accentBefore); future = []; accentBefore = null; }
    changed(true);
  });

  // ----- the strip: select, drag, keyboard ---------------------------------------------------------------------
  strip.addEventListener("click", function (event) {
    var item = event.target.closest(".sl-thumb-item");
    if (!item) return;
    var index = +item.getAttribute("data-index"), act = event.target.closest("[data-thumb-act]");
    if (act && act.getAttribute("data-thumb-act") === "duplicate") duplicate(index);
    else if (act) remove(index);
    else select(index, true);
  });
  strip.addEventListener("dblclick", function (event) {
    var item = event.target.closest(".sl-thumb-item");
    if (item) { at = +item.getAttribute("data-index"); present(false); }
  });
  strip.addEventListener("keydown", function (event) {
    var item = event.target.closest(".sl-thumb-item");
    if (!item) return;
    var key = event.key;
    if (event.altKey && (key === "ArrowUp" || key === "ArrowDown")) { move(at, at + (key === "ArrowUp" ? -1 : 1)); strip.children[at].focus(); }
    else if (key === "ArrowUp" || key === "ArrowLeft") select(at - 1, true);
    else if (key === "ArrowDown" || key === "ArrowRight") select(at + 1, true);
    else if (key === "Home") select(0, true);
    else if (key === "End") select(deck.slides.length - 1, true);
    else if (key === "Delete" || key === "Backspace") { remove(at); if (strip.children[at]) strip.children[at].focus(); }
    else if (key === "Enter") { var first = canvas.querySelector("[data-region]"); if (first) first.focus(); }
    else return;
    event.preventDefault();
  });
  strip.addEventListener("dragstart", function (event) {
    var item = event.target.closest(".sl-thumb-item");
    if (!item) return;
    dragFrom = +item.getAttribute("data-index");
    event.dataTransfer.effectAllowed = "move";
    try { event.dataTransfer.setData("text/plain", String(dragFrom)); } catch (error) { /* some browsers */ }
    item.classList.add("dragging");
  });
  function dropIndex(event) {
    var items = Array.prototype.slice.call(strip.children);
    for (var i = 0; i < items.length; i++) {
      var r = items[i].getBoundingClientRect();
      if (event.clientY < r.top + r.height / 2) return i;
    }
    return items.length;
  }
  strip.addEventListener("dragover", function (event) {
    if (dragFrom < 0) return;
    event.preventDefault();
    var target = dropIndex(event);
    Array.prototype.forEach.call(strip.children, function (item, i) {
      item.classList.toggle("drop-before", i === target);
      item.classList.toggle("drop-after", target === strip.children.length && i === strip.children.length - 1);
    });
  });
  strip.addEventListener("drop", function (event) {
    if (dragFrom < 0) return;
    event.preventDefault();
    var target = dropIndex(event), from = dragFrom;
    dragFrom = -1;
    move(from, target > from ? target - 1 : target);
  });
  strip.addEventListener("dragend", function () {
    dragFrom = -1;
    Array.prototype.forEach.call(strip.children, function (item) { item.classList.remove("dragging", "drop-before", "drop-after"); });
  });

  // ----- keys of the page, selection -> "Ask CarlEgid" ---------------------------------------------------------
  document.addEventListener("keydown", function (event) {
    if (!document.querySelector(".sl-show").hidden) return;
    var inText = event.target.closest && event.target.closest("[contenteditable], input, select, textarea");
    var mod = event.ctrlKey || event.metaKey;
    if (mod && !event.altKey && (event.key === "z" || event.key === "Z") && !inText) { event.preventDefault(); if (event.shiftKey) redo(); else undo(); }
    else if (mod && !event.altKey && (event.key === "y" || event.key === "Y") && !inText) { event.preventDefault(); redo(); }
    else if (event.key === "F5" || (mod && event.key === "Enter")) { event.preventDefault(); present(event.shiftKey); }
    else if (event.key === "Escape" && pop) closePop();
  });
  var ask = Office.asker();
  document.addEventListener("mouseup", function () {
    setTimeout(function () {
      var s = window.getSelection(), text = s && !s.isCollapsed ? s.toString().trim() : "";
      var scope = s && s.anchorNode && (s.anchorNode.nodeType === 1 ? s.anchorNode : s.anchorNode.parentElement);
      if (!text || !scope || !(canvas.contains(scope) || notesEdit.contains(scope) || document.querySelector(".sl-show-stage").contains(scope))) { ask.hide(); return; }
      var labelled = scope.closest(".slide[aria-label]") || scope.closest("[aria-label]");
      ask.show(text, s.getRangeAt(0).getBoundingClientRect(), labelled ? { selector: labelled.getAttribute("aria-label") } : null);
    }, 0);
  });

  rootBox.classList.add("sl-js");
  bar.hidden = false;
  rootBox.querySelector(".sl-work").hidden = false;
  var hash = parseInt(String(location.hash).replace("#", ""), 10);
  if (!isNaN(hash) && hash > 0) at = Math.min(hash - 1, deck.slides.length - 1);
  applyTheme();
  paintStrip();
  paintCanvas();
  paintUndo();
  window.CarlEgidSlideEditor = { deck: function () { return deck; }, files: files, select: select, add: add, move: move,
                                 remove: remove, duplicate: duplicate, present: present, undo: undo, redo: redo,
                                 edit: edit, current: current, at: function () { return at; }, say: say,
                                 slideLabel: slideLabel, canvas: canvas, bar: bar, popover: popover, closePop: closePop };
})();
