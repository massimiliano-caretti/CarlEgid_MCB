// The voice studio (kind "voice"): a text read aloud with CarlEgid's voices through carlegid.speech (the `speech`
// capability, engine/assistant/artifacts/runtime/speech.py). The page keeps its text, voice, settings and history in
// voice.json and saves them as a new version (CarlEgidOffice.editor); the audio lives in the artifact's asset store
// and is played from there (the page cannot read it: its waveform comes with the generation, as peaks).
//
//   voice panel   the current voice; the picker: search, language / engine / gender filters, a preview button each
//   settings      speed, pitch (Piper, Kokoro), expressiveness and guidance (saved voices), language, wav / mp3, the
//                 engine a saved voice speaks with (Qwen3-TTS, Chatterbox, WhisperSpeech small / medium: those on
//                 this computer)
//   generate      a queued job, polled: its place in the queue, the sentences done, then the player
//   player        play / pause, the waveform to seek, download wav / mp3 (saved by CarlEgid's interface)
//   history       every generation: play, download, reuse its settings, delete (asked in the page)
//   my voices     the owner's saved voices: clone one (record or upload a sample, a name, the engine, the consent
//                 box), delete; "Upload a file" lists his recordings and samples first (voice_samples.js)
//   how to say it this studio's own pronunciation list and the pause buttons (voice_words.js): the list is saved in
//                 voice.json and sent with every generation; their file (data-tools) is loaded only for who can speak
(function (root) {
  "use strict";
  var O = root.CarlEgidOffice, t = O.t;
  var data = {};
  try { data = JSON.parse((document.getElementById("carlegid-source") || {}).textContent || "{}"); } catch (error) { data = {}; }
  var g = root.carlegid && root.carlegid.speech ? root.carlegid : null;
  var DEFAULTS = { speed: 1, pitch: 1, exaggeration: 0.5, cfg: 0.5, language: "", format: "wav", engine: "" };
  var CLONE_ENGINES = { qwen3tts: "Qwen3-TTS", chatterbox: "Chatterbox", whisperspeech: "WhisperSpeech small",
                        whisperspeech_medium: "WhisperSpeech medium" };
  // one honest line about each engine, under the clone chooser (clone_engines.py)
  var ENGINE_ABOUT = {
    qwen3tts: "Best Italian speaker similarity of these engines in its published report; Apache-2.0, no watermark",
    chatterbox: "Its audio carries an inaudible watermark (always on)",
    whisperspeech: "Experimental: best in English",
    whisperspeech_medium: "Experimental: best in English; larger and slower than the small one"
  };
  var MISSING = { environment: "its environment is not installed", helper: "its helper is missing",
                  models: "its models are not downloaded" };
  var Names = root.CarlEgidVoiceLabels, LANGS = Names.LANGS;      // voice_labels.js: never a person's name on screen
  function named(v) { return Names.label(v, t); }
  var ENGINES = { piper: "Piper", kokoro: "Kokoro", cloned: "Saved voice" };
  var SVG = function (body, fill) {
    return '<svg viewBox="0 0 24 24" fill="' + (fill ? "currentColor" : "none") + '" stroke="' + (fill ? "none" : "currentColor") +
      '" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + "</svg>";
  };
  var ICON = {
    play: SVG('<path d="M7 4.5v15l12.5-7.5z"/>', true), pause: SVG('<path d="M7 4h3.5v16H7zM13.5 4H17v16h-3.5z"/>', true),
    download: SVG('<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>'), reuse: SVG('<path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5"/>'),
    trash: SVG('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>'), check: SVG('<path d="M20 6 9 17l-5-5"/>'),
    chevron: SVG('<path d="m6 9 6 6 6-6"/>'), close: SVG('<path d="M6 6l12 12M18 6 6 18"/>')
  };
  function $(selector, scope) { return (scope || document).querySelector(selector); }
  function make(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function iconButton(cls, icon, label, onClick) {
    var b = make("button", cls);
    b.type = "button";
    b.innerHTML = ICON[icon];
    b.title = label;
    b.setAttribute("aria-label", label);
    b.addEventListener("click", function (event) { event.stopPropagation(); onClick(event); });
    return b;
  }
  function clock(seconds) {
    var s = Math.max(0, Math.floor(seconds || 0));
    return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }
  function plain(value) { return Object.assign({}, DEFAULTS, value || {}); }

  var state = { info: null, voices: [], voice: data.voice || "", settings: plain(data.settings),
                history: Array.isArray(data.history) ? data.history : [], current: null, busy: false, sample: null,
                previews: {}, pronunciation: Array.isArray(data.pronunciation) ? data.pronunciation : [] };
  // the complete entries of the pronunciation list, as voice.json keeps them (kinds/voice.py clean_words)
  function words() {
    return state.pronunciation.filter(function (w) { return w && String(w.word || "").trim() && String(w.say || "").trim(); })
      .map(function (w) {
        return { word: String(w.word).split(/\s+/).join(" ").trim(), say: String(w.say).split(/\s+/).join(" ").trim(),
                 whole_word: w.whole_word !== false, match_case: !!w.match_case, on: w.on !== false };
      });
  }
  var text = $(".vs-text"), count = $(".vs-count"), noticeLine = $(".vs-notice"), generateButton = $(".vs-generate");
  var audio = $(".vs-audio"), canvas = $(".vs-wave"), playButton = $(".vs-play");
  text.placeholder = t(text.getAttribute("data-t-placeholder") || "");
  $(".vs-search").placeholder = t("Search voices");
  $(".vs-mine").setAttribute("data-empty", t("No voices of your own yet: record or upload a file to clone one."));

  var editor = O.editor({
    files: function () {
      return { "voice.json": JSON.stringify({ text: text.value, voice: currentId(), settings: state.settings, history: state.history,
                                              pronunciation: words() }) };
    },
    status: $(".office-status"), dot: $(".office-dot")
  });
  $('[data-act="save"]').addEventListener("click", function () { editor.save(); });
  function notice(message) { noticeLine.textContent = message || ""; }

  // ----- voices --------------------------------------------------------------------------------------------------
  function find(wanted) {
    var w = String(wanted || "").trim().toLowerCase().replace(/ /g, "_");
    if (!w) return null;
    return state.voices.filter(function (v) { return v.id.toLowerCase() === w; })[0] ||
      state.voices.filter(function (v) {
        return v.name.toLowerCase().replace(/ /g, "_") === w || v.id.toLowerCase().split(":")[1] === w;
      })[0] || null;
  }
  function selected() { return find(state.voice); }
  function currentId() { var v = selected(); return v ? v.id : state.voice; }
  function hue(id) {
    var h = 0;
    for (var i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) % 360;
    return "hsl(" + h + ", 42%, 32%)";               // white letters at 4.5:1 or more on every hue
  }
  function avatar(v) {
    var a = make("span", "vs-avatar" + (v && v.engine === "cloned" ? " cloned" : ""),
      !v ? "?" : v.engine === "cloned" ? v.name.slice(0, 1).toUpperCase() : String(v.language || "").slice(0, 2).toUpperCase());
    a.style.setProperty("--vs-hue", hue(v ? v.id : "?"));
    a.setAttribute("aria-hidden", "true");
    return a;
  }
  function meta(v) {
    var parts = [t(LANGS[v.language] || v.language), t(ENGINES[v.engine] || v.engine)];
    if (v.gender) parts.push(t(v.gender === "female" ? "Female" : "Male"));
    return parts.join(" · ");
  }
  function voiceText(v, fallback) {
    var box = make("span", "vs-vtext");
    box.append(make("span", "vs-vname", v ? named(v) : fallback), make("span", "vs-vmeta", v ? meta(v) : t("Choose a voice")));
    box.lastChild.style.display = box.firstChild.style.display = "block";
    return box;
  }
  function renderCurrent() {
    var v = selected(), button = $(".vs-current");
    button.replaceChildren(avatar(v), voiceText(v, state.voice ? Names.fromId(state.voice, t) : t("Choose a voice")));
    var chevron = make("span", "vs-chevron");
    chevron.innerHTML = ICON.chevron;
    chevron.firstChild.setAttribute("width", "18");
    button.append(chevron);
    var cloned = !!(v && v.engine === "cloned");
    document.querySelectorAll("[data-setting]").forEach(function (node) {
      var name = node.getAttribute("data-setting");
      node.hidden = name === "pitch" ? cloned : (name === "exaggeration" || name === "cfg" || name === "language") ? !cloned
        : name === "engine" ? !(cloned && (v.engines || []).length > 1) : false;
    });
    fillEngines(v);
  }
  function engineLabel(id) {
    var row = ((state.info && state.info.clone_engines) || []).filter(function (e) { return e.id === id; })[0];
    var tag = row && row.default ? t("default") : row && (row.experimental || row.best_for === "en") ? t("experimental") : "";
    return (CLONE_ENGINES[id] || id) + (tag ? " (" + tag + ")" : "");
  }
  function speaksWith(v) {
    var wanted = state.settings.engine;
    return v && v.engine === "cloned" ? ((v.engines || []).indexOf(wanted) >= 0 ? wanted : v.speaks_with || "chatterbox") : "";
  }
  function fillEngines(v) {
    var select = $('[data-input="engine"]'), engines = v && v.engine === "cloned" ? v.engines || [] : [];
    select.replaceChildren();
    var own = make("option", "", t("The voice's own") + (v && v.speaks_with ? ": " + (CLONE_ENGINES[v.speaks_with] || v.speaks_with) : ""));
    own.value = "";
    select.append(own);
    engines.forEach(function (id) {
      var option = make("option", "", engineLabel(id));
      option.value = id;
      select.append(option);
    });
    select.value = engines.indexOf(state.settings.engine) >= 0 ? state.settings.engine : "";
  }
  function fillSelect(select, first, values) {
    var keep = select.value;
    select.replaceChildren();
    [["", first]].concat(values).forEach(function (pair) {
      var option = make("option", "", t(pair[1]));
      option.value = pair[0];
      select.append(option);
    });
    select.value = keep;
  }
  function fillFilters() {
    var langs = [];
    state.voices.forEach(function (v) { if (langs.indexOf(v.language) < 0) langs.push(v.language); });
    fillSelect($('[data-filter="language"]'), "All languages", langs.map(function (l) { return [l, LANGS[l] || l]; }));
    fillSelect($('[data-filter="engine"]'), "All engines", Object.keys(ENGINES).filter(function (e) {
      return state.voices.some(function (v) { return v.engine === e; });
    }).map(function (e) { return [e, ENGINES[e]]; }));
    fillSelect($('[data-filter="gender"]'), "Any gender", [["female", "Female"], ["male", "Male"]]);
    var language = $('[data-input="language"]');
    language.replaceChildren();
    Object.keys(LANGS).filter(function (l) { return l !== "multi"; }).forEach(function (l) {
      var option = make("option", "", t(LANGS[l]));
      option.value = l;
      language.append(option);
    });
    language.value = state.settings.language || "it";
  }
  function matches(v) {
    var q = $(".vs-search").value.trim().toLowerCase();
    var f = function (name) { return $('[data-filter="' + name + '"]').value; };
    return (!q || (named(v) + " " + meta(v)).toLowerCase().indexOf(q) >= 0) && (!f("language") || v.language === f("language")) &&
      (!f("engine") || v.engine === f("engine")) && (!f("gender") || v.gender === f("gender"));
  }
  function renderVoices() {
    var list = $(".vs-voices"), shown = state.voices.filter(matches), group = null, current = selected();
    list.replaceChildren();
    if (!shown.length) list.append(make("li", "vs-none", t(state.voices.length ? "No voice matches" : "No voices available yet.")));
    shown.forEach(function (v) {
      var label = v.engine === "cloned" ? t("My voices") : t(LANGS[v.language] || v.language);
      if (label !== group) { group = label; list.append(make("li", "vs-group", label)); }
      var row = make("li", "vs-voice");
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", current && current.id === v.id ? "true" : "false");
      row.tabIndex = 0;
      row.append(avatar(v), voiceText(v));
      if (current && current.id === v.id) { var c = make("span", "vs-check"); c.innerHTML = ICON.check; row.append(c); }
      row.append(iconButton("vs-preview", "play", t("Listen") + ": " + named(v), function (event) { preview(v, event.currentTarget); }));
      var choose = function () { state.voice = v.id; editor.changed(); renderCurrent(); renderVoices(); };
      row.addEventListener("click", choose);
      row.addEventListener("keydown", function (event) { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(); } });
      list.append(row);
    });
  }
  var previewAudio = new Audio();
  function preview(v, button) {
    if (!g) { notice(t("Open this AppliCE in CarlEgid to generate audio.")); return; }
    var play = function (src) { previewAudio.pause(); previewAudio.src = src; previewAudio.play().catch(function () {}); };
    var key = v.id + "|" + speaksWith(v);
    if (state.previews[key]) { play(state.previews[key]); return; }
    button.classList.add("busy");
    g.speech.preview(v.id, speaksWith(v)).then(function (answer) {
      state.previews[key] = answer.audio;
      play(answer.audio);
    }).catch(function (error) { notice(t("Not generated: {reason}", { reason: error.message })); })
      .then(function () { button.classList.remove("busy"); });
  }
  $(".vs-current").addEventListener("click", function () {
    var picker = $(".vs-picker"), open = picker.hidden;
    picker.hidden = !open;
    this.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) $(".vs-search").focus();
  });
  [".vs-search", '[data-filter="language"]', '[data-filter="engine"]', '[data-filter="gender"]'].forEach(function (s) {
    $(s).addEventListener("input", renderVoices);
  });

  function loadVoices(select) {
    if (!g) { notice(t("Open this AppliCE in CarlEgid to generate audio.")); generateButton.disabled = true; renderCurrent(); return; }
    g.speech.voices().then(function (info) {
      state.info = info;
      state.voices = Names.number(info.voices || []);
      if (select) state.voice = select;
      if (!selected() && state.voices.length && !state.voice) state.voice = state.voices[0].id;
      fillFilters();
      renderCurrent();
      renderVoices();
      renderMine();
      renderHistory();
      applyInfo();
    }).catch(function (error) { notice(error.message); });
  }
  function applyInfo() {
    var info = state.info || {};
    $('[data-input="format"] option[value="mp3"]').disabled = !info.mp3;
    $('[data-act="download-mp3"]').hidden = !info.mp3;
    $(".vs-clone").hidden = !info.is_owner;
    $('[data-act="clone-open"]').hidden = !info.can_clone;
    fillCloneEngines(info.clone_engines || []);
    $(".vs-share").hidden = !info.is_owner;
    $('[data-input="share"]').checked = info.shared === "allowed";
    generateButton.disabled = !info.can_speak;
    if (info.can_speak) loadTools();
    document.dispatchEvent(new CustomEvent("vs-busy"));
    if (!info.can_speak) notice(t("The owner has not allowed generating audio from a shared link."));
    counter();
  }

  var toolsAsked = false;          // the generator's tools (pauses, "How to say it"): a listener never loads them
  function loadTools() {
    var script = document.createElement("script"), src = $(".vs-main").getAttribute("data-tools");
    if (toolsAsked || !src) return;
    toolsAsked = true; script.src = src; document.head.appendChild(script);
  }
  // ----- settings and text ---------------------------------------------------------------------------------------
  function showSettings() {
    ["speed", "pitch", "exaggeration", "cfg"].forEach(function (name) {
      $('[data-input="' + name + '"]').value = state.settings[name];
      $('[data-out="' + name + '"]').textContent = Number(state.settings[name]).toFixed(2);
    });
    $('[data-input="format"]').value = state.settings.format === "mp3" ? "mp3" : "wav";
    $('[data-input="language"]').value = state.settings.language || "it";
    $('[data-input="engine"]').value = state.settings.engine || "";
  }
  ["speed", "pitch", "exaggeration", "cfg", "language", "format", "engine"].forEach(function (name) {
    $('[data-input="' + name + '"]').addEventListener("input", function (event) {
      var value = event.target.value;
      state.settings[name] = name === "language" || name === "format" || name === "engine" ? value : Number(value);
      showSettings();
      editor.changed();
    });
  });
  $('[data-act="reset"]').addEventListener("click", function () {
    state.settings = plain({ format: state.settings.format });
    showSettings();
    editor.changed();
  });
  function counter() {
    var limit = state.info && state.info.max_chars, n = text.value.length;
    count.textContent = limit ? t("{count} / {limit} characters", { count: n.toLocaleString(), limit: limit.toLocaleString() })
      : t("{count} characters", { count: n.toLocaleString() });
    count.classList.toggle("over", !!limit && n > limit);
  }
  text.addEventListener("input", function () { counter(); editor.changed(); });

  // ----- generating ----------------------------------------------------------------------------------------------
  var progress = $(".vs-progress"), progressBar = $(".vs-progress-bar span"), progressText = $(".vs-progress-text");
  function busy(on) {
    state.busy = on;
    generateButton.disabled = on || !(state.info && state.info.can_speak);
    generateButton.textContent = on ? t("Generating…") : t("Generate");
    progress.hidden = !on;
    document.dispatchEvent(new CustomEvent("vs-busy"));
  }
  function showJob(job) {
    progress.classList.toggle("waiting", job.status === "queued");
    progressBar.style.width = job.status === "queued" ? "" : Math.round(100 * job.done / Math.max(1, job.total)) + "%";
    progressText.textContent = job.status === "queued" ? t("Waiting: {count} ahead in the queue", { count: job.position })
      : t("Sentence {done} of {total}", { done: Math.min(job.done + 1, job.total), total: job.total });
  }
  // redo {entry, index, text}: one paragraph of entry's audio said again with its voice and settings
  // (assets/voice_paragraph.js), spliced in by the engine; the history gets the whole text
  function generate(redo) {
    redo = redo && redo.entry ? redo : null;
    var v = redo ? find(redo.entry.voice) || selected() : selected(), said = text.value;
    if (!g || state.busy) return;
    if (!v) { notice(t("Choose a voice")); return; }
    if (!said.trim()) { text.focus(); return; }
    var settings = Object.assign({}, redo ? redo.entry.settings || state.settings : state.settings);
    var request = { text: redo ? redo.text : said, voice: v.id, speed: settings.speed, pitch: settings.pitch,
                    exaggeration: settings.exaggeration, cfg: settings.cfg,
                    language: v.engine === "cloned" ? settings.language || "it" : "", format: settings.format,
                    engine: speaksWith(v), pronunciation: words().filter(function (w) { return w.on; }) };
    if (redo) Object.assign(request, { base: redo.entry.asset_id, paragraphs: redo.entry.paragraphs, paragraph: redo.index });
    notice("");
    busy(true);
    showJob({ status: "queued", position: 0, done: 0, total: 1 });
    g.speech.speak(request)
      .then(function poll(job) {
        if (job.status === "done") return finished(job.result, v, settings, said, redo);
        if (job.status === "failed") throw new Error(job.error);
        showJob(job);
        return new Promise(function (resolve) { setTimeout(resolve, 600); })
          .then(function () { return g.speech.job(job.job_id); }).then(poll);
      })
      .catch(function (error) { notice(t("Not generated: {reason}", { reason: error.message })); })
      .then(function () { busy(false); });
  }
  generateButton.addEventListener("click", function () { generate(); });
  function finished(result, v, settings, said, redo) {
    var entry = { id: "g" + Date.now().toString(36), text: said, voice: v.id, asset_id: result.asset_id, format: result.format,
                  duration: result.duration, peaks: packPeaks(result.peaks || []), created: result.created, settings: settings,
                  paragraphs: result.paragraphs || [] };
    state.history.unshift(entry);
    state.history = state.history.slice(0, 200);
    notice((redo ? t("Paragraph {n} said again", { n: redo.index + 1 }) + " · " : "")
      + t("Ready in {seconds} s", { seconds: result.seconds }) + (result.notice ? " " + result.notice : ""));
    load(entry);
    renderHistory();
    persist();
  }
  // the waveform kept in voice.json: one character a bar, 0-9a-z = loudness 0..35 (kinds/voice.py pack_peaks)
  function packPeaks(peaks) {
    return peaks.map(function (p) { return Math.round(Math.max(0, Math.min(1, Number(p) || 0)) * 35).toString(36); }).join("");
  }
  function unpackPeaks(packed) {
    if (Array.isArray(packed)) return packed;
    return String(packed || "").split("").map(function (ch) { return (parseInt(ch, 36) || 0) / 35; });
  }
  function persist() {
    if (!(state.info && state.info.is_owner)) { notice(t("Only in this session: the owner keeps the history")); return; }
    editor.changed();
    editor.save();
  }

  // ----- the player --------------------------------------------------------------------------------------------------
  function assetUrl(id) {
    var found = /^(\/a\/[^/]+\/(?:@[^/]+\/)?)/.exec(root.location.pathname);
    return (found ? found[1] : "./") + "_assets/" + encodeURIComponent(id);
  }
  function load(entry) {
    state.current = entry;
    $(".vs-player").hidden = false;
    audio.src = assetUrl(entry.asset_id);
    $(".vs-length").textContent = clock(entry.duration);
    playIcon();
    draw();
    renderHistory();
  }
  function playIcon() {
    var playing = !audio.paused && !audio.ended;
    playButton.innerHTML = ICON[playing ? "pause" : "play"];
    playButton.setAttribute("aria-label", t(playing ? "Pause" : "Play"));
    playButton.title = t(playing ? "Pause" : "Play");
  }
  function draw() {
    var entry = state.current, ratio = root.devicePixelRatio || 1, width = canvas.clientWidth || 600, height = 64;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    var c = canvas.getContext("2d");
    if (!c || !entry) return;
    c.setTransform(ratio, 0, 0, ratio, 0, 0);
    c.clearRect(0, 0, width, height);
    var styles = getComputedStyle(document.documentElement);
    var played = styles.getPropertyValue("--of-accent").trim() || "#ae5630", rest = styles.getPropertyValue("--of-border").trim() || "#ccc";
    var peaks = unpackPeaks(entry.peaks), fit = Math.max(8, Math.floor(width / 4));
    if (!peaks.length) peaks = [0.2];
    if (peaks.length > fit) {                    // a narrow player: fewer, wider bars (the loudest of each group)
      var step = peaks.length / fit, grouped = [];
      for (var k = 0; k < fit; k += 1) grouped.push(Math.max.apply(null, peaks.slice(Math.floor(k * step), Math.floor((k + 1) * step)) || [0]));
      peaks = grouped;
    }
    var bar = Math.max(2, width / peaks.length);
    var done = entry.duration ? (audio.currentTime || 0) / entry.duration : 0;
    peaks.forEach(function (p, i) {
      var h = Math.max(2, p * (height - 6)), x = i * bar;
      c.fillStyle = x / width <= done ? played : rest;
      c.fillRect(x + 0.5, (height - h) / 2, Math.max(1, bar - 1.5), h);
    });
    $(".vs-time").textContent = clock(audio.currentTime);
  }
  var frame = 0;
  function tick() { draw(); if (!audio.paused) frame = root.requestAnimationFrame(tick); }
  playButton.addEventListener("click", function () {
    if (!state.current) return;
    if (audio.paused) audio.play().catch(function (error) { notice(error.message); }); else audio.pause();
  });
  audio.addEventListener("play", function () { playIcon(); root.cancelAnimationFrame(frame); tick(); });
  audio.addEventListener("pause", playIcon);
  audio.addEventListener("ended", function () { playIcon(); draw(); });
  canvas.addEventListener("click", function (event) {
    if (!state.current || !state.current.duration) return;
    var box = canvas.getBoundingClientRect();
    audio.currentTime = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * state.current.duration;
    draw();
  });
  root.addEventListener("resize", draw);
  function download(entry, format) {
    if (!g || !entry) return;
    g.speech.download(entry.asset_id, format).catch(function (error) { notice(error.message); });
  }
  $('[data-act="download-wav"]').addEventListener("click", function () { download(state.current, "wav"); });
  $('[data-act="download-mp3"]').addEventListener("click", function () { download(state.current, "mp3"); });

  // ----- the history ---------------------------------------------------------------------------------------------
  function confirmRow(row, question, onYes) {
    if ($(".vs-confirm", row)) return;
    var box = make("div", "vs-confirm"), yes = make("button", "danger", t("Yes, delete")), no = make("button", "", t("Cancel"));
    yes.type = no.type = "button";
    box.append(make("span", "", question), yes, no);
    yes.addEventListener("click", function (event) { event.stopPropagation(); onYes(); });
    no.addEventListener("click", function (event) { event.stopPropagation(); box.remove(); });
    row.append(box);
  }
  function renderHistory() {
    var list = $(".vs-history-list");
    list.replaceChildren();
    $(".vs-empty").hidden = state.history.length > 0;
    state.history.forEach(function (entry) {
      var row = make("li", state.current && state.current.id === entry.id ? "current" : ""), v = find(entry.voice);
      var body = make("div");
      var when = entry.created ? new Date(entry.created).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "";
      body.append(make("div", "vs-h-text", entry.text), make("div", "vs-h-meta",
        [v ? named(v) : Names.fromId(entry.voice, t), clock(entry.duration), (entry.format || "wav").toUpperCase(), when].filter(Boolean).join(" · ")));
      var actions = make("div", "vs-h-actions");
      actions.append(
        iconButton("vs-icon", "download", t(entry.format === "mp3" ? "Download MP3" : "Download WAV"), function () { download(entry, entry.format || "wav"); }),
        iconButton("vs-icon", "reuse", t("Use these settings"), function () {
          text.value = entry.text;
          state.voice = entry.voice;
          state.settings = plain(entry.settings);
          showSettings(); renderCurrent(); renderVoices(); counter(); editor.changed();
        }),
        iconButton("vs-icon", "trash", t("Delete"), function () {
          confirmRow(row, t("Delete this generation?"), function () {
            state.history = state.history.filter(function (item) { return item.id !== entry.id; });
            if (state.current && state.current.id === entry.id) { audio.pause(); state.current = null; $(".vs-player").hidden = true; }
            renderHistory();
            persist();
          });
        }));
      row.append(iconButton("vs-h-play", "play", t("Play"), function () { load(entry); audio.play().catch(function () {}); }), body, actions);
      list.append(row);
    });
  }

  // ----- my voices: cloning ----------------------------------------------------------------------------------------
  var form = $(".vs-clone-form"), sampleAudio = $(".vs-sample"), cloneStatus = $(".vs-clone-status");
  var nameInput = $('[data-input="clone-name"]'), consent = $('[data-input="consent"]'), create = $('[data-act="clone-create"]');
  var cloneEngine = $('[data-input="clone-engine"]'), engineNote = $(".vs-engine-note"), engineAbout = $(".vs-engine-about");
  function describeEngine() {
    engineAbout.textContent = ENGINE_ABOUT[cloneEngine.value] ? t(ENGINE_ABOUT[cloneEngine.value]) : "";
    engineAbout.hidden = !engineAbout.textContent || cloneEngine.parentNode.hidden;
  }
  cloneEngine.addEventListener("change", describeEngine);
  // the engines a new voice can be made for (Qwen3-TTS first, the default) and why one is missing
  function fillCloneEngines(rows) {
    var keep = cloneEngine.value, missing = [];
    cloneEngine.replaceChildren();
    rows.forEach(function (row) {
      if (!row.available) { missing.push(t("{engine} is not available: {reason}", { engine: CLONE_ENGINES[row.id] || row.id, reason: t(MISSING[row.reason] || row.reason) })); return; }
      var option = make("option", "", engineLabel(row.id));
      option.value = row.id;
      cloneEngine.append(option);
    });
    var preferred = rows.filter(function (row) { return row.available && row.default; })[0];
    cloneEngine.value = keep && $('option[value="' + keep + '"]', cloneEngine) ? keep : preferred ? preferred.id : "chatterbox";
    if (!cloneEngine.value && cloneEngine.options.length) cloneEngine.selectedIndex = 0;
    cloneEngine.parentNode.hidden = cloneEngine.options.length < 2;
    engineNote.textContent = missing.join(" ");
    engineNote.hidden = !missing.length;
    var usable = rows.filter(function (row) { return row.available; }).map(function (row) { return row.id; });
    $(".vs-mark").textContent = usable.length === 1 && usable[0] === "chatterbox" ? t("Cloned voices carry an inaudible audio watermark")
      : t("Chatterbox marks its audio with an inaudible watermark; the other engines do not");
    describeEngine();
  }
  function renderMine() {
    var list = $(".vs-mine");
    list.replaceChildren();
    state.voices.filter(function (v) { return v.engine === "cloned"; }).forEach(function (v) {
      var row = make("li");
      row.append(avatar(v), voiceText(v), iconButton("vs-icon", "trash", t("Delete"), function () {
        confirmRow(row, t("Delete the voice {name}? It goes to the trash of your voices.", { name: v.name }), function () {
          g.speech.deleteVoice(v.id).then(function () {
            if (state.voice === v.id) state.voice = "";
            Object.keys(state.previews).forEach(function (key) { if (key.split("|")[0] === v.id) delete state.previews[key]; });
            loadVoices();
          }).catch(function (error) { cloneStatus.textContent = error.message; });
        });
      }));
      list.append(row);
    });
  }
  function ready() { create.disabled = !(state.sample && nameInput.value.trim() && consent.checked); }
  function setSample(blob) {
    state.sample = blob;
    if (sampleAudio.src) URL.revokeObjectURL(sampleAudio.src);
    sampleAudio.src = URL.createObjectURL(blob);
    sampleAudio.hidden = false;
    $(".vs-sample-info").textContent = "";
    sampleAudio.onloadedmetadata = function () {
      if (isFinite(sampleAudio.duration)) $(".vs-sample-info").textContent = t("Sample: {seconds} s", { seconds: sampleAudio.duration.toFixed(1) });
    };
    ready();
  }
  $('[data-act="clone-open"]').addEventListener("click", function () { form.hidden = false; nameInput.focus(); });
  // "Upload a file": the owner's recordings and samples first, the computer's files from there (voice_samples.js)
  var chooser = root.CarlEgidVoiceSamples ? root.CarlEgidVoiceSamples({ g: g, t: t, button: $('[data-act="upload"]'),
    input: $('[data-input="sample"]'), panel: $(".vs-samples"), iconButton: iconButton, setSample: setSample,
    status: function (message) { cloneStatus.textContent = message || ""; } }) : null;
  $('[data-act="clone-cancel"]').addEventListener("click", function () {
    form.hidden = true; cloneStatus.textContent = ""; if (chooser) chooser.close();
  });
  $('[data-act="record"]').addEventListener("click", function () {
    cloneStatus.textContent = "";
    g.speech.record({ max_seconds: 60 }).then(setSample).catch(function (error) { if (error.status !== 499) cloneStatus.textContent = error.message; });
  });
  $('[data-input="sample"]').addEventListener("change", function (event) {
    var file = event.target.files && event.target.files[0];
    if (file) setSample(file);
  });
  nameInput.addEventListener("input", ready);
  consent.addEventListener("change", ready);
  create.addEventListener("click", function () {
    if (!consent.checked || !state.sample) return;
    create.disabled = true;
    cloneStatus.textContent = t("Creating the voice…");
    g.speech.clone({ name: nameInput.value.trim(), sample: state.sample, consent: true, engine: cloneEngine.value || null }).then(function (answer) {
      cloneStatus.textContent = t("Voice {name} created", { name: answer.voice.name });
      form.hidden = true;
      consent.checked = false;
      nameInput.value = "";
      state.sample = null;
      sampleAudio.hidden = true;
      editor.changed();
      loadVoices(answer.voice.id);
    }).catch(function (error) { cloneStatus.textContent = error.message; ready(); });
  });
  $('[data-input="share"]').addEventListener("change", function (event) {
    g.speech.share(event.target.checked).catch(function (error) { event.target.checked = !event.target.checked; notice(error.message); });
  });

  showSettings();
  counter();
  renderHistory();
  if (state.history.length) { state.current = state.history[0]; load(state.history[0]); }
  loadVoices();
  window.CarlEgidVoiceStudio = { state: state, text: text, generate: generate, canSpeak: function () {
    return !!(g && state.info && state.info.can_speak && !state.busy);
  }, changed: function () { editor.changed(); }, t: t, iconButton: iconButton, make: make };
})(window);
