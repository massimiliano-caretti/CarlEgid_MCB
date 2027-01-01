// @ts-check
/**
 * One row of the pronunciation dictionary editor (pronunciation_editor.js): the word, how it is said, its optional
 * phonemes, its language and its rules. The row edits the entry object in place and calls `changed`.
 */

import { LANGUAGES, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

/** An empty entry with the engine's defaults (engine/assistant/speech/pronunciation_entries.py). */
export function newEntry() {
  return { word: "", say: "", ipa: "", language: "", whole_word: true, match_case: false, regex: false, on: true };
}

/**
 * @param {any} entry
 * @param {{editable: boolean, regexAllowed: boolean, changed: () => void, listen: () => void, remove: () => void}} options
 */
export function entryRow(entry, { editable, regexAllowed, changed, listen, remove }) {
  const text = (key, placeholder, width) => {
    const input = el("input", { type: "text", value: entry[key] || "", placeholder, disabled: !editable, style: `flex:${width};min-width:90px`, title: placeholder });
    input.addEventListener("input", () => { entry[key] = input.value; changed(); });
    return input;
  };
  const flag = (key, label, title) => {
    const box = el("input", { type: "checkbox", checked: Boolean(entry[key]), disabled: !editable });
    box.addEventListener("change", () => { entry[key] = box.checked; changed(); });
    return el("label.checkbox-row", { title, style: "margin:0" }, [box, label]);
  };
  const language = el("select", { disabled: !editable, title: t("Language") }, [
    el("option", { value: "", text: t("All languages"), selected: !entry.language }),
    ...LANGUAGES.map((item) => el("option", { value: item.code, text: item.name, selected: entry.language === item.code })),
    ...(entry.language && !LANGUAGES.some((item) => item.code === entry.language)
      ? [el("option", { value: entry.language, text: entry.language, selected: true })] : []),
  ]);
  language.addEventListener("change", () => { entry.language = language.value; changed(); });
  return el("div.memory-item.pronunciation-row", { style: "display:flex;flex-wrap:wrap;gap:6px;align-items:center" }, [
    flag("on", "", t("On: the voice uses this word (off, it is kept)")),
    text("word", t("Written"), 2),
    text("say", t("Said as"), 2),
    text("ipa", t("Phonemes (IPA, optional)"), 2),
    language,
    flag("whole_word", t("Whole word"), t("Only as a whole word, not inside longer words")),
    flag("match_case", t("Match case"), t("Only with the same capital and small letters")),
    regexAllowed || entry.regex ? flag("regex", t("Pattern"), t("The written form is a regular expression (shared entries only)")) : null,
    el("button.icon-button", { title: t("Listen"), onclick: listen }, [icon(ICONS.speaker)]),
    editable ? el("button.icon-button", { title: t("Remove"), onclick: remove }, [icon(ICONS.trash)]) : null,
  ]);
}
