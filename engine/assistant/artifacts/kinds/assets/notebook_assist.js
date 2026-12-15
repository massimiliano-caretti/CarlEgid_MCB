// The notebook kind (CodiCEBook), the assistant in the cells: the OWNER's, only with interface.notebook_assistant on
// (the engine says so in kernel.state: `assistant`; off by default), told by notebook_kernel.js's "state" event.
//
//   nb.suggest(index, code, pos)  the completion MODEL's suggestion for the cell being edited, asked only on Ctrl+Space
//                                (notebook_editor.js): the text around the cursor, whether it is worth asking and the
//                                cache of the last answers are the VS Code extension's own lib/completion.js, carried
//                                into the page unchanged (CarlEgidCompletion); the code cells above are the text before
//                                the cell. One bridge call, carlegid.assist.complete, onto POST /api/editor/complete (the
//                                engine picks the model and pauses it when it would evict the main one or the GPU is
//                                busy: said once, in the words of completion.js). A promise of {text, model} or null.
//   a cell's "Ask CarlEgid"       explain, refactor, write tests, find bugs and, on a cell whose output is an error, fix
//                                this error: the cell's code (the part selected in its editor, if any), with the error,
//                                goes out as the bridge's selection notice with its action; the interface puts the
//                                instruction and the quote in the chat's message box, and nothing is sent by itself.
// What the model writes is invented, never what the kernel holds: the editor shows it under its own heading and colour.
(function (root) {
  "use strict";
  var g = root.carlegid && root.carlegid.assist ? root.carlegid : null;
  var nb = root.CodiCEBook, C = root.CarlEgidCompletion;
  if (!g || !nb) return;                                // the exported page, or no bridge: no assistant
  var kit = root.CarlEgidKit, t = kit.t, R = root.CodiCEBookRender, model = nb.model;
  var ACTIONS = [["explain", "Explain"], ["refactor", "Refactor"], ["tests", "Write tests"], ["bugs", "Find bugs"],
                 ["fix", "Fix this error"]];
  var PAUSED = {                                        // completion.js REASON_TEXTS, the ones a notebook can meet
    disabled: "Inline completion is disabled in the engine settings (editor_completion.enabled)",
    no_fim_model: "No installed model supports fill-in-the-middle: install a small one, e.g. ollama pull qwen2.5-coder:1.5b",
    would_evict: "Paused: the completion model would evict the model CarlEgid is using",
    busy: "Paused while the GPU is busy with an answer or a generation"
  };
  var MAX_SELECTION = 2000;
  var on = false, cache = C ? new C.CompletionCache() : null, told = {}, menu = null, opener = null;
  var SPARK = '<path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M19 15l.8 1.9 1.9.8-1.9.8L19 20.4l-.8-1.9-1.9-.8 1.9-.8z"/>';

  // ----- the model in the cell editor -------------------------------------------------------------------------
  function above(index) {
    var parts = [];
    for (var i = 0; i < index; i++) if (model.type(i) === "code" && model.source(i).trim()) parts.push(model.source(i));
    return parts.length ? parts.join("\n\n") + "\n\n" : "";
  }
  function tell(reason) {
    var said = PAUSED[reason];
    if (!said || told[reason]) return;
    told[reason] = true;
    nb.toast(t(said));
  }
  function suggest(index, code, pos) {
    if (!on || !C) return null;                         // without completion.js: the kernel's names and words only
    var head = above(index), around = C.windowAround(head + code, head.length + pos);
    if (!C.shouldComplete(around.prefix, around.suffix)) return null;
    var kept = cache.get(around.prefix, around.suffix);
    if (kept) return Promise.resolve({ text: kept, model: "" });
    return g.assist.complete(around.prefix, around.suffix, model.language).then(function (answer) {
      var text = answer && answer.completion ? String(answer.completion) : "";
      if (!text) { tell(answer && answer.reason); return null; }
      cache.put(around.prefix, around.suffix, text);
      return { text: text, model: String(answer.model || "") };
    }, function () { return null; });
  }

  // ----- a cell's code actions ----------------------------------------------------------------------------------
  function errorOf(index) {
    var outputs = (model.cell(index) || {}).outputs || [];
    for (var i = 0; i < outputs.length; i++) {
      if (outputs[i].output_type === "error") return String(outputs[i].ename || "Error") + ": " + String(outputs[i].evalue || "");
    }
    return "";
  }
  function send(index, action) {
    var picked = nb.editing() === index ? nb.selectedText() : "";
    var code = (picked.trim() ? picked : model.source(index)).trim(), error = action === "fix" ? errorOf(index) : "";
    if (!code) { nb.toast(t("Write here")); return; }
    var tail = error ? "\n\n" + error.slice(0, 600) : "";
    var anchor = { selector: '.nb-cell[data-cell="' + nb.anchorOf(index).replace(/["\\]/g, "") + '"]' };
    if (g.selection(code.slice(0, MAX_SELECTION - tail.length) + tail, anchor, action)) nb.toast(t("Sent to the chat"));
  }
  function close(back) {
    if (!menu) return;
    menu.remove();
    menu = null;
    if (opener) { opener.setAttribute("aria-expanded", "false"); if (back) opener.focus(); }
    opener = null;
  }
  var openedAt = 0;
  function open(index, button) {
    close(false);
    openedAt = Date.now();
    opener = button;
    button.setAttribute("aria-expanded", "true");
    menu = R.el("div", "nb-assist-menu");
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", t("Ask CarlEgid about this cell"));
    menu.appendChild(R.el("p", "nb-assist-head", t("Ask CarlEgid about this cell")));
    var error = errorOf(index);
    ACTIONS.forEach(function (pair) {
      if (pair[0] === "fix" && !error) return;
      var item = R.el("button", "nb-assist-item" + (pair[0] === "fix" ? " is-fix" : ""), t(pair[1]));
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.addEventListener("click", function () { close(true); send(index, pair[0]); });
      menu.appendChild(item);
    });
    menu.appendChild(R.el("p", "nb-assist-note", t("It goes into the chat's message box: nothing is sent until you send it.")));
    document.body.appendChild(menu);
    var box = button.getBoundingClientRect(), width = menu.offsetWidth;
    menu.style.top = Math.round(box.bottom + root.scrollY + 6) + "px";
    menu.style.left = Math.round(Math.max(8, Math.min(box.right - width, root.innerWidth - width - 8)) + root.scrollX) + "px";
    var first = menu.querySelector("button");
    if (first) first.focus({ preventScroll: true });      // a scroll would close the menu it just opened
  }
  document.addEventListener("keydown", function (event) {
    if (!menu || !menu.contains(document.activeElement)) return;
    event.stopPropagation();                            // the notebook's own keys (A, B, D D...) stay out of the menu
    var items = Array.prototype.slice.call(menu.querySelectorAll("button")), at = items.indexOf(document.activeElement);
    if (event.key === "Escape") { event.preventDefault(); close(true); }
    else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
    } else if (event.key === "Tab") close(false);
  }, true);
  document.addEventListener("pointerdown", function (event) {
    if (menu && !menu.contains(event.target) && event.target !== opener && !(opener && opener.contains(event.target))) close(false);
  });
  // the scroll that brings the clicked button into view lands just after the menu opens: not a reason to close it
  root.addEventListener("scroll", function () { if (Date.now() - openedAt > 250) close(false); }, { passive: true });

  function decorate(section, index) {
    if (model.type(index) !== "code" || section.querySelector('[data-act="assist"]')) return;
    var toolbar = section.querySelector(".nb-tools");
    if (!toolbar) return;
    var button = R.el("button", "nb-assist");
    button.type = "button";
    button.setAttribute("data-act", "assist");
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-label", t("Ask CarlEgid about this cell"));
    button.title = t("Ask CarlEgid about this cell");
    button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + SPARK + "</svg>";
    toolbar.insertBefore(button, toolbar.firstChild);
  }
  nb.on("assist", function (index) {
    var section = document.querySelector('.nb-cell[data-key="' + model.cells[index].key + '"]');
    var button = section && section.querySelector('[data-act="assist"]');
    if (!button) return;
    if (menu && opener === button) close(true); else open(index, button);
  });

  // ----- on, when the engine says so ----------------------------------------------------------------------------
  nb.on("state", function (state) {
    if (on || !state || !state.assistant) return;
    on = true;
    nb.suggest = suggest;
    var before = nb.decorate;
    nb.decorate = function (section, index) { if (before) before(section, index); decorate(section, index); };
    for (var i = 0; i < model.cells.length; i++) {
      var section = document.querySelector('.nb-cell[data-key="' + model.cells[i].key + '"]');
      if (section) decorate(section, i);
    }
    var keys = document.querySelector(".nb-keys");
    if (keys) keys.appendChild(R.el("span", "nb-assist-keys", " · " + t("Ctrl+Space: the kernel's names and the model's suggestion, each under its own heading")));
    document.querySelector(".nb").classList.add("has-assist");
  });
  root.CodiCEBookAssist = { suggest: suggest, isOn: function () { return on; } };
})(window);
