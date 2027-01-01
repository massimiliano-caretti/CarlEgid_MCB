// What the voice studio calls a voice (assets/voice.js): no person's name. The voices of the speech engines come
// with person-like ids and names (a Kokoro "if_..." code, a Piper speaker); the page shows a neutral, descriptive
// label instead, "Italian · female 1": the language, the gender and a number within that language and gender (in
// the order of the engines, then of the ids, so it stays the same while the same voices are installed). The ids stay
// in voice.json and the settings, never on screen. A voice the owner saved and named himself keeps his name.
//   CarlEgidVoiceLabels.number(voices)   gives each voice its number (v.nth)
//   CarlEgidVoiceLabels.label(v, t)      its label, in the page's language (t: the page's translation)
//   CarlEgidVoiceLabels.fromId(id, t)    a label for a voice that is not listed (a history entry, a voice id from
//                                        a script): its language and gender when the id tells them, else "Voice"
//   CarlEgidVoiceLabels.LANGS            language code -> its English name (translated by t)
(function (root) {
  "use strict";
  var LANGS = { it: "Italian", en: "English", es: "Spanish", fr: "French", de: "German", pt: "Portuguese", ja: "Japanese",
                zh: "Chinese", hi: "Hindi", multi: "Multilingual" };
  // Kokoro's codes: the first letter is the language, the second the gender (runtime/speech_voices.py)
  var KOKORO_LANGUAGES = { i: "it", a: "en", b: "en", e: "es", f: "fr", p: "pt", j: "ja", z: "zh", h: "hi" };
  var KOKORO_GENDERS = { f: "female", m: "male" };
  var ENGINE_ORDER = ["piper", "kokoro", "cloned"];

  function number(voices) {
    var seen = {};
    voices.filter(function (v) { return v.engine !== "cloned"; }).slice().sort(function (a, b) {
      return (ENGINE_ORDER.indexOf(a.engine) - ENGINE_ORDER.indexOf(b.engine)) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
    }).forEach(function (v) {
      var key = v.language + "|" + (v.gender || "");
      seen[key] = (seen[key] || 0) + 1;
      v.nth = seen[key];
    });
    return voices;
  }

  function describe(language, gender, nth, t) {
    var head = t(LANGS[language] || "Voice");
    var tail = gender === "female" ? t("female {n}", { n: nth }) : gender === "male" ? t("male {n}", { n: nth })
      : t("voice {n}", { n: nth });
    return nth ? head + " · " + tail : head + (gender ? " · " + t(gender === "female" ? "Female" : "Male") : "");
  }

  function label(v, t) {
    if (!v) return t("Voice");
    if (v.engine === "cloned") return v.name;
    return describe(v.language, v.gender, v.nth || 0, t);
  }

  function fromId(id, t) {
    var parts = String(id || "").split(":"), code = parts.length > 1 ? parts[1] : "";
    if (parts[0] === "cloned" && code) return code.replace(/_/g, " ");
    if (parts[0] === "kokoro" && KOKORO_LANGUAGES[code.charAt(0)] && KOKORO_GENDERS[code.charAt(1)]) {
      return describe(KOKORO_LANGUAGES[code.charAt(0)], KOKORO_GENDERS[code.charAt(1)], 0, t);
    }
    return t("Voice");
  }

  root.CarlEgidVoiceLabels = { number: number, label: label, fromId: fromId, LANGS: LANGS };
})(window);
