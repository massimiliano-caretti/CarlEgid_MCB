// The slides kind, presenting: the deck full window (keys, buttons, swipe), the notes under the slide (N), full
// screen (F) and the presenter view (P): a second window with the current and the next slide, the notes, a timer
// and the clock, or the same split in this page when no window may open. Slides are already-safe HTML (the engine's
// render, or the editor's own copy of it): this script only copies and moves them.
//
//   CarlEgidSlideShow.open({slides: () => [section], start, onClose(index), presenter: bool, say(text)})
//   CarlEgidSlideShow.keyAction(key, count, digits) -> {go: index | "next" | "prev" | "first" | "last"} | {wait: digits}
//                                                    | {toggle: "notes" | "full" | "presenter" | "laser" | "exit"} | null
// The laser pointer (L or its button): a red dot follows the mouse or the finger over the slide, the cursor hidden;
// while it is on, a click or a tap on the slide points instead of going on (keys, swipe and the bar still move).
//   CarlEgidSlideShow.standalone()   the exported page: the deck's own sections, a Present button
// The second window: a sandboxed page cannot reach into a window it opens (each has its own opaque origin), so the
// window is a small page of its own (a blob: address with this file's presenterView and the page's styles) that
// shows what the deck posts to it ({carlegidSlides: 1, state}) and posts back the keys and buttons pressed; each side
// takes messages only from the other window. No window (a blocked popup, no answer within 2 s): the split view here.
// Motion (kinds/slides_motion.py): a slide with data-transition comes in faded, slid or zoomed over the one before
// (from the left going back); its elements with data-build come in one per step (a click, a key, a swipe on), in
// their data-build-at order, data-build-each a paragraph (a list's item) at a time, then its charts and shapes; going
// back takes the last one away, and a slide reached going back shows whole. prefers-reduced-motion: the same steps,
// nothing moves. Only the presentation plays them: the deck, its print and its pictures show every slide whole.
//   CarlEgidSlideShow.steps(section) -> [element]   what comes in, in order
(function (root) {
  "use strict";
  var office = root.CarlEgidOffice || { t: function (text, params) {
    return text.replace(/\{(\w+)\}/g, function (all, name) { return params && name in params ? params[name] : all; });
  } };
  var t = office.t;
  var DIGIT_WAIT_MS = 600, READY_WAIT_MS = 2000;
  var PRESENTER_LABELS = ["Next", "Notes", "Pause", "Resume", "Previous slide", "Next slide", "Reset the timer", "Exit",
                          "Presenter view"];

  // the key handling, pure (node tests): digits jump (a deck of 10 or more slides waits for a second digit)
  function keyAction(key, count, digits) {
    if (/^[0-9]$/.test(key)) {
      var typed = (digits || "") + key;
      if (typed === "0") return null;
      var jump = parseInt(typed, 10);
      if (count < 10 || typed.length >= String(count).length) return { go: Math.min(jump, count) - 1 };
      return { wait: typed };
    }
    if (key === "Enter" && digits) return { go: Math.min(parseInt(digits, 10), count) - 1 };
    if (key === "ArrowRight" || key === "ArrowDown" || key === "PageDown" || key === " " || key === "Spacebar" || key === "Enter") return { go: "next" };
    if (key === "ArrowLeft" || key === "ArrowUp" || key === "PageUp" || key === "Backspace") return { go: "prev" };
    if (key === "Home") return { go: "first" };
    if (key === "End") return { go: "last" };
    if (key === "n" || key === "N") return { toggle: "notes" };
    if (key === "f" || key === "F") return { toggle: "full" };
    if (key === "p" || key === "P" || key === "s" || key === "S") return { toggle: "presenter" };
    if (key === "l" || key === "L") return { toggle: "laser" };
    if (key === "Escape" || key === "Esc") return { toggle: "exit" };
    return null;
  }
  function steps(section) {
    var out = [], regions = Array.prototype.slice.call(section.querySelectorAll(".slide-inner > [data-build]"));
    regions.sort(function (a, b) { return (+a.getAttribute("data-build-at") || 0) - (+b.getAttribute("data-build-at") || 0); });
    regions.forEach(function (node) {
      var parts = [];
      if (node.hasAttribute("data-build-each")) {
        Array.prototype.forEach.call(node.children, function (child) {
          if (/^[OU]L$/.test(child.tagName)) Array.prototype.push.apply(parts, child.children);
          else parts.push(child);
        });
      }
      (parts.length ? parts : [node]).forEach(function (part) { part.setAttribute("data-fx", node.getAttribute("data-build")); out.push(part); });
    });
    Array.prototype.forEach.call(section.querySelectorAll(".sl-objects > [data-build]"), function (node) {
      node.setAttribute("data-fx", node.getAttribute("data-build"));
      out.push(node);
    });
    return out;
  }
  function still() { return !!(root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  function clock(seconds) {
    var minutes = Math.floor(seconds / 60), hours = Math.floor(minutes / 60);
    var two = function (n) { return String(n).padStart(2, "0"); };
    return (hours ? hours + ":" + two(minutes % 60) : two(minutes)) + ":" + two(seconds % 60);
  }

  // The presenter view's markup and painting. Self-contained (no outside name): it also runs in the second window,
  // where it is this function's own source. send(message) gets {type: "key", key} | {type: "timer", action}.
  function presenterView(doc, host, labels, send) {
    function make(tag, cls, text) {
      var node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text) node.textContent = text;
      return node;
    }
    function action(label, message, cls) {
      var made = make("button", cls || "", label);
      made.type = "button";
      made.addEventListener("click", function () { send(message); });
      return made;
    }
    host.textContent = "";
    var head = make("header", "sl-pv-head"), count = make("strong"), wall = make("span");
    head.append(count, wall);
    var main = make("div", "sl-pv-main"), current = make("div", "sl-pv-current"), side = make("div", "sl-pv-side");
    var next = make("div", "sl-pv-next"), notes = make("div", "sl-pv-notes");
    side.append(make("div", "sl-pv-label", labels.Next), next, make("div", "sl-pv-label", labels.Notes), notes);
    main.append(current, side);
    var foot = make("footer", "sl-pv-foot"), time = make("span", "sl-pv-time");
    var pause = action(labels.Pause, { type: "timer", action: "pause" });
    foot.append(action("‹ " + labels["Previous slide"], { type: "key", key: "ArrowLeft" }),
                action(labels["Next slide"] + " ›", { type: "key", key: "ArrowRight" }, "primary"), time, pause,
                action(labels["Reset the timer"], { type: "timer", action: "reset" }),
                action(labels.Exit, { type: "key", key: "p" }));
    host.append(head, main, foot);
    function slide(box, html, empty) {
      box.innerHTML = html || "";             // the deck's own, already-safe slide markup
      var section = box.querySelector(".slide");
      if (section) section.classList.add("current");
      if (!html && empty) box.append(make("p", "sl-muted", empty));
    }
    return { paint: function (state) {
      host.className = "sl-presenter " + (state.theme || "");
      if (state.style) host.setAttribute("style", state.style); else host.removeAttribute("style");
      count.textContent = state.count;
      wall.textContent = state.wall;
      time.textContent = state.time;
      pause.textContent = state.paused ? labels.Resume : labels.Pause;
      slide(current, state.current, "");
      slide(next, state.next, state.end);
      notes.innerHTML = state.notes || "";
      if (!state.notes) notes.append(make("p", "sl-muted", state.noNotes));
    } };
  }

  // what runs in the second window (its own source is put in the window's page)
  function remote(win, view, labels) {
    var doc = win.document, opener = win.opener;
    function send(message) { message.carlegidSlides = 1; if (opener) opener.postMessage(message, "*"); }
    var painter = view(doc, doc.body.appendChild(doc.createElement("div")), labels, send);
    win.addEventListener("message", function (event) {
      if (event.source !== opener || !event.data || event.data.carlegidSlides !== 1 || !event.data.state) return;
      doc.title = event.data.state.title || doc.title;
      painter.paint(event.data.state);
    });
    doc.addEventListener("keydown", function (event) {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      send({ type: "key", key: event.key });
    });
    send({ type: "ready" });
  }

  function windowPage(labels) {
    var css = Array.prototype.map.call(document.querySelectorAll("style"), function (node) { return node.textContent; }).join("\n");
    var json = JSON.stringify(labels).replace(/</g, "\\u003c");
    var theme = document.documentElement.getAttribute("data-theme");
    return "<!doctype html><html" + (theme ? " data-theme=\"" + theme.replace(/[^a-z]/g, "") + "\"" : "") +
      "><head><meta charset=\"utf-8\"><title>" + labels["Presenter view"].replace(/[<&]/g, "") + "</title><style>" +
      css.replace(/<\/style/gi, "<\\/style") + "</style></head><body class=\"sl-pv-window\"><script>(" + remote.toString() +
      ")(window, " + presenterView.toString() + ", " + json + ");<\/script></body></html>";
  }

  function open(options) {
    var shell = document.querySelector(".sl-show");
    var stage = shell.querySelector(".sl-show-stage"), notesBox = shell.querySelector(".sl-show-notes");
    var counter = shell.querySelector(".sl-show-count"), bar = shell.querySelector(".sl-progress-bar");
    var live = shell.querySelector(".sl-show-live"), deckRoot = document.querySelector(".sl-root");
    var slides = options.slides(), at = Math.min(Math.max(options.start || 0, 0), Math.max(slides.length - 1, 0));
    var digits = "", digitTimer = 0, touchX = null, plan = [], built = 0, moveTimer = 0, MOVE_MS = 520;
    var popup = null, popupReady = false, readyTimer = 0, address = "", split = null, ticker = 0;
    var started = Date.now(), paused = 0, pausedAt = 0;
    var labels = {};
    PRESENTER_LABELS.forEach(function (label) { labels[label] = t(label); });

    function elapsed() { return Math.max(0, Math.floor(((pausedAt || Date.now()) - started - paused) / 1000)); }
    function show(box, slide, direction) {
      var leaving = Array.prototype.slice.call(box.children);
      var made = slide ? slide.cloneNode(true) : null, kind = made && made.getAttribute("data-transition");
      clearTimeout(moveTimer);
      if (!made || !kind || !direction || !leaving.length || still()) {
        box.textContent = "";
        if (made) box.appendChild(made);
      } else {                        // the transition: the new slide over the old one, which goes when it is done
        leaving.forEach(function (old) {
          old.className = old.className.replace(/\bsl-(?:tr|out)-\w+|\bsl-back\b/g, "").trim() + " sl-leaving sl-out-" + kind + (direction < 0 ? " sl-back" : "");
          old.setAttribute("aria-hidden", "true");
        });
        made.classList.add("sl-tr-" + kind);
        if (direction < 0) made.classList.add("sl-back");
        box.appendChild(made);
        moveTimer = setTimeout(function () {
          leaving.forEach(function (old) { old.remove(); });
          made.classList.remove("sl-tr-" + kind, "sl-back");
        }, MOVE_MS);
      }
      if (!made) return null;
      made.classList.add("current");
      made.removeAttribute("aria-hidden");
      return made;
    }
    function stepTo(count, animate) {        // the slide's first `count` steps in, the others waiting
      built = Math.max(0, Math.min(count, plan.length));
      plan.forEach(function (node, index) {
        node.classList.toggle("sl-wait", index >= built);
        node.classList.toggle("sl-in", animate && index === built - 1 && !still());
      });
    }
    function notesHtml(slide) {
      var notes = slide && slide.querySelector(".notes");
      return notes && notes.textContent.trim() ? notes.innerHTML : "";
    }
    function fillNotes() {
      var html = notesHtml(slides[at]);
      notesBox.innerHTML = html;
      if (!html) { var none = document.createElement("p"); none.className = "sl-muted"; none.textContent = t("No notes for this slide"); notesBox.appendChild(none); }
    }
    function state() {
      var now = new Date();
      return { count: t("Slide {number} of {count}", { number: at + 1, count: slides.length }),
               wall: String(now.getHours()).padStart(2, "0") + ":" + String(now.getMinutes()).padStart(2, "0"),
               time: t("Elapsed") + " " + clock(elapsed()), paused: !!pausedAt,
               current: slides[at] ? slides[at].outerHTML : "", next: slides[at + 1] ? slides[at + 1].outerHTML : "",
               notes: notesHtml(slides[at]), end: t("End of the deck"), noNotes: t("No notes for this slide"),
               theme: deckRoot.className.replace(/\bsl-root\b|\bsl-js\b|\bsl-export\b/g, "").trim(),
               style: deckRoot.getAttribute("style") || "", title: t("Presenter view") };
    }
    function paintPresenter() {
      if (split) split.paint(state());
      if (popup && popupReady) {
        try { popup.postMessage({ carlegidSlides: 1, state: state() }, "*"); } catch (error) { endPresenter(); }
      }
    }
    function paint(direction) {
      var shown = direction === undefined ? stage.lastElementChild : show(stage, slides[at], direction);
      if (direction !== undefined) { plan = shown ? steps(shown) : []; stepTo(direction < 0 ? plan.length : 0, false); }
      counter.textContent = (at + 1) + " / " + slides.length;
      bar.style.width = (slides.length > 1 ? at / (slides.length - 1) * 100 : 100) + "%";
      live.textContent = t("Slide {number} of {count}", { number: at + 1, count: slides.length });
      if (!notesBox.hidden) fillNotes();
      paintPresenter();
    }
    function go(target) {
      if (target === "next" && built < plan.length) { stepTo(built + 1, true); paintPresenter(); return; }
      if (target === "prev" && built > 0) { stepTo(built - 1, false); paintPresenter(); return; }
      var next = target === "next" ? at + 1 : target === "prev" ? at - 1 : target === "first" ? 0
        : target === "last" ? slides.length - 1 : target;
      next = Math.min(Math.max(next, 0), slides.length - 1);
      if (next === at && (target === "next" || target === "prev")) return;
      var direction = target === "prev" ? -1 : next < at ? -2 : 1;          // -1: back a step, the slide whole
      at = next;
      paint(direction === -2 ? 1 : direction);
    }

    // ----- the presenter view --------------------------------------------------------------------------------
    function timer(action) {
      if (action === "pause") {
        if (pausedAt) { paused += Date.now() - pausedAt; pausedAt = 0; } else pausedAt = Date.now();
      } else if (action === "reset") { started = Date.now(); paused = 0; pausedAt = pausedAt ? Date.now() : 0; }
      paintPresenter();
    }
    function fromPresenter(message) {
      if (message.type === "timer") timer(message.action);
      else if (message.type === "key") handle(message.key);
    }
    function onMessage(event) {
      if (!popup || event.source !== popup || !event.data || event.data.carlegidSlides !== 1) return;
      if (event.data.type === "ready") { popupReady = true; clearTimeout(readyTimer); paintPresenter(); return; }
      fromPresenter(event.data);
    }
    function splitHere() {
      shell.classList.add("split");
      var host = document.createElement("div");
      shell.appendChild(host);
      split = presenterView(document, host, labels, fromPresenter);
      if (options.say) options.say(t("The popup was blocked: the presenter view opens here"));
      paintPresenter();
    }
    function endPresenter() {
      clearInterval(ticker); clearTimeout(readyTimer);
      if (popup) { try { popup.close(); } catch (error) { /* gone */ } }
      if (address) { URL.revokeObjectURL(address); address = ""; }
      popup = null; popupReady = false;
      if (split) { shell.classList.remove("split"); var host = shell.querySelector(".sl-presenter"); if (host) host.remove(); split = null; }
    }
    function togglePresenter() {
      if (popup || split) { endPresenter(); paint(); return; }
      if (!options.noPopup) {
        address = URL.createObjectURL(new Blob([windowPage(labels)], { type: "text/html" }));
        try { popup = root.open(address, "carlegid-presenter", "popup=yes,width=1180,height=740"); } catch (error) { popup = null; }
      }
      if (popup) {
        readyTimer = setTimeout(function () { if (!popupReady) { endPresenter(); splitHere(); startTicker(); } }, READY_WAIT_MS);
      } else {
        if (address) { URL.revokeObjectURL(address); address = ""; }
        splitHere();
      }
      startTicker();
    }
    function startTicker() {
      clearInterval(ticker);
      ticker = setInterval(function () {
        if (popup && popup.closed) { endPresenter(); return; }
        paintPresenter();
      }, 1000);
    }

    function toggleNotes() { notesBox.hidden = !notesBox.hidden; shell.classList.toggle("with-notes", !notesBox.hidden); paint(); }
    function fullscreen() {
      if (document.fullscreenElement) { document.exitFullscreen().catch(function () {}); return; }
      if (shell.requestFullscreen) shell.requestFullscreen().catch(function () { /* the frame may not allow it */ });
    }
    function close() {
      clearTimeout(digitTimer);
      endPresenter();
      if (document.fullscreenElement) document.exitFullscreen().catch(function () {});
      document.removeEventListener("keydown", onKey, true);
      root.removeEventListener("message", onMessage);
      shell.removeEventListener("touchstart", onTouchStart);
      shell.removeEventListener("touchend", onTouchEnd);
      shell.removeEventListener("pointermove", onPoint);
      shell.removeEventListener("pointerdown", onPoint);
      if (shell.classList.contains("laser-on")) toggleLaser();
      shell.hidden = true;
      shell.current = null;
      document.body.classList.remove("sl-presenting");
      if (options.onClose) options.onClose(at);
    }
    function handle(key) {
      var action = keyAction(key, slides.length, digits);
      if (!action) return false;
      clearTimeout(digitTimer);
      if (action.wait) {
        digits = action.wait;
        digitTimer = setTimeout(function () { var n = parseInt(digits, 10); digits = ""; go(Math.min(n, slides.length) - 1); }, DIGIT_WAIT_MS);
        return true;
      }
      digits = "";
      if (action.go !== undefined) go(action.go);
      else if (action.toggle === "notes") toggleNotes();
      else if (action.toggle === "full") fullscreen();
      else if (action.toggle === "presenter") togglePresenter();
      else if (action.toggle === "laser") toggleLaser();
      else if (action.toggle === "exit") { if (split) togglePresenter(); else if (!document.fullscreenElement) close(); }
      return true;
    }
    function onKey(event) {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.target.closest && event.target.closest("button") && (event.key === " " || event.key === "Enter")) return;
      if (handle(event.key)) { event.preventDefault(); event.stopPropagation(); }
    }
    function toggleLaser() {
      var on = !shell.classList.contains("laser-on");
      shell.classList.toggle("laser-on", on);
      var button = shell.querySelector('[data-act="show-laser"]');
      if (button) button.setAttribute("aria-pressed", on ? "true" : "false");
      var dot = shell.querySelector(".sl-laser");
      if (!dot) { dot = document.createElement("span"); dot.className = "sl-laser"; dot.setAttribute("aria-hidden", "true"); shell.appendChild(dot); }
      dot.hidden = true;
      if (live) live.textContent = t("Laser pointer") + (on ? " ✓" : "");
    }
    function onPoint(event) {
      if (!shell.classList.contains("laser-on")) return;
      var dot = shell.querySelector(".sl-laser"), inStage = event.target.closest && event.target.closest(".sl-show-stage");
      if (!dot) return;
      dot.hidden = !inStage;
      dot.style.transform = "translate(" + event.clientX + "px, " + event.clientY + "px)";
    }
    function onTouchStart(event) { touchX = event.touches[0].clientX; }
    function onTouchEnd(event) {
      if (touchX === null || shell.classList.contains("laser-on")) { touchX = null; return; }
      var dx = event.changedTouches[0].clientX - touchX;
      touchX = null;
      if (Math.abs(dx) > 40) go(dx < 0 ? "next" : "prev");
    }

    var actions = { "show-prev": function () { go("prev"); }, "show-next": function () { go("next"); },
                    "show-notes": toggleNotes, "show-presenter": togglePresenter, "show-full": fullscreen, "show-exit": close,
                    "show-laser": toggleLaser };
    if (!shell.getAttribute("data-wired")) {
      shell.setAttribute("data-wired", "1");
      shell.querySelector(".sl-show-bar").addEventListener("click", function (event) {
        var target = event.target.closest("[data-act]");
        if (target && shell.current && shell.current[target.getAttribute("data-act")]) shell.current[target.getAttribute("data-act")]();
      });
      stage.addEventListener("click", function (event) {
        var s = root.getSelection && root.getSelection();
        if (shell.classList.contains("laser-on")) return;                  // pointing, not going on
        if (!event.target.closest("a") && shell.current && !(s && !s.isCollapsed)) shell.current["show-next"]();
      });
    }
    shell.current = actions;
    shell.hidden = false;
    shell.setAttribute("tabindex", "-1");
    document.body.classList.add("sl-presenting");
    document.addEventListener("keydown", onKey, true);
    root.addEventListener("message", onMessage);
    shell.addEventListener("touchstart", onTouchStart, { passive: true });
    shell.addEventListener("touchend", onTouchEnd, { passive: true });
    shell.addEventListener("pointermove", onPoint);
    shell.addEventListener("pointerdown", onPoint);
    stage.textContent = "";
    paint(0);
    if (options.presenter) togglePresenter();
    shell.focus();
    return { go: go, close: close, at: function () { return at; }, togglePresenter: togglePresenter,
             toggleNotes: toggleNotes, presenterWindow: function () { return popup; }, split: function () { return !!split; } };
  }

  function standalone() {
    var sections = Array.prototype.slice.call(document.querySelectorAll(".deck > .slide"));
    var start = function (index) {
      return open({ slides: function () { return sections; }, start: index || 0 });
    };
    sections.forEach(function (section, index) { section.addEventListener("dblclick", function () { start(index); }); });
    document.addEventListener("keydown", function (event) {
      if (!document.querySelector(".sl-show").hidden || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === "F5" || event.key === "p" || event.key === "P") { event.preventDefault(); start(0); }
    });
    var present = document.querySelector('[data-act="export-present"]');
    if (present) present.addEventListener("click", function () { start(0); });
    var n = parseInt(String(location.hash).replace("#", ""), 10);
    if (!isNaN(n) && n > 0) start(n - 1);
    api.present = start;
  }

  var api = { open: open, keyAction: keyAction, standalone: standalone, clock: clock, presenterView: presenterView,
              steps: steps };
  root.CarlEgidSlideShow = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
