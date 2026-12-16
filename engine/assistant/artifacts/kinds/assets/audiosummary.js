// The audio summary's player (kinds/audiosummary.py): play and pause, ten seconds back or forward, a waveform to
// seek on (mouse, touch, keys), the speed, the chapters; the sentence being read lights up in the transcript and the
// page follows it (until the reader scrolls away); a click on a sentence plays from it. The page reads without this
// script: the transcript, the chapters and the sources are in its HTML. It never builds markup from text.
// It starts again where this viewer stopped (the storage capability, else the browser's storage: {sig, at}, kept
// while playing, on pause and when the page is left; a finished summary starts from the beginning), and saves the
// subtitles (WebVTT, one cue a sentence) from the timing it carries.
(function () {
  "use strict";
  var kit = window.CarlEgidKit;
  var root = document.querySelector(".as");
  if (!root) return;
  kit.translate(document);
  var data = {};
  try { data = JSON.parse((document.getElementById("as-data") || {}).textContent || "{}"); } catch (error) { data = {}; }
  var cues = Array.isArray(data.cues) ? data.cues : [];
  var starts = Array.isArray(data.starts) ? data.starts : [];
  var spans = Array.prototype.slice.call(root.querySelectorAll(".as-s"));
  var chapters = Array.prototype.slice.call(root.querySelectorAll(".as-chap"));
  var live = root.querySelector(".as-live");
  var keys = root.querySelector(".as-keys");
  var audio = root.querySelector(".as-audio");
  if (keys && audio) keys.hidden = false;

  // Without audio the chapters still move through the text
  chapters.forEach(function (button) {
    button.addEventListener("click", function () {
      var number = Number(button.getAttribute("data-c"));
      if (audio && cues.length) { seek(starts[number] || 0); play(); return; }
      var heading = document.getElementById("as-c" + number) || spans[Number(button.getAttribute("data-i"))];
      if (heading) heading.scrollIntoView({ behavior: kit.reduced() ? "auto" : "smooth", block: "start" });
    });
  });
  if (!audio) return;

  var playButton = root.querySelector(".as-play");
  var wave = root.querySelector(".as-wave");
  var done = root.querySelector(".as-done");
  var head = root.querySelector(".as-head");
  var now = root.querySelector(".as-now");
  var speed = root.querySelector(".as-speed select");
  var error = root.querySelector(".as-error");
  // the download link (?download=1: the engine sends it as an attachment, the page stays); where the frame's sandbox
  // starts no download, the page says so instead (applice_kit.js downloadable)
  var link = root.querySelector(".as-dl"), noDownload = root.querySelector(".as-nodl");
  if (link && noDownload) link.addEventListener("click", function (event) {
    if (kit.downloadable()) return;
    event.preventDefault();
    noDownload.hidden = false;
  });
  var current = -1, chapter = -1, frame = 0, followUntil = 0, dragging = false;

  function clock(seconds) {
    var whole = Math.max(0, Math.round(seconds || 0));
    var hours = Math.floor(whole / 3600), minutes = Math.floor(whole % 3600 / 60), rest = whole % 60;
    var tail = (hours ? String(minutes).padStart(2, "0") : String(minutes)) + ":" + String(rest).padStart(2, "0");
    return hours ? hours + ":" + tail : tail;
  }
  function total() {
    var given = isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
    return given || Number(wave.getAttribute("aria-valuemax")) || (cues.length ? cues[cues.length - 1][1] : 0);
  }
  function seek(seconds) {
    var end = total();
    audio.currentTime = Math.max(0, end ? Math.min(seconds, end - 0.05) : seconds);
    followUntil = 0;
    paint();
  }
  function play() {
    var promise = audio.play();
    if (promise && promise.catch) promise.catch(function () { return null; });
  }
  function toggle() { if (audio.paused) play(); else audio.pause(); }

  // The cue at a time: the last one that started at or before it
  function cueAt(time) {
    var low = 0, high = cues.length - 1, found = -1;
    while (low <= high) {
      var middle = (low + high) >> 1;
      if (cues[middle][0] <= time + 0.05) { found = middle; low = middle + 1; } else high = middle - 1;
    }
    return found;
  }
  function chapterAt(index) {
    var found = -1;
    chapters.forEach(function (button, number) { if (Number(button.getAttribute("data-i")) <= index) found = number; });
    return found;
  }

  function light(index) {
    if (index === current) return;
    if (current >= 0 && spans[current]) { spans[current].classList.remove("as-on"); }
    spans.forEach(function (span, number) { span.classList.toggle("as-past", index >= 0 && number < index); });
    current = index;
    var span = spans[index];
    if (!span) return;
    span.classList.add("as-on");
    var turn = chapterAt(index);
    if (turn !== chapter) {
      chapter = turn;
      chapters.forEach(function (button, number) {
        if (number === turn) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
      });
    }
    if (!audio.paused && Date.now() > followUntil) follow(span);
  }
  function follow(span) {
    var box = span.getBoundingClientRect();
    var player = root.querySelector(".as-player");
    var top = player ? player.getBoundingClientRect().bottom + 12 : 12;
    var bottom = window.innerHeight * 0.78;
    if (box.top < top || box.bottom > bottom) {
      window.scrollBy({ top: box.top - top - window.innerHeight * 0.18, behavior: kit.reduced() ? "auto" : "smooth" });
    }
  }

  function paint() {
    var end = total(), at = audio.currentTime || 0;
    var share = end ? Math.min(1, at / end) : 0;
    done.style.clipPath = "inset(0 " + ((1 - share) * 100).toFixed(3) + "% 0 0)";
    head.style.left = (share * 100).toFixed(3) + "%";
    now.textContent = clock(at);
    wave.setAttribute("aria-valuenow", String(Math.round(at)));
    wave.setAttribute("aria-valuemax", String(Math.round(end)));
    wave.setAttribute("aria-valuetext", kit.t("{at} of {total}", { at: clock(at), total: clock(end) }));
    if (cues.length) light(cueAt(at));
  }
  function loop() {
    paint();
    frame = audio.paused ? 0 : window.requestAnimationFrame(loop);
  }

  audio.addEventListener("play", function () {
    root.classList.add("as-playing");
    playButton.setAttribute("data-t-label", "Pause");
    playButton.setAttribute("data-t-title", "Pause");
    kit.translate(playButton.parentNode);
    followUntil = 0;
    if (!frame) frame = window.requestAnimationFrame(loop);
  });
  audio.addEventListener("pause", function () {
    root.classList.remove("as-playing");
    playButton.setAttribute("data-t-label", "Play");
    playButton.setAttribute("data-t-title", "Play");
    kit.translate(playButton.parentNode);
    paint();
  });
  audio.addEventListener("ended", paint);
  audio.addEventListener("seeked", paint);
  audio.addEventListener("loadedmetadata", paint);
  audio.addEventListener("error", function () { if (error) error.hidden = false; root.classList.add("as-broken"); });

  playButton.addEventListener("click", toggle);
  root.querySelector(".as-back").addEventListener("click", function () { seek(audio.currentTime - 10); });
  root.querySelector(".as-fwd").addEventListener("click", function () { seek(audio.currentTime + 10); });

  // The speed, kept for the next visit when the page may store it
  var stored = null;
  try { stored = window.localStorage.getItem("carlegid-audiosummary-speed"); } catch (problem) { stored = null; }
  if (stored && speed.querySelector('option[value="' + Number(stored) + '"]')) speed.value = String(Number(stored));
  audio.playbackRate = Number(speed.value) || 1;
  audio.defaultPlaybackRate = audio.playbackRate;
  speed.addEventListener("change", function () {
    audio.playbackRate = Number(speed.value) || 1;
    audio.defaultPlaybackRate = audio.playbackRate;
    try { window.localStorage.setItem("carlegid-audiosummary-speed", speed.value); } catch (problem) { return; }
  });

  // The waveform: press or drag to seek; the keys of a slider
  function fromPointer(event) {
    var box = wave.getBoundingClientRect();
    return Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * total();
  }
  wave.addEventListener("pointerdown", function (event) {
    dragging = true;
    wave.setPointerCapture(event.pointerId);
    seek(fromPointer(event));
  });
  wave.addEventListener("pointermove", function (event) { if (dragging) seek(fromPointer(event)); });
  wave.addEventListener("pointerup", function () { dragging = false; });
  wave.addEventListener("pointercancel", function () { dragging = false; });
  wave.addEventListener("keydown", function (event) {
    var step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -30, PageUp: 30 }[event.key];
    if (step) seek(audio.currentTime + step);
    else if (event.key === "Home") seek(0);
    else if (event.key === "End") seek(total());
    else return;
    event.preventDefault();
    event.stopPropagation();
  });

  // A sentence plays from its start
  spans.forEach(function (span, index) {
    if (!cues[index]) return;
    span.classList.add("as-seek");
    span.addEventListener("click", function () {
      if (window.getSelection && String(window.getSelection())) return;   // the reader is selecting text
      seek(cues[index][0]);
      play();
    });
  });

  // The reader scrolls away: the page stops following for a while
  ["wheel", "touchmove"].forEach(function (name) {
    window.addEventListener(name, function () { followUntil = Date.now() + 6000; }, { passive: true });
  });

  document.addEventListener("keydown", function (event) {
    var target = event.target;
    var tag = target && target.tagName;
    if (event.ctrlKey || event.metaKey || event.altKey || tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA") return;
    if ((event.key === " " && tag !== "BUTTON" && tag !== "A") || event.key === "k") toggle();
    else if (event.key === "ArrowLeft" || event.key === "j") seek(audio.currentTime - 5);
    else if (event.key === "ArrowRight" || event.key === "l") seek(audio.currentTime + 5);
    else return;
    event.preventDefault();
    if (event.key === "k" || event.key === " ") kit.say(live, kit.t(audio.paused ? "Pause" : "Play"));
  });

  if ("mediaSession" in navigator) {
    try {
      navigator.mediaSession.metadata = new window.MediaMetadata({ title: String(data.title || ""),
        artist: "CarlEgid · " + kit.t("AI-generated voice") });
      navigator.mediaSession.setActionHandler("play", play);
      navigator.mediaSession.setActionHandler("pause", function () { audio.pause(); });
      navigator.mediaSession.setActionHandler("seekbackward", function () { seek(audio.currentTime - 10); });
      navigator.mediaSession.setActionHandler("seekforward", function () { seek(audio.currentTime + 10); });
      navigator.mediaSession.setActionHandler("seekto", function (detail) { seek(detail.seekTime || 0); });
    } catch (problem) { /* a browser without some of these actions: the page's own buttons still work */ }
  }
  // ----- the subtitles, saved as WebVTT -------------------------------------------------------------------------
  function stamp(seconds) {
    var millis = Math.round(Math.max(0, seconds) * 1000), pad = function (n, w) { return String(n).padStart(w, "0"); };
    return pad(Math.floor(millis / 3600000), 2) + ":" + pad(Math.floor(millis / 60000) % 60, 2) + ":"
      + pad(Math.floor(millis / 1000) % 60, 2) + "." + pad(millis % 1000, 3);
  }
  var vtt = root.querySelector(".as-vtt");
  if (vtt) vtt.addEventListener("click", function () {
    if (!kit.downloadable()) { if (noDownload) noDownload.hidden = false; return; }
    var lines = ["WEBVTT", ""];
    cues.forEach(function (cue, index) {
      var text = spans[index] ? spans[index].textContent.replace(/-->/g, "→").replace(/\s+/g, " ").trim() : "";
      lines.push(String(index + 1), stamp(cue[0]) + " --> " + stamp(Math.max(cue[1], cue[0] + 0.001)), text, "");
    });
    var name = String(data.title || "audio_summary").replace(/[^\w\-]+/g, "_").replace(/^_+|_+$/g, "") || "audio_summary";
    kit.download(name + ".vtt", new Blob([lines.join("\n")], { type: "text/vtt" }));
  });

  // ----- where this viewer stopped ----------------------------------------------------------------------------
  var KEY = "audiosummary-position", LOCAL = "carlegid-audiosummary-position:" + location.pathname;
  var store = window.carlegid && window.carlegid.storage && typeof window.carlegid.storage.get === "function"
    ? window.carlegid.storage : null;
  var resume = root.querySelector(".as-resume"), lastKept = 0, keptAt = -1;
  function readKept() {
    if (store) return Promise.resolve(store.get(KEY)).then(kit.found, function () { return null; });
    try { return Promise.resolve(JSON.parse(window.localStorage.getItem(LOCAL) || "null")); }
    catch (problem) { return Promise.resolve(null); }
  }
  var write = kit.serial(function (value) {
    if (store) return store.set(KEY, value);
    try { window.localStorage.setItem(LOCAL, JSON.stringify(value)); } catch (problem) { return null; }
    return null;
  });
  function keep(force) {
    var at = audio.currentTime || 0, end = total();
    if (end && at >= end - 3) at = 0;                     // finished: the next visit starts from the beginning
    at = Math.round(at * 10) / 10;
    if (!force && (Date.now() - lastKept < 5000 || Math.abs(at - keptAt) < 1)) return;
    lastKept = Date.now();
    keptAt = at;
    write({ sig: String(data.sig || ""), at: at });
  }
  audio.addEventListener("timeupdate", function () { if (!audio.paused) keep(false); });
  audio.addEventListener("pause", function () { keep(true); });
  audio.addEventListener("ended", function () { keep(true); });
  window.addEventListener("pagehide", function () { keep(true); });
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden") keep(true); });
  readKept().then(function (kept) {
    if (!kept || kept.sig !== String(data.sig || "") || !(Number(kept.at) > 5) || audio.currentTime > 1) return;
    var at = Number(kept.at);
    function go() {
      if (total() && at >= total() - 3) return;
      seek(at);
      keptAt = at;
      if (resume) {
        resume.querySelector(".as-resume-text").textContent = kit.t("Continuing from {at}, where you stopped", { at: clock(at) });
        resume.hidden = false;
      }
    }
    if (audio.readyState >= 1) go(); else audio.addEventListener("loadedmetadata", go, { once: true });
  });
  if (resume) resume.querySelector(".as-restart").addEventListener("click", function () {
    seek(0);
    resume.hidden = true;
    keep(true);
  });
  audio.addEventListener("play", function () { if (resume) setTimeout(function () { resume.hidden = true; }, 4000); });

  paint();
})();
