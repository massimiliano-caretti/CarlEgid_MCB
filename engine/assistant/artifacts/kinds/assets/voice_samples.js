// The voice studio's sample chooser (kind "voice", loaded before voice.js): "Upload a file" in the clone form opens
// first the owner's own samples, newest first: the recordings made with "Record" (kept by CarlEgid in
// data/voices/<user>/recordings/) and the samples of his saved voices (carlegid.speech.samples, runtime/
// speech_samples.py). Each row: its name, date and length, a play button; choosing one makes it the sample
// (carlegid.speech.sample: a File). "Other file from the computer…" opens the page's own file input, unchanged.
// Outside CarlEgid (no carlegid.speech) the button opens the file input directly.
//
//   CarlEgidVoiceSamples({g, t, button, input, panel, iconButton, setSample, status})  -> {open, close, refresh}
(function (root) {
  "use strict";

  function make(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function clock(seconds) {
    var s = Math.max(0, Math.round(seconds || 0));
    return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }
  function when(iso) {
    var date = new Date(iso);
    if (isNaN(date.getTime())) return "";
    try { return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }
    catch (error) { return date.toISOString().slice(0, 16).replace("T", " "); }
  }

  root.CarlEgidVoiceSamples = function (o) {
    var t = o.t, panel = o.panel, files = {}, player = new Audio(), playing = null, loaded = false;
    var list = make("ul", "vs-sample-list"), empty = make("p", "vs-note vs-samples-empty");
    var head = make("div", "vs-samples-head"), title = make("span", "vs-samples-title", t("Your recordings and samples"));
    var other = make("button", "vs-samples-other", t("Other file from the computer…"));
    other.type = "button";
    head.append(title, o.iconButton("vs-icon", "close", t("Close"), function () { close(); }));
    panel.replaceChildren(head, list, empty, other);
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", t("Your recordings and samples"));

    function stop() {
      player.pause();
      if (playing) { playing.classList.remove("on"); playing.setAttribute("aria-pressed", "false"); }
      playing = null;
    }
    function file(id) {                       // fetched once a sample: playing it then choosing it costs one call
      if (!files[id]) files[id] = o.g.speech.sample(id).catch(function (error) { delete files[id]; throw error; });
      return files[id];
    }
    function play(row, button) {
      if (playing === button) { stop(); return; }
      stop();
      button.classList.add("busy");
      file(row.id).then(function (sample) {
        if (player.src) URL.revokeObjectURL(player.src);
        player.src = URL.createObjectURL(sample);
        playing = button;
        button.classList.add("on");
        button.setAttribute("aria-pressed", "true");
        return player.play();
      }).catch(function (error) { o.status(error.message); stop(); })
        .then(function () { button.classList.remove("busy"); });
    }
    player.addEventListener("ended", stop);
    function choose(row, node) {
      node.classList.add("busy");
      file(row.id).then(function (sample) { stop(); o.setSample(sample); close(); o.button.focus(); })
        .catch(function (error) { o.status(error.message); })
        .then(function () { node.classList.remove("busy"); });
    }
    function label(row) {
      return row.kind === "recording" ? t("Recording") : t("Sample of {name}", { name: row.name });
    }
    function render(rows) {
      list.replaceChildren();
      rows.forEach(function (row) {
        var item = make("li", "vs-sample-row"), pick = make("button", "vs-sample-pick");
        pick.type = "button";
        pick.dataset.sample = row.id;
        var meta = [when(row.created)];
        if (typeof row.seconds === "number") meta.push(clock(row.seconds));
        pick.append(make("span", "vs-vname", label(row)), make("span", "vs-vmeta", meta.filter(Boolean).join(" · ")));
        pick.addEventListener("click", function () { choose(row, pick); });
        var listen = o.iconButton("vs-preview", "play", t("Listen") + ": " + label(row), function (event) {
          play(row, event.currentTarget);
        });
        item.append(listen, pick);
        list.append(item);
      });
      empty.textContent = rows.length ? "" : t("No recordings yet: press Record, or choose a file from the computer.");
      empty.hidden = !!rows.length;
    }
    function refresh() {
      empty.hidden = false;
      empty.textContent = t("Loading…");
      return o.g.speech.samples().then(function (answer) { loaded = true; render(answer.samples || []); })
        .catch(function (error) { render([]); empty.textContent = error.message; });
    }
    function open() {
      if (!o.g) { o.input.click(); return; }
      panel.hidden = false;
      o.button.setAttribute("aria-expanded", "true");
      refresh().then(function () {
        var first = panel.querySelector(".vs-sample-pick") || other;
        if (!panel.hidden) first.focus();
      });
    }
    function close() {
      stop();
      panel.hidden = true;
      o.button.setAttribute("aria-expanded", "false");
    }
    other.addEventListener("click", function () { close(); o.input.click(); });
    panel.addEventListener("keydown", function (event) { if (event.key === "Escape") { event.preventDefault(); close(); o.button.focus(); } });
    o.button.setAttribute("aria-haspopup", "dialog");
    o.button.setAttribute("aria-expanded", "false");
    o.button.addEventListener("click", function () { if (panel.hidden) open(); else close(); });
    return { open: open, close: close, refresh: refresh, loaded: function () { return loaded; },
             forget: function () { files = {}; } };
  };
})(window);
