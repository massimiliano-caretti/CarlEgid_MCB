// The whiteboard kind, the editor's tools around the canvas (board.js hands them its state):
//   copy / cut / paste / duplicate   Ctrl+C / X / V / D and the toolbar's buttons. The copied items go to the system
//                                    clipboard as {"type": "carlegid/whiteboard", "items": [...]} (so another
//                                    whiteboard pastes them) where the browser lets the page write it, and always to
//                                    the page's own clipboard; a paste lands 20 px further each time; a pasted text
//                                    becomes a text, a pasted picture a picture
//   pictures                         the Picture button (or I) picks a file, a picture can be pasted or dropped
//                                    (picture_files.js: the AppliCE's asset store, else carried in the board)
//   style                            the Style panel: stroke and fill swatches for the selection and what comes next
//   help                             the shortcuts (the ? button or key)
(function (root) {
  "use strict";
  var MARK = "carlegid/whiteboard", STEP = 20, MAX_PLACED = 480, MAX_ITEMS = 5000;
  var TYPES = root.CarlEgidPictures.TYPES;
  var KINDS = ["pen", "rect", "ellipse", "line", "arrow", "note", "text", "image"];

  function attach(api) {
    var t = api.t, clip = null, pasted = { text: "", count: 0 };
    var stylePanel = document.querySelector(".board-style"), helpPanel = document.querySelector(".board-help");
    var picker = document.querySelector(".board-file");
    var styleButton = document.querySelector('[data-act="style"]'), helpButton = document.querySelector('[data-act="help"]');

    // ----- copy, cut, paste, duplicate ---------------------------------------------------------------------------
    function picked() { return api.selected().map(api.find).filter(Boolean); }
    function payload() {
      var items = picked();
      return items.length ? JSON.stringify({ type: MARK, items: JSON.parse(JSON.stringify(items)) }) : "";
    }
    // the items given new ids (a copied group a new group), moved by (dx, dy); an end attached to an item not among
    // them comes free
    function cloned(items, dx, dy) {
      var ids = {}, groups = {};
      items.forEach(function (item) { ids[item.id] = api.nextId(); });
      return items.map(function (item) {
        var copy = JSON.parse(JSON.stringify(item));
        copy.id = ids[item.id];
        if (copy.points) copy.points = copy.points.map(function (p) { return [p[0] + dx, p[1] + dy]; });
        else { copy.x += dx; copy.y += dy; }
        ["from", "to"].forEach(function (end) { if (copy[end]) { if (ids[copy[end]]) copy[end] = ids[copy[end]]; else delete copy[end]; } });
        if (copy.group) copy.group = groups[copy.group] = groups[copy.group] || "g" + api.nextId();     // a group of its own
        return copy;
      });
    }
    function place(items) {
      var board = api.board(), room = MAX_ITEMS - board.items.length;
      items = items.slice(0, Math.max(0, room));
      if (!items.length) return;
      api.remember();
      items.forEach(function (item) { board.items.push(item); });
      api.changed();
      api.select(items.map(function (item) { return item.id; }));
    }
    function copy(event) {
      var text = payload();
      if (!text) return false;
      clip = text;
      pasted = { text: text, count: 0 };
      if (event && event.clipboardData) { event.clipboardData.setData("text/plain", text); event.preventDefault(); }
      else if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).catch(function () { /* the page's own clipboard is enough */ });
      api.say(t("Copied"));
      return true;
    }
    function cut(event) { if (copy(event)) api.removeSelected(); }
    function duplicate() {
      var items = picked();
      if (items.length) place(cloned(items, STEP, STEP));
    }
    // an item another page put on the clipboard: a known type with its numbers (board.py checks it all again on save)
    function usable(i) {
      if (!i || typeof i !== "object" || KINDS.indexOf(i.type) < 0 || typeof i.id !== "string") return false;
      if (i.points) return Array.isArray(i.points) && i.points.every(function (p) { return Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]); });
      if (!(isFinite(i.x) && isFinite(i.y) && isFinite(i.w) && isFinite(i.h))) return false;
      return i.type !== "image" || /^(data:image\/(png|jpeg|gif|webp);base64,|\/a\/)/.test(String(i.src || ""));
    }
    function items(text) {
      try {
        var value = JSON.parse(text);
        return value && value.type === MARK && Array.isArray(value.items) ? value.items.filter(usable) : null;
      } catch (error) { return null; }
    }
    // what the clipboard holds: board items, a picture file, else a plain text (a new text item)
    function pasteText(text) {
      var found = text ? items(text) : null;
      if (found && found.length) {
        pasted.count = pasted.text === text ? pasted.count + 1 : 1;
        pasted.text = text;
        place(cloned(found, STEP * pasted.count, STEP * pasted.count));
        return true;
      }
      if (text && text.trim()) {
        var at = api.centre();
        place([{ id: api.nextId(), type: "text", color: api.colourInput.value, width: 2, x: Math.round(at.x), y: Math.round(at.y), w: 160, h: 34, text: text.slice(0, 5000), size: 24 }]);
        return true;
      }
      return false;
    }
    function paste(event) {
      var data = event && event.clipboardData;
      if (data) {
        var files = Array.prototype.filter.call(data.files || [], function (f) { return TYPES.test(f.type); });
        event.preventDefault();
        if (files.length) { addPicture(files[0], api.centre()); return; }
        if (pasteText(data.getData("text/plain"))) return;
      }
      if (!clip || !pasteText(clip)) api.say(t("Nothing to paste"));
    }
    function pasteButton() {                         // no paste event: the system clipboard when readable
      var reading = navigator.clipboard && navigator.clipboard.readText ? navigator.clipboard.readText() : Promise.reject(new Error("no clipboard"));
      function fallback(text) {                    // the page's own copy first, unless the clipboard holds items
        var done = (items(text || "") && pasteText(text)) || (clip && pasteText(clip)) || pasteText(text || "");
        if (!done) api.say(t("Nothing to paste"));
      }
      reading.then(fallback, function () { fallback(""); });
    }
    function editable(target) {
      var tag = target && target.tagName;
      return tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || (target && target.isContentEditable);
    }
    // Ctrl+C / X / V: the browser's clipboard events; where none comes (no clipboard for the frame), the page's own
    var waiting = null;
    function heard(event, run) {
      waiting = null;
      if (!editable(event.target) && !document.querySelector(".board-editor")) run(event);
    }
    document.addEventListener("copy", function (event) { heard(event, copy); });
    document.addEventListener("cut", function (event) { heard(event, cut); });
    document.addEventListener("paste", function (event) { heard(event, paste); });
    function expect(run) {
      var token = waiting = {};
      setTimeout(function () { if (waiting === token) { waiting = null; run(null); } }, 50);
    }

    // ----- pictures ----------------------------------------------------------------------------------------------
    function addPicture(file, at) {
      return root.CarlEgidPictures.read(file, t).then(function (picture) {
        var scale = Math.min(1, MAX_PLACED / Math.max(picture.width, picture.height, 1));
        var w = Math.max(8, Math.round(picture.width * scale)), h = Math.max(8, Math.round(picture.height * scale));
        place([{ id: api.nextId(), type: "image", color: "#2a2520", width: 2, x: Math.round(at.x - w / 2), y: Math.round(at.y - h / 2), w: w, h: h, src: picture.src }]);
      }).catch(function (error) { api.say((error && error.message) || t("Not an image")); });
    }
    picker.addEventListener("change", function () {
      var file = picker.files && picker.files[0];
      picker.value = "";
      if (file) addPicture(file, api.centre());
    });
    function pick() { picker.click(); }
    api.stage.addEventListener("dragover", function (event) {
      if (!event.dataTransfer || Array.prototype.indexOf.call(event.dataTransfer.types || [], "Files") < 0) return;
      event.preventDefault();
      api.stage.classList.add("dropping");
    });
    api.stage.addEventListener("dragleave", function () { api.stage.classList.remove("dropping"); });
    api.stage.addEventListener("drop", function (event) {
      api.stage.classList.remove("dropping");
      var file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      if (!file) return;
      event.preventDefault();
      addPicture(file, api.toWorld(event.clientX, event.clientY));
    });

    // ----- style and help panels ---------------------------------------------------------------------------------
    function open(panel, button) {
      var opening = panel.hidden;
      close();
      if (!opening) return;
      panel.hidden = false;
      button.setAttribute("aria-expanded", "true");
      var r = button.getBoundingClientRect(), width = panel.offsetWidth;
      panel.style.top = (r.bottom + root.scrollY + 6) + "px";
      panel.style.left = Math.max(8, Math.min(r.left + root.scrollX, root.scrollX + document.documentElement.clientWidth - width - 8)) + "px";
      var first = panel.querySelector("button");
      if (first) first.focus();
    }
    function close() {
      [[stylePanel, styleButton], [helpPanel, helpButton]].forEach(function (pair) {
        if (pair[0] && !pair[0].hidden) { pair[0].hidden = true; pair[1].setAttribute("aria-expanded", "false"); }
      });
    }
    styleButton.addEventListener("click", function () { open(stylePanel, styleButton); update(); });
    helpButton.addEventListener("click", function () { open(helpPanel, helpButton); });
    helpPanel.querySelector('[data-act="help-close"]').addEventListener("click", function () { close(); helpButton.focus(); });
    stylePanel.addEventListener("click", function (event) {
      var swatch = event.target.closest(".swatch");
      if (!swatch) return;
      if (swatch.hasAttribute("data-fill")) {
        var fill = swatch.getAttribute("data-fill");
        api.style.fill = fill;
        api.restyle(function (i) { if (i.type === "rect" || i.type === "ellipse") i.fill = fill; });
      } else {
        var stroke = swatch.getAttribute("data-stroke");
        api.colourInput.value = stroke;
        api.restyle(function (i) { if (i.type !== "image" && i.type !== "note") i.color = stroke; });
      }
      update();
    });
    document.addEventListener("pointerdown", function (event) {
      if (event.target.closest && !event.target.closest(".board-pop, [data-act=style], [data-act=help]")) close();
    });
    // the swatches show the selection's colours (else what comes next)
    function update() {
      var first = picked()[0], fill = first && first.fill ? first.fill : api.style.fill, stroke = first && first.type !== "note" && first.type !== "image" ? first.color : api.colourInput.value;
      stylePanel.querySelectorAll("[data-fill]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-fill").toLowerCase() === String(fill).toLowerCase())); });
      stylePanel.querySelectorAll("[data-stroke]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-stroke").toLowerCase() === String(stroke).toLowerCase())); });
    }
    function keydown(event) {
      var key = String(event.key).toLowerCase();
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && (key === "c" || key === "x" || key === "v")) {
        expect(key === "c" ? copy : key === "x" ? cut : paste);
        return true;
      }
      if (event.ctrlKey || event.metaKey || event.altKey) return false;
      if (event.key === "?") { open(helpPanel, helpButton); event.preventDefault(); return true; }
      if (event.key === "Escape" && (!stylePanel.hidden || !helpPanel.hidden)) { close(); return true; }
      if (key === "i") { pick(); return true; }
      return false;
    }
    document.querySelectorAll('[data-act="copy"], [data-act="paste"], [data-act="duplicate"], [data-act="image"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var act = button.getAttribute("data-act");
        if (act === "copy") copy(null);
        else if (act === "paste") pasteButton();
        else if (act === "duplicate") duplicate();
        else pick();
      });
    });
    return { copy: copy, cut: cut, paste: paste, duplicate: duplicate, addPicture: addPicture, close: close, update: update, keydown: keydown };
  }

  root.CarlEgidBoardTools = { attach: attach };
})(window);
