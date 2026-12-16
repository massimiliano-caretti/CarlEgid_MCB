// The animated explanation's player (kinds/explainer.py): the diagram is already drawn (twice: a wide frame and a
// narrow one, CSS shows the one that fits); this script shows it step by step. A step makes its shapes appear and
// lights them, draws its arrows and runs a dot along them, and shows its caption; the earlier steps stay, softer.
// Play, pause, previous / next, start again, a slider to scrub, the speed, the list of steps, the keys. With reduced
// motion nothing moves: the steps change at once. It never builds markup from text. The video's page (.ex-recording,
// the mp4 export) plays every step at once, each for the time the kind gave it (data.record), then holds the end.
// Narrated (data.narration: the audio in the asset store and each step's [start, end] in it, kinds/explainer.py),
// a step shown while playing or stepped to says its part, at the chosen speed, and lasts at least as long as it;
// the Narration button turns the voice off and on. A step without its part plays silent.
(function () {
  "use strict";
  var kit = window.CarlEgidKit;
  var root = document.querySelector(".ex");
  if (!root || root.classList.contains("ex-none")) { if (kit) kit.translate(document); return; }
  kit.translate(document);
  var data = {};
  try { data = JSON.parse((document.getElementById("ex-data") || {}).textContent || "{}"); } catch (error) { data = {}; }
  var steps = Array.isArray(data.steps) ? data.steps : [];
  var total = steps.length;
  var svgs = Array.prototype.slice.call(root.querySelectorAll(".ex-svg"));
  var items = Array.prototype.slice.call(root.querySelectorAll(".ex-step"));
  var bar = root.querySelector(".ex-bar");
  var playButton = root.querySelector(".ex-play");
  var big = root.querySelector(".ex-big");
  var scrub = root.querySelector(".ex-scrub");
  var count = root.querySelector(".ex-count");
  var speed = root.querySelector(".ex-speed");
  var where = root.querySelector(".ex-where");
  var say = root.querySelector(".ex-say");
  var keys = root.querySelector(".ex-keys");
  var at = 0, playing = false, timer = 0, frame = 0, dotStart = 0;
  var record = data.record && Array.isArray(data.record.steps) ? data.record : null;
  var narration = !record && data.narration && data.narration.src && Array.isArray(data.narration.steps) ? data.narration : null;
  var voiceButton = root.querySelector(".ex-voice"), voiceOn = !!narration, sound = null, hush = 0;
  var still = record ? false : kit.reduced();
  bar.hidden = false;
  if (keys) keys.hidden = false;
  root.classList.add("ex-js");

  function captionOf(number) {
    var item = items[number - 1];
    var text = item ? item.querySelector(".ex-cap").textContent : "";
    return text === "·" ? "" : text;
  }

  function show(number, animate) {
    at = Math.max(0, Math.min(total, number));
    var focus = at ? steps[at - 1].focus || [] : [];
    svgs.forEach(function (svg) {
      svg.querySelectorAll(".ex-s").forEach(function (shape) {
        var first = Number(shape.getAttribute("data-step"));
        var on = first <= at;
        var hot = focus.indexOf(shape.getAttribute("data-id")) >= 0;
        shape.classList.toggle("ex-on", on);
        shape.classList.toggle("ex-hot", on && hot);
        shape.classList.toggle("ex-soft", on && at > 0 && !hot && at < total);
        shape.classList.toggle("ex-new", animate && first === at && !still);
      });
      svg.querySelectorAll(".ex-e").forEach(function (edge) {
        var step = Number(edge.getAttribute("data-step"));
        var line = edge.querySelector(".ex-line");
        edge.classList.toggle("ex-on", step <= at);
        edge.classList.toggle("ex-now", step === at);
        edge.classList.toggle("ex-soft", step < at && at < total);
        if (step === at && animate && !still && line.getTotalLength) {
          var length = line.getTotalLength();
          line.style.transition = "none";
          line.style.strokeDasharray = length + " " + length;
          line.style.strokeDashoffset = String(length);
          line.getBoundingClientRect();
          line.style.transition = "stroke-dashoffset " + (0.9 / rate()).toFixed(2) + "s ease-out";
          line.style.strokeDashoffset = "0";
        } else if (step === at || step > at) {
          line.style.transition = "none";
          line.style.strokeDasharray = "";
          line.style.strokeDashoffset = "";
        }
      });
    });
    root.classList.toggle("ex-start", at === 0);
    root.classList.toggle("ex-end", at === total);
    scrub.value = String(at);
    scrub.setAttribute("aria-valuetext", kit.t("Step {current} of {count}", { current: at, count: total }));
    count.textContent = at + " / " + total;
    where.textContent = at ? kit.t("Step {current} of {count}", { current: at, count: total }) : "";
    say.textContent = at ? captionOf(at) : (at === 0 ? kit.t("Press play, or go step by step.") : "");
    if (at === total && !captionOf(at)) say.textContent = kit.t("The end: every step is on the diagram.");
    items.forEach(function (item, index) {
      if (index === at - 1) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current");
      item.classList.toggle("ex-done", index < at - 1);
    });
    var current = items[at - 1];
    if (current && current.scrollIntoView) {               // only as far as it takes to show the current step
      var list = current.closest("ol");
      if (list && list.scrollHeight > list.clientHeight + 4) {
        var box = current.getBoundingClientRect(), outer = list.getBoundingClientRect();
        if (box.top < outer.top) list.scrollTop -= outer.top - box.top;
        else if (box.bottom > outer.bottom) list.scrollTop += box.bottom - outer.bottom;
        fadeEdges(list);
      }
    }
    big.hidden = at !== 0 || playing;
    if (narration) { if (at && (animate || playing)) speak(at); else hushed(); }
    dotStart = performance.now();
    if (!frame && !still) frame = window.requestAnimationFrame(runDot);
  }

  // a list scrolled: its cut edge fades out (ex-cut-top / ex-cut-end), so no step seems to slide under the heading
  function fadeEdges(list) {
    list.classList.toggle("ex-cut-top", list.scrollTop > 1);
    list.classList.toggle("ex-cut-end", list.scrollTop + list.clientHeight < list.scrollHeight - 1);
  }
  var stepList = root.querySelector(".ex-list ol");
  if (stepList) {
    stepList.addEventListener("scroll", function () { fadeEdges(stepList); }, { passive: true });
    fadeEdges(stepList);
  }

  function rate() { return Number(speed.value) || 1; }

  function wait(number) {
    if (record) return number ? record.steps[number - 1] || 2000 : record.intro || 0;
    var step = steps[number - 1] || {}, span = voiceOn && narration ? narration.steps[number - 1] : null;
    var own = (1.7 + 0.32 * (step.words || 0) + 0.5 * (step.edges || 0)) * 1000 / rate();
    return span ? Math.max(own, ((span[1] - span[0]) * 1000 + 450) / rate()) : own;
  }

  // ----- the narration: one audio, each step's part of it --------------------------------------------------------
  function assetUrl(id) {
    var found = /^(\/a\/[^/]+\/(?:@[^/]+\/)?)/.exec(window.location.pathname);
    return (found ? found[1] : "./") + "_assets/" + encodeURIComponent(id);
  }
  function hushed() { window.clearTimeout(hush); if (sound) sound.pause(); }
  function speak(number) {
    hushed();
    var span = narration && voiceOn && number ? narration.steps[number - 1] : null;
    if (!span) return;
    if (!sound) { sound = new Audio(assetUrl(narration.src)); sound.preload = "auto"; }
    try { sound.currentTime = span[0]; } catch (error) { return; }
    sound.playbackRate = rate();
    var playing_ = sound.play();
    if (playing_ && playing_.catch) playing_.catch(function () { /* no sound allowed yet: the steps go on */ });
    hush = window.setTimeout(function () { if (sound) sound.pause(); }, (span[1] - span[0]) * 1000 / rate() + 80);
  }
  if (voiceButton) {
    voiceButton.addEventListener("click", function () {
      voiceOn = !voiceOn;
      voiceButton.setAttribute("aria-pressed", String(voiceOn));
      if (!voiceOn) hushed(); else if (playing && at) speak(at);
      if (playing) schedule();
    });
  }

  function play() {
    if (at >= total) show(0, false);
    playing = true;
    root.classList.add("ex-playing");
    label();
    if (at === 0) show(1, true);
    schedule();
  }
  function pause() {
    playing = false;
    window.clearTimeout(timer);
    hushed();
    root.classList.remove("ex-playing");
    label();
    big.hidden = at !== 0;
  }
  function schedule() {
    window.clearTimeout(timer);
    if (!playing) return;
    timer = window.setTimeout(function () {
      if (!playing) return;
      if (at >= total) { pause(); return; }
      show(at + 1, true);
      schedule();
    }, wait(at));
  }
  function label() {
    var text = playing ? "Pause" : "Play";
    playButton.setAttribute("data-t-label", text);
    playButton.setAttribute("data-t-title", text);
    kit.translate(bar);
  }
  function go(number) {
    show(number, number === at + 1);
    if (playing) schedule();
  }

  // The dot that runs along the arrows of the step being shown (the visible frame only)
  function runDot(now) {
    frame = 0;
    var running = false;
    svgs.forEach(function (svg) {
      var dot = svg.querySelector(".ex-dot");
      var lines = svg.getBoundingClientRect().width ? svg.querySelectorAll(".ex-e.ex-now .ex-line") : [];
      if (!lines.length) { dot.classList.remove("ex-run"); return; }
      var period = 1700 / rate();
      var phase = ((now - dotStart) % period) / period;
      var line = lines[Math.floor((now - dotStart) / period) % lines.length];
      var reverse = line.parentNode.getAttribute("data-way") === "back";
      var point = line.getPointAtLength(line.getTotalLength() * (reverse ? 1 - phase : phase));
      dot.setAttribute("cx", point.x.toFixed(1));
      dot.setAttribute("cy", point.y.toFixed(1));
      dot.classList.add("ex-run");
      running = true;
    });
    if (running && !still) frame = window.requestAnimationFrame(runDot);
  }

  playButton.addEventListener("click", function () { if (playing) pause(); else play(); });
  big.addEventListener("click", play);
  root.querySelector(".ex-prev").addEventListener("click", function () { go(at - 1); });
  root.querySelector(".ex-next").addEventListener("click", function () { go(at + 1); });
  root.querySelector(".ex-restart").addEventListener("click", function () { pause(); show(0, false); });
  scrub.addEventListener("input", function () { go(Number(scrub.value)); });
  speed.addEventListener("change", function () { if (playing) schedule(); });
  items.forEach(function (item) {
    item.addEventListener("click", function () { go(Number(item.getAttribute("data-n"))); });
  });
  svgs.forEach(function (svg) {
    svg.addEventListener("click", function () { if (playing) pause(); else play(); });
  });
  document.addEventListener("keydown", function (event) {
    var tag = event.target && event.target.tagName;
    if (event.ctrlKey || event.metaKey || event.altKey || tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA") return;
    if ((event.key === " " && tag !== "BUTTON") || event.key === "k") { if (playing) pause(); else play(); }
    else if (event.key === "ArrowRight" || event.key === "l") go(at + 1);
    else if (event.key === "ArrowLeft" || event.key === "j") go(at - 1);
    else if (event.key === "Home") { pause(); show(0, false); }
    else if (event.key === "End") { pause(); show(total, false); }
    else return;
    event.preventDefault();
  });
  if (window.matchMedia) {
    var query = window.matchMedia("(prefers-reduced-motion: reduce)");
    var follow = function () { still = query.matches; };
    if (query.addEventListener) query.addEventListener("change", follow);
  }
  show(0, false);
  if (record) {                                          // the video: from the glimpse to the last step, by itself
    playing = true;
    root.classList.add("ex-playing");
    big.hidden = true;
    schedule();
  }
})();
