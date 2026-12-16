// Pauses and "How to say it" in the voice studio (kinds/voice.py; after voice.js).
//   pauses         Short pause / Long pause write '[pause 0.5s]' / '[pause 1.5s]' where the cursor is; the engine
//                  makes them silence and never reads them (runtime/speech_audio.py marked_pieces), also when one
//                  paragraph is said again. A marker can be typed too: [pause 2s], [pause 300ms], [pause]
//   how to say it  this studio's own pronunciation list, in the format of CarlEgid's pronunciation dictionary
//                  (Settings > Voice; engine/assistant/speech/pronunciation_entries.py): a row is used or not, the
//                  word as written, how to say it, whole words only, same capitals. Kept in voice.json, sent with
//                  every generation; the engine rewrites the words before the voice reads (runtime/speech.py)
// It never builds markup from text.
(function (root) {
  "use strict";
  var studio = root.CarlEgidVoiceStudio;
  if (!studio) return;
  var t = studio.t, make = studio.make, text = studio.text, state = studio.state;
  var MAX_WORDS = 500, MAX_WORD = 80, MAX_SAY = 200;

  // ----- pauses ------------------------------------------------------------------------------------------------------
  function insertPause(length) {
    var value = text.value, start = text.selectionStart || 0, end = text.selectionEnd || start;
    var before = value.slice(0, start), after = value.slice(end);
    var mark = "[pause " + length + "]";
    var piece = (before && !/\s$/.test(before) ? " " : "") + mark + (after && !/^\s/.test(after) ? " " : "");
    text.focus();
    text.setRangeText(piece, start, end, "end");
    text.dispatchEvent(new Event("input", { bubbles: true }));
  }
  document.querySelectorAll(".vs-pause").forEach(function (button) {
    button.addEventListener("mousedown", function (event) { event.preventDefault(); });   // the caret stays in the text
    button.addEventListener("click", function () { insertPause(button.getAttribute("data-pause")); });
  });

  // ----- how to say it -----------------------------------------------------------------------------------------------
  var list = document.querySelector(".vs-word-list"), empty = document.querySelector(".vs-words-empty");
  var add = document.querySelector('[data-act="word-add"]');
  if (!list || !add) return;

  function checkbox(entry, key, label, title) {
    var wrap = make("label", "vs-word-flag"), box = make("input");
    box.type = "checkbox";
    box.checked = key === "whole_word" || key === "on" ? entry[key] !== false : !!entry[key];
    box.addEventListener("change", function () { entry[key] = box.checked; studio.changed(); });
    if (title) { wrap.title = title; box.setAttribute("aria-label", title); }
    wrap.append(box);
    if (label) wrap.append(make("span", "", label));
    return wrap;
  }
  function input(entry, key, label, limit, index) {
    var field = make("input", "vs-word-" + key);
    field.type = "text";
    field.value = entry[key] || "";
    field.maxLength = limit;
    field.placeholder = label;
    field.setAttribute("aria-label", label);
    field.setAttribute("data-w", key + index);
    field.addEventListener("input", function () { entry[key] = field.value; studio.changed(); });
    return field;
  }
  function render(focus) {
    list.replaceChildren();
    state.pronunciation.forEach(function (entry, index) {
      var row = make("li", "vs-word");
      var top = make("div", "vs-word-top");
      top.append(checkbox(entry, "on", "", t("Used: off, the line is kept")),
                 input(entry, "word", t("Written as"), MAX_WORD, index), make("span", "vs-word-arrow", "→"),
                 input(entry, "say", t("Say it as"), MAX_SAY, index),
                 studio.iconButton("vs-icon", "trash", t("Remove this pronunciation"), function () {
                   state.pronunciation.splice(index, 1);
                   studio.changed();
                   render(state.pronunciation.length ? "word" + Math.min(index, state.pronunciation.length - 1) : "");
                   if (!state.pronunciation.length) add.focus();
                 }));
      top.lastChild.setAttribute("data-w", "remove" + index);
      var flags = make("div", "vs-word-flags");
      flags.append(checkbox(entry, "whole_word", t("Whole words only")), checkbox(entry, "match_case", t("Same capitals")));
      row.append(top, flags);
      list.append(row);
    });
    empty.hidden = state.pronunciation.length > 0;
    add.disabled = state.pronunciation.length >= MAX_WORDS;
    var target = focus ? list.querySelector('[data-w="' + focus + '"]') : null;
    if (target) target.focus();
  }
  add.addEventListener("click", function () {
    state.pronunciation.push({ word: "", say: "", whole_word: true, match_case: false, on: true });
    render("word" + (state.pronunciation.length - 1));
  });
  list.addEventListener("keydown", function (event) {               // Enter in "say it as" adds the next row
    if (event.key !== "Enter" || !event.target.classList.contains("vs-word-say")) return;
    event.preventDefault();
    add.click();
  });
  render("");
})(window);
