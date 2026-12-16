// The quiz kind's page (kinds/quiz.py). Every step is drawn by the kind, already escaped; this script shows one step
// at a time, checks the choices, flips the cards, scores, lists the mistakes and keeps the progress in the artifact's
// per-viewer storage (window.carlegid.storage when the page runs inside CarlEgid; in memory elsewhere). Keys: 1-9
// choose (on a flipped card: 1 not yet, 2 known), Enter check / next, Space flip, arrows move, Home / End. A short
// answer is typed: it counts when it matches one of the accepted answers, whatever the case, the accents and the spaces.
// Shuffle (the root's data-shuffle: questions / answers / both): a new order at every attempt from a seed kept with the
// progress (window.carlegidQuizSeed fixes it, for tests); two choices (true / false) keep their order.
// Only a quiz that has them carries the other parts, each loaded before this script: assets/quiz_parts.js (a matching,
// an ordering: window.CarlEgidQuizParts) and assets/quiz_timer.js (the time limits: window.CarlEgidQuizTimer). A timed
// quiz waits for Start (the time cannot be paused).
// It never builds markup from text: text goes in with textContent.
(function () {
  "use strict";
  var texts = {};
  try {
    var island = document.getElementById("carlegid-texts");
    var all = island ? JSON.parse(island.textContent || "{}") : {};
    var lang = (document.documentElement.getAttribute("data-lang") || navigator.language || "en").slice(0, 2).toLowerCase();
    texts = all[lang] || {};
  } catch (error) { texts = {}; }
  function t(text, params) {
    var out = texts[text] || text;
    return out.replace(/\{(\w+)\}/g, function (whole, name) { return params && name in params ? String(params[name]) : whole; });
  }
  document.querySelectorAll("[data-t]").forEach(function (node) { node.textContent = t(node.dataset.t, node.dataset); });
  document.querySelectorAll("[data-t-label]").forEach(function (node) { node.setAttribute("aria-label", t(node.dataset.tLabel)); });
  document.querySelectorAll("[data-t-title]").forEach(function (node) { node.title = t(node.dataset.tTitle); });
  document.querySelectorAll("[data-t-placeholder]").forEach(function (node) { node.placeholder = t(node.dataset.tPlaceholder); });

  var root = document.querySelector(".qz");
  var steps = Array.prototype.slice.call(document.querySelectorAll(".qz-step"));
  if (!root || !steps.length) return;
  root.classList.add("qz-js");
  var nav = root.querySelector(".qz-nav");
  var go = root.querySelector(".qz-go");
  var prev = root.querySelector(".qz-prev");
  var bar = root.querySelector(".qz-bar");
  var count = root.querySelector(".qz-count");
  var saved = root.querySelector(".qz-saved");
  var done = root.querySelector(".qz-done");
  var gate = root.querySelector(".qz-gate");
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var KEY = "quiz";
  var store = window.carlegid && window.carlegid.storage;
  var SHUFFLE = root.dataset.shuffle || "";
  var PARTS = window.CarlEgidQuizParts || {};
  var state = { sig: root.dataset.sig, at: 0, marks: {}, done: false, only: null };
  nav.hidden = false;

  function isCard(step) { return step.classList.contains("qz-card"); }
  function isShort(step) { return step.classList.contains("qz-short"); }
  function part(step) {                               // a matching or an ordering: its own script
    return step.classList.contains("qz-match") ? PARTS.match : step.classList.contains("qz-order") ? PARTS.order : null;
  }
  function same(text) {
    return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/[.!?;:,'"`´’]+/g, " ").replace(/\s+/g, " ").trim();
  }
  function accepted(step) {
    try { return JSON.parse(step.dataset.accept || "[]").map(same); } catch (error) { return []; }
  }
  function typed(step) { var box = step.querySelector(".qz-input"); return box ? box.value : ""; }
  function answerOf(step) { return (step.dataset.answer || "").split(",").filter(Boolean).map(Number); }
  function everyStep() { return steps.map(function (_, i) { return i; }); }
  function order() { return state.only && state.only.length ? state.only : state.seq && state.seq.length === steps.length ? state.seq : everyStep(); }

  // ----- the attempt's order: a seeded shuffle (mulberry32) ------------------------------------------------------
  function newSeed() {
    var fixed = window.carlegidQuizSeed;
    return typeof fixed === "number" ? fixed | 0 : Math.floor(Math.random() * 2147483647) + 1;
  }
  function shuffled(n, salt) {
    var a = (state.seed + Math.imul(salt + 7, 2654435761)) | 0, out = [], i;
    function next() {
      a = (a + 0x6D2B79F5) | 0;
      var x = Math.imul(a ^ (a >>> 15), 1 | a);
      x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
      return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
    }
    for (i = 0; i < n; i++) out.push(i);
    for (i = n - 1; i > 0; i--) { var j = Math.floor(next() * (i + 1)), keep = out[i]; out[i] = out[j]; out[j] = keep; }
    return out;
  }
  function inPlace(list) { return list.every(function (v, i) { return v === i; }); }
  function begin() {                                  // a new attempt: its seed and the order of the questions
    state.seed = newSeed();
    state.seq = SHUFFLE === "questions" || SHUFFLE === "both" ? shuffled(steps.length, -1) : null;
    state.ends = {};
    state.deadline = 0;
    state.timeout = false;
    state.started = !gate;
  }
  function arrange() {                                // the attempt's order of the choices, answers and items
    steps.forEach(function (step, index) {
      var list = step.querySelector(".qz-choices");
      if (list && (SHUFFLE === "answers" || SHUFFLE === "both") && list.children.length > 2) {
        var rows = Array.prototype.slice.call(list.children).sort(function (a, b) {
          return Number(a.firstElementChild.dataset.i) - Number(b.firstElementChild.dataset.i);
        });
        shuffled(rows.length, index).forEach(function (at) { list.appendChild(rows[at]); });
      }
      if (list) choices(step).forEach(function (button, at) { button.querySelector("kbd").textContent = String(at + 1); });
      if (part(step)) part(step).arrange(step, index, api);
    });
  }

  // One write at a time, the newest state last: two at once (a card graded on the last step saves, then the results
  // save again) could land in either order, and the older one won (live 2026-12-13: a finished quiz reopened on its
  // last card)
  var saving = false, again = false;
  var loaded = !(store && store.get);                 // nothing is written before the kept progress is read
  function save() {
    if (!store || !store.set || !loaded) return;
    if (saving) { again = true; return; }
    saving = true;
    store.set(KEY, JSON.parse(JSON.stringify(state))).then(function () {
      saved.textContent = t("Progress saved");
      setTimeout(function () { saved.textContent = ""; }, 1600);
    }, function () { store = null; }).then(function () {
      saving = false;
      if (again) { again = false; save(); }
    });
  }

  function choices(step) { return Array.prototype.slice.call(step.querySelectorAll(".qz-choice")); }
  function chosen(step) {
    if (isShort(step)) return typed(step).trim() ? [0] : [];
    if (part(step)) return part(step).chosen(step);
    return choices(step).filter(function (b) { return b.getAttribute("aria-pressed") === "true"; })
      .map(function (b) { return Number(b.dataset.i); }).sort(function (a, b) { return a - b; });
  }

  function paint(step, index) {
    var mark = state.marks[index];
    var flipped = !!(mark && (mark.flipped || "known" in mark));
    if (isCard(step)) {
      var face = step.querySelector(".qz-face");
      face.classList.toggle("qz-flipped", flipped);
      face.setAttribute("aria-pressed", String(flipped));
      step.querySelector(".qz-grade").hidden = !flipped || !!(mark && mark.timeout);
      step.classList.toggle("qz-ok", !!(mark && mark.known === true));
      step.classList.toggle("qz-no", !!(mark && mark.known === false));
      return;
    }
    var checked = !!(mark && "ok" in mark);
    var right = answerOf(step);
    var box = step.querySelector(".qz-input");
    if (box) {
      box.value = mark && typeof mark.typed === "string" ? mark.typed : "";
      box.disabled = checked;
      box.classList.toggle("qz-right", checked && !!mark.ok);
      box.classList.toggle("qz-wrong", checked && !mark.ok);
    }
    choices(step).forEach(function (button) {
      var i = Number(button.dataset.i);
      var picked = mark && mark.chosen && mark.chosen.indexOf(i) >= 0;
      button.setAttribute("aria-pressed", String(!!picked));
      button.disabled = checked;
      button.classList.toggle("qz-right", checked && right.indexOf(i) >= 0);
      button.classList.toggle("qz-wrong", checked && !!picked && right.indexOf(i) < 0);
    });
    if (part(step)) part(step).paint(step, mark, checked);
    step.querySelector(".qz-explain").hidden = !checked;
    var result = step.querySelector(".qz-result");
    result.textContent = checked ? (mark.timeout ? "⏱ " + t("Time is up") : mark.ok ? "✓ " + t("That's right") : "✗ " + t("Not quite")) : "";
    result.className = "qz-result" + (checked ? (mark.ok ? " qz-good" : " qz-bad") : "");
  }

  function answered(index) {
    var mark = state.marks[index];
    return !!(mark && ("ok" in mark || "known" in mark));
  }

  function show(position, focus) {
    var list = order();
    position = Math.max(0, Math.min(list.length - 1, position));
    state.at = position;
    state.done = false;
    done.hidden = true;
    if (gate) gate.hidden = state.started;
    if (!state.started) {                             // a timed quiz waits for Start: the time cannot be paused
      steps.forEach(function (step) { step.hidden = true; });
      nav.hidden = true;
      if (focus) gate.querySelector("button").focus({ preventScroll: true });
      return;
    }
    var index = list[position];
    steps.forEach(function (step, i) {
      var on = i === index;
      step.classList.toggle("qz-on", on);
      step.hidden = !on;
      if (on && !reduce) { step.classList.remove("qz-enter"); void step.offsetWidth; step.classList.add("qz-enter"); }
    });
    var step = steps[index];
    var kicker = step.querySelector(".qz-kicker [data-t]");
    if (kicker) {                                    // its place in this attempt (shuffled, or only the mistakes)
      kicker.dataset.n = String(position + 1);
      kicker.dataset.total = String(list.length);
      kicker.textContent = t(kicker.dataset.t, kicker.dataset);
    }
    paint(step, index);
    var finished = list.filter(answered).length;
    bar.setAttribute("aria-valuenow", String(finished));
    bar.setAttribute("aria-valuemax", String(list.length));
    bar.firstElementChild.style.width = (100 * finished / list.length) + "%";
    count.textContent = (position + 1) + " / " + list.length;
    prev.disabled = position === 0;
    nav.hidden = false;
    if (timing) timing.clock(index);
    label();
    if (focus) {
      var open = !answered(index);
      var target = isCard(step) ? step.querySelector(".qz-face")
        : isShort(step) && open ? step.querySelector(".qz-input")
        : part(step) && open ? part(step).first(step)
        : (choices(step).filter(function (b) { return !b.disabled; })[0] || go);
      (target || go).focus({ preventScroll: true });
    }
  }

  function label() {
    var list = order();
    var index = list[state.at];
    var step = steps[index];
    var last = state.at === list.length - 1;
    var next = last ? t("See the results") : t("Next");
    if (isCard(step)) {
      var mark = state.marks[index];
      go.textContent = mark && (mark.flipped || "known" in mark) ? next : t("Show the answer");
    } else {
      go.textContent = answered(index) ? next : t("Check");
      go.disabled = !answered(index) && !chosen(step).length;
    }
    if (isCard(step)) go.disabled = false;
  }

  function pick(step, index, button) {
    if (answered(index) || isCard(step) || !button) return;
    var many = step.hasAttribute("data-many");
    choices(step).forEach(function (b) {
      if (b === button) b.setAttribute("aria-pressed", String(many ? b.getAttribute("aria-pressed") !== "true" : true));
      else if (!many) b.setAttribute("aria-pressed", "false");
    });
    state.marks[index] = { chosen: chosen(step) };
    label();
  }

  function check(step, index) {
    var picked = chosen(step);
    if (!picked.length) return;
    var right = answerOf(step);
    var ok = picked.length === right.length && picked.every(function (i) { return right.indexOf(i) >= 0; });
    if (isShort(step)) {
      ok = accepted(step).indexOf(same(typed(step))) >= 0;
      state.marks[index] = { typed: typed(step), ok: ok };
    } else if (part(step)) state.marks[index] = part(step).result(step, picked);
    else state.marks[index] = { chosen: picked, ok: ok };
    paint(step, index);
    if (timing) timing.clock(index);
    label();
    save();
    go.focus({ preventScroll: true });
  }

  function flip(step, index) {
    var mark = state.marks[index] || {};
    if ("known" in mark) return;
    mark.flipped = !mark.flipped;
    state.marks[index] = mark;
    paint(step, index);
    label();
  }

  function grade(index, known) {
    state.marks[index] = { flipped: true, known: known };
    paint(steps[index], index);
    save();
    advance();
  }

  function advance() {
    var list = order();
    if (state.at < list.length - 1) show(state.at + 1, true);
    else finish();
  }

  function primary() {
    var list = order();
    var index = list[state.at];
    var step = steps[index];
    if (isCard(step)) {
      var mark = state.marks[index];
      if (!mark || !(mark.flipped || "known" in mark)) flip(step, index);
      else advance();
    } else if (!answered(index)) check(step, index);
    else advance();
  }

  function score() {
    var right = 0;
    var wrong = [];
    order().forEach(function (index) {
      var mark = state.marks[index] || {};
      if (mark.ok === true || mark.known === true) right += 1;
      else wrong.push(index);
    });
    return { right: right, wrong: wrong, total: order().length };
  }

  function finish(focus) {
    var result = score();
    state.done = true;
    steps.forEach(function (step) { step.hidden = true; step.classList.remove("qz-on"); });
    nav.hidden = true;
    done.hidden = false;
    if (timing) timing.stop();
    bar.setAttribute("aria-valuenow", String(result.total));
    bar.firstElementChild.style.width = "100%";
    count.textContent = "";
    done.querySelector(".qz-score").textContent = t("{right} of {total}", { right: result.right, total: result.total });
    var late = done.querySelector(".qz-timeup");
    if (late) late.hidden = !state.timeout;
    var share = result.total ? Math.round(100 * result.right / result.total) : 0;
    done.querySelector(".qz-ring").style.setProperty("--qz-share", share + "%");
    done.querySelector(".qz-ring span").textContent = share + "%";
    var review = done.querySelector(".qz-review");
    review.textContent = "";
    result.wrong.forEach(function (index) {
      var item = document.createElement("li");
      var link = document.createElement("button");
      link.type = "button";
      link.className = "qz-jump";
      var heading = steps[index].querySelector("h2");
      link.textContent = heading ? heading.textContent : String(index + 1);
      link.addEventListener("click", function () {
        state.only = null;
        show(order().indexOf(index), true);
      });
      item.appendChild(link);
      review.appendChild(item);
    });
    done.querySelector(".qz-perfect").hidden = result.wrong.length > 0;
    done.querySelector(".qz-redo-wrong").hidden = !result.wrong.length;
    save();
    // not when the page opens on a finished quiz: a frame of another origin may not take the focus by itself
    // (Chrome logs a permissions policy violation, focus-without-user-activation)
    if (focus !== false) done.focus({ preventScroll: false });
  }

  function restart(only) {
    (only || everyStep()).forEach(function (index) { delete state.marks[index]; });
    var keep = state.seq;
    begin();
    state.started = true;
    if (only && only.length) state.seq = keep;       // the mistakes again, in the order they were met
    state.only = only && only.length ? only : null;
    arrange();
    show(0, true);
    save();
  }

  // what the other parts (assets/quiz_parts.js, quiz_timer.js) use of this one
  var api = {
    state: state, steps: steps, root: root, t: t, go: go, order: order, answered: answered, shuffled: shuffled,
    inPlace: inPlace, paint: paint, label: label, finish: finish, save: save, isCard: isCard,
    current: function () { return order()[state.at]; },
    kept: function (step, index) {                   // what was given so far, kept when the time runs out
      var mark = state.marks[index] || {};
      return isShort(step) ? { typed: typed(step) } : part(step) ? part(step).kept(step) : { chosen: mark.chosen || [] };
    }
  };
  var timing = window.CarlEgidQuizTimer && root.querySelector(".qz-timer") ? window.CarlEgidQuizTimer(api) : null;

  steps.forEach(function (step, index) {
    choices(step).forEach(function (button) {
      button.addEventListener("click", function () { pick(step, index, button); });
    });
    var box = step.querySelector(".qz-input");
    if (box) {
      box.addEventListener("input", function () { state.marks[index] = { typed: box.value }; label(); });
      box.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && box.value.trim()) { event.preventDefault(); primary(); }
      });
    }
    if (part(step)) part(step).setup(step, index, api);
    if (isCard(step)) {
      step.querySelector(".qz-face").addEventListener("click", function () { flip(step, index); });
      step.querySelectorAll(".qz-grade button").forEach(function (button) {
        button.addEventListener("click", function () { grade(index, button.dataset.known === "1"); });
      });
    }
  });
  go.addEventListener("click", primary);
  if (gate) gate.querySelector("button").addEventListener("click", function () { state.started = true; show(state.at, true); save(); });
  prev.addEventListener("click", function () { show(state.at - 1, true); });
  done.querySelector(".qz-restart").addEventListener("click", function () { restart(null); });
  done.querySelector(".qz-redo-wrong").addEventListener("click", function () { restart(score().wrong); });

  document.addEventListener("keydown", function (event) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    var tag = (event.target && event.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (state.done) {
      if (event.key === "Enter" && event.target === document.body) { restart(null); event.preventDefault(); }
      return;
    }
    if (!state.started) return;
    var list = order();
    var index = list[state.at];
    var step = steps[index];
    var mark = state.marks[index];
    if (/^[1-9]$/.test(event.key)) {
      var n = Number(event.key);
      if (isCard(step)) { if (mark && mark.flipped && !("known" in mark) && n <= 2) grade(index, n === 2); }
      else pick(step, index, choices(step)[n - 1]);
      event.preventDefault();
    } else if (event.key === "Enter") {
      var onChoice = event.target.classList && event.target.classList.contains("qz-choice");
      if (tag === "BUTTON" && event.target !== go && !onChoice) return;
      if (onChoice && !chosen(step).length) event.target.click();   // Enter on a choice picks it first
      else primary();
      event.preventDefault();
    } else if (event.key === " " && isCard(step)) {
      if (tag === "BUTTON") return;
      flip(step, index);
      event.preventDefault();
    } else if (event.key === "ArrowRight") { if (state.at < list.length - 1) show(state.at + 1, true); else if (answered(index)) finish(); event.preventDefault(); }
    else if (event.key === "ArrowLeft") { show(state.at - 1, true); event.preventDefault(); }
    else if (event.key === "Home") { show(0, true); event.preventDefault(); }
    else if (event.key === "End") { show(list.length - 1, true); event.preventDefault(); }
  });

  function resume(value) {
    loaded = true;
    if (value && value.sig === state.sig && value.marks && typeof value.marks === "object") {
      state.marks = value.marks;
      state.only = Array.isArray(value.only) ? value.only.filter(function (i) { return steps[i]; }) : null;
      if (typeof value.seed === "number") {
        state.seed = value.seed;
        state.seq = Array.isArray(value.seq) && value.seq.length === steps.length ? value.seq : state.seq;
        state.ends = value.ends && typeof value.ends === "object" ? value.ends : {};
        state.deadline = Number(value.deadline) || 0;
        state.timeout = !!value.timeout;
        state.started = !!value.started || !gate;
      }
      arrange();
      if (value.done) { show(0, false); finish(false); return; }
      show(Number(value.at) || 0, false);
      return;
    }
    show(0, false);
  }
  begin();
  arrange();
  show(0, false);
  if (store && store.get) {
    store.get(KEY).then(function (answer) {
      resume(answer && typeof answer === "object" && "found" in answer ? answer.value : answer);
    }, function () { store = null; loaded = true; });
  }
})();
