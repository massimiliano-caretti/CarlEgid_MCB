// One paragraph said again (kinds/voice.py; after voice.js): "Regenerate this paragraph" sends only the paragraph the
// cursor is in, with the newest generation's voice and settings, and the engine splices it into that audio
// (runtime/speech.py: base, paragraphs, paragraph), keeping the rest as it was. The button works when the newest
// audio was made from as many paragraphs as the text has and every other paragraph is unchanged; otherwise the
// whole text is generated again with Generate. The paragraph is sent with its pause markers ('[pause 1s]'): the engine
// keeps their silence; a paragraph of markers only says nothing and is no paragraph of the audio.
(function (root) {
  "use strict";
  var studio = root.CarlEgidVoiceStudio, button = document.querySelector(".vs-redo");
  if (!studio || !button) return;
  var text = studio.text, SAYABLE = /[\p{L}\p{N}]/u;
  // runtime/speech_audio.py PAUSE_MARK
  var PAUSE = /\[\s*(?:pause|pausa)(?:\s*[:=]?\s*\d{1,3}(?:[.,]\d{1,3})?\s*(?:ms|s|sec|secs|seconds|secondi)?)?\s*\]/gi;

  // the paragraphs with something to say, as the engine splits them (speech_audio.pieces: blank lines)
  function paragraphs(value) {
    var found = [], gap = /\n\s*\n+/g, last = 0, match;
    function keep(start, end) {
      var piece = value.slice(start, end);
      if (SAYABLE.test(piece.replace(PAUSE, ""))) found.push({ start: start, end: end, text: piece.trim() });
    }
    while ((match = gap.exec(value))) { keep(last, match.index); last = gap.lastIndex; }
    keep(last, value.length);
    return found;
  }
  function target() {
    var entry = studio.state.history[0], now = paragraphs(text.value);
    if (!entry || !entry.paragraphs || now.length < 2 || entry.paragraphs.length !== now.length) return null;
    var before = paragraphs(entry.text || "");
    if (before.length !== now.length) return null;
    var caret = text.selectionStart || 0, index = now.length - 1;
    for (var at = 0; at < now.length; at++) if (caret <= now[at].end) { index = at; break; }
    for (var other = 0; other < now.length; other++) {
      if (other !== index && now[other].text !== before[other].text) return null;   // more than this one changed
    }
    return { entry: entry, index: index, text: now[index].text };
  }
  function update() {
    var found = studio.canSpeak() ? target() : null;
    button.disabled = !found;
    button.dataset.paragraph = found ? String(found.index + 1) : "";
  }
  button.addEventListener("click", function () {
    var found = studio.canSpeak() && target();
    if (found) studio.generate(found);
  });
  ["input", "keyup", "click", "select", "focus"].forEach(function (name) { text.addEventListener(name, update); });
  document.addEventListener("vs-busy", update);
  document.addEventListener("click", function () { setTimeout(update, 0); });
  update();
})(window);
