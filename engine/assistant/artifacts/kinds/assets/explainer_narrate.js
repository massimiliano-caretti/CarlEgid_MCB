// The animated explanation's narration panel (kinds/explainer.py; loaded for the owner or an editor only by
// assets/edit_boot.js, with assets/edit_core.js for its translations and assets/voice_labels.js for the voices'
// neutral names): a voice of this computer ("Italian · female 1", never a person's name) and "Generate narration".
// The steps' texts (each caption, or its 'say:' line; window.CarlEgidEditData.texts) go as one job, a paragraph a
// step, into the voice studio's queue through carlegid.speech (runtime/speech.py: one synthesis at a time in the
// whole engine; nothing runs until this button is pressed); the job can be cancelled. When it
// is done the page saves narration.json (the audio's asset id, the voice, each step's text and [start, end]) as a new
// version, and the page drawn again plays each step's part (assets/explainer.js). "Remove the narration" deletes it.
// Nothing is sent to a cloud service. It never builds markup from text.
(function (root) {
  "use strict";
  var E = root.CarlEgidEdit, Names = root.CarlEgidVoiceLabels, given = (E && E.data) || {};
  var host = document.querySelector(".ex");
  if (!E || !Names || !host || host.classList.contains("ex-none")) return;
  var t = E.t, el = E.el, g = root.carlegid && root.carlegid.speech ? root.carlegid : null;
  var texts = Array.isArray(given.texts) ? given.texts : [], kept = given.narration || null;
  var SAYABLE = /[\p{L}\p{N}]/u, POLL_MS = 700;

  var panel = el("section", "exn");
  panel.setAttribute("aria-label", t("Narration"));
  var head = el("div", "exn-head");
  head.appendChild(el("h2", "", t("Narration")));
  var state = el("p", "exn-state");
  var row = el("div", "exn-row");
  var label = el("label", "exn-voice"), select = el("select");
  label.appendChild(el("span", "", t("Voice")));
  label.appendChild(select);
  var go = button(t("Generate narration"), "exn-go ce-primary", generate);
  var stop = button(t("Cancel"), "exn-stop", cancel);
  var drop = button(t("Remove the narration"), "exn-drop", remove);
  stop.hidden = true;
  row.appendChild(label);
  row.appendChild(go);
  row.appendChild(stop);
  row.appendChild(drop);
  var progress = el("div", "exn-progress"), bar = el("span");
  progress.appendChild(bar);
  progress.hidden = true;
  var status = el("p", "exn-status");
  status.setAttribute("aria-live", "polite");
  panel.appendChild(head);
  panel.appendChild(state);
  panel.appendChild(row);
  panel.appendChild(progress);
  panel.appendChild(status);
  host.appendChild(panel);

  function button(text, cls, run) {
    var b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", run);
    return b;
  }
  function say(text) { status.textContent = text || ""; }

  // ----- what is narrated now ------------------------------------------------------------------------------------
  function sayable(text) { return SAYABLE.test(String(text || "")); }
  function summary() {
    var steps = kept && Array.isArray(kept.steps) ? kept.steps : [], narrated = 0, changed = 0;
    texts.forEach(function (text, index) {
      var entry = steps[index];
      if (!sayable(text)) return;
      if (entry && entry.text === text) narrated += 1; else if (kept) changed += 1;
    });
    if (!kept || !narrated) {
      state.textContent = t("Not narrated yet: each step's caption, or its 'say:' line, is read aloud by a voice of this computer.");
    } else {
      state.textContent = t("Narrated: {count} of {total} steps", { count: narrated, total: texts.length })
        + (changed ? " · " + t("{count} steps changed since the narration: generate it again to narrate them", { count: changed }) : "");
    }
    go.textContent = kept && narrated ? t("Generate the narration again") : t("Generate narration");
    drop.hidden = !kept;
  }
  summary();

  // ----- voices ----------------------------------------------------------------------------------------------------
  var voices = [], info = null, busy = false, jobId = "";
  function language() { return (document.documentElement.getAttribute("data-lang") || navigator.language || "it").slice(0, 2).toLowerCase(); }
  function fill() {
    select.textContent = "";
    Names.number(voices);
    voices.forEach(function (v) {
      var option = el("option", "", Names.label(v, t));
      option.value = v.id;
      select.appendChild(option);
    });
    var wanted = kept && kept.voice, mine = language();
    var chosen = voices.filter(function (v) { return v.id === wanted; })[0]
      || voices.filter(function (v) { return v.engine !== "cloned" && v.language === mine; })[0] || voices[0];
    if (chosen) select.value = chosen.id;
    ready();
  }
  function ready() {
    var can = !!(g && info && info.can_speak && voices.length && !busy && texts.some(sayable));
    go.disabled = !can;
    select.disabled = busy || !voices.length;
    drop.disabled = busy;
  }
  if (!g) {
    say(t("Open this AppliCE in CarlEgid to generate audio."));
    go.disabled = true;
    select.disabled = true;
  } else {
    Promise.resolve(g.speech.voices()).then(function (answer) {
      info = answer || {};
      voices = Array.isArray(info.voices) ? info.voices : [];
      if (!info.can_speak) say(t("The owner has not allowed generating audio from a shared link."));
      else if (!voices.length) say(t("No voices available yet."));
      fill();
    }).catch(function (error) { say(t("Not generated: {reason}", { reason: (error && error.message) || String(error) })); ready(); });
  }

  // ----- generating --------------------------------------------------------------------------------------------------
  function working(on) {
    busy = on;
    stop.hidden = !on;
    progress.hidden = !on;
    if (!on) { bar.style.width = "0"; progress.classList.remove("waiting"); }
    ready();
  }
  function show(job) {
    progress.classList.toggle("waiting", job.status === "queued");
    bar.style.width = job.status === "queued" ? "" : Math.round(100 * job.done / Math.max(1, job.total)) + "%";
    say(job.status === "queued" ? t("Waiting: {count} ahead in the queue", { count: job.position })
      : t("Sentence {done} of {total}", { done: Math.min(job.done + 1, job.total), total: job.total }));
  }
  function generate() {
    if (busy || !g) return;
    var v = voices.filter(function (item) { return item.id === select.value; })[0];
    var chosen = [];
    texts.forEach(function (text, index) { if (sayable(text)) chosen.push(index); });
    if (!v) return;
    if (!chosen.length) { say(t("No step has a caption to say")); return; }
    var request = { text: chosen.map(function (index) { return texts[index]; }).join("\n\n"), voice: v.id, format: "wav",
                    language: v.engine === "cloned" ? (v.language && v.language !== "multi" ? v.language : language()) : "" };
    working(true);
    show({ status: "queued", position: 0, done: 0, total: chosen.length });
    Promise.resolve(g.speech.speak(request)).then(function poll(job) {
      jobId = job.job_id || jobId;
      if (job.status === "done") return finished(job.result, v, chosen);
      if (job.status === "failed") throw new Error(job.error);
      show(job);
      return new Promise(function (resolve) { setTimeout(resolve, POLL_MS); })
        .then(function () { return g.speech.job(jobId); }).then(poll);
    }).catch(function (error) {
      var reason = (error && error.message) || String(error);
      say(reason === "Cancelled" || reason === t("Cancelled") ? t("Cancelled") : t("Not generated: {reason}", { reason: reason }));
    }).then(function () { jobId = ""; working(false); });
  }
  function cancel() {
    if (!jobId || !g.speech.cancel) return;
    stop.disabled = true;
    Promise.resolve(g.speech.cancel(jobId)).catch(function () { return null; }).then(function () { stop.disabled = false; });
  }
  function finished(result, v, chosen) {
    var spans = result && Array.isArray(result.paragraphs) ? result.paragraphs : [];
    if (spans.length !== chosen.length) { say(t("The narration could not be matched to the steps: generate it again")); return null; }
    var steps = texts.map(function () { return null; });
    chosen.forEach(function (index, n) { steps[index] = { text: texts[index], start: spans[n][0], end: spans[n][1] }; });
    var record = { voice: v.id, asset_id: result.asset_id, format: result.format || "wav", duration: result.duration || 0,
                   created: result.created || "", steps: steps };
    return save({ "narration.json": JSON.stringify(record, null, 1) + "\n" }, t("Narration saved"), record);
  }
  function save(files, done, record) {
    if (typeof g.publish !== "function") return null;
    return Promise.resolve(g.publish({ files: files, label: t("Narration") })).then(function () {
      kept = record;
      summary();
      say(done);
      if (typeof g.refresh === "function") g.refresh();
    });
  }
  function remove() {
    if (busy || !g || !kept) return;
    Promise.resolve(save({ "narration.json": null }, t("Narration removed"), null))
      .catch(function (error) { say(t("Not generated: {reason}", { reason: (error && error.message) || String(error) })); });
  }
})(window);
