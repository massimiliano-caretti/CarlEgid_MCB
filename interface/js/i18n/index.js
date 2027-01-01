/**
 * Interface translations.
 *
 * The source language of the interface is English: every user-visible string is
 * written in English in the code and passed through t(). A catalog
 * (interface/i18n/<code>.json) maps each English string to its translation;
 * a missing entry falls back to English.
 *
 *   t("Delete")                              -> "Elimina"
 *   t("Hello {name}!", { name: "Anna" })     -> "Ciao Anna!"
 *
 * Language choice: the one saved in the preferences, otherwise the keyboard
 * layout is inspected (QWERTZ -> German, AZERTY -> French, ...); when the layout
 * says nothing about the language (US layout, unsupported browser) English is used.
 */

// The languages of the interface: the one list to extend (scripts/i18n/language_tools.py makes the catalogs and lists
// the strings to translate; scripts/i18n/extract_i18n.py checks every language listed here)
export const LANGUAGES = [
  { code: "en", name: "English", locale: "en-GB" },
  { code: "it", name: "Italiano", locale: "it-IT" },
  { code: "fr", name: "Français", locale: "fr-FR" },
  { code: "es", name: "Español", locale: "es-ES" },
  { code: "de", name: "Deutsch", locale: "de-DE" },
  { code: "pt", name: "Português", locale: "pt-PT" },
  { code: "nl", name: "Nederlands", locale: "nl-NL" },
  { code: "ru", name: "Русский", locale: "ru-RU" },
  { code: "zh", name: "中文", locale: "zh-CN" },
  { code: "ja", name: "日本語", locale: "ja-JP" },
  { code: "ko", name: "한국어", locale: "ko-KR" },
  { code: "pl", name: "Polski", locale: "pl-PL" },
  { code: "sv", name: "Svenska", locale: "sv-SE" },
  { code: "el", name: "Ελληνικά", locale: "el-GR" },
  { code: "ro", name: "Română", locale: "ro-RO" },
  { code: "cs", name: "Čeština", locale: "cs-CZ" },
  { code: "hu", name: "Magyar", locale: "hu-HU" },
  { code: "uk", name: "Українська", locale: "uk-UA" },
];
export const DEFAULT_LANGUAGE = "en";
const KEYBOARD_TIMEOUT_MS = 800;

let catalog = {};
let currentCode = DEFAULT_LANGUAGE;

// Who answers is always the one Entity, CarlEgid: every text with {assistant} gets this name, whether or not the
// caller passes it
const ASSISTANT_NAME = "CarlEgid";

/** The name every "{assistant}" text carries. */
export function getAssistantName() {
  return ASSISTANT_NAME;
}

/** Translates an English source string, filling {placeholders} from params ({assistant}: CarlEgid). */
export function t(text, params) {
  // Own entries only: a text like "constructor" must never pick up a property of Object.prototype
  const found = Object.hasOwn(catalog, text) ? catalog[text] : text;
  const template = typeof found === "string" && found.includes("{assistant}") && !(params && Object.hasOwn(params, "assistant"))
    ? found.replaceAll("{assistant}", ASSISTANT_NAME) : found;
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name) => (Object.hasOwn(params, name) ? String(params[name]) : match));
}

/**
 * Marks a string for translation without translating it now: used for constants that are
 * translated later with t(variable). The catalog extractor (scripts/i18n/extract_i18n.py) collects them.
 */
export function mark(text) {
  return text;
}

/** Text produced by the engine: translated when it carries its template (see engine/core/i18n.py). */
export function tEngine(text, key, params) {
  return key ? t(key, params) : text;
}

export function currentLanguage() {
  return currentCode;
}

/** BCP 47 locale of the current language, for dates and numbers. */
export function currentLocale() {
  return LANGUAGES.find((language) => language.code === currentCode)?.locale || "en-GB";
}

export function isSupported(code) {
  return LANGUAGES.some((language) => language.code === code);
}

/** Merges a page's own catalog (i18n/page_catalog.js: loaded when the page opens, never at start-up). */
export function addTranslations(entries) {
  if (entries && typeof entries === "object") Object.assign(catalog, entries);
}

/** Loads the catalog of a language (English needs none) and makes it current. */
export async function setLanguage(code) {
  currentCode = isSupported(code) ? code : DEFAULT_LANGUAGE;
  catalog = {};
  if (currentCode !== DEFAULT_LANGUAGE) {
    try {
      const response = await fetch(`i18n/${currentCode}.json`, { cache: "no-cache" });
      if (response.ok) catalog = await response.json();
    } catch (_) { /* catalog unavailable: the interface stays in English */ }
  }
  document.documentElement.lang = currentCode;
  return currentCode;
}

/**
 * Language suggested by the physical keyboard layout, or null when it cannot be told.
 * Only layouts that identify a language are recognised; a US layout (also used with
 * Chinese input methods) returns null, and the caller falls back to English.
 */
export async function detectKeyboardLanguage() {
  if (!navigator.keyboard?.getLayoutMap) return null;
  let layout;
  try {
    layout = await Promise.race([
      navigator.keyboard.getLayoutMap(),
      new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), KEYBOARD_TIMEOUT_MS)),
    ]);
  } catch (_) {
    return null;
  }
  const key = (code) => (layout.get(code) || "").toLowerCase();
  // A layout of a language the interface does not list yet says what it said before (Ukrainian: ru, Greek: null)
  const listed = (code) => (isSupported(code) ? code : null);
  if (key("KeyS") === "і" || key("Quote") === "є") return listed("uk") || "ru";  // Ukrainian (Russian: ы, э)
  if (/[Ѐ-ӿ]/.test(key("KeyQ"))) return "ru";               // Cyrillic letters
  if (/[Ͱ-Ͽ]/.test(key("KeyE"))) return listed("el");       // Greek letters (KeyQ is ";" there)
  if (key("KeyQ") === "a" && key("KeyW") === "z") return "fr";         // AZERTY
  // Before QWERTZ, the QWERTZ layouts of other languages, by a letter only theirs (LANG-1). Not told apart, so not
  // here: Swedish (the Finnish layout is the same) and the US layout most Polish, Czech and Romanian users type on
  if (key("Digit2") === "ě" || key("Digit5") === "ř") return "cs";    // Czech (Slovak: ľ, ť)
  if (key("BracketLeft") === "ő" || key("Backslash") === "ű") return "hu";
  if (key("Semicolon") === "ł") return "pl";                           // Polish 214
  if (key("BracketLeft") === "ă") return "ro";                         // Romanian standard
  if (key("KeyY") === "z" && key("KeyZ") === "y") return "de";         // QWERTZ
  if (key("Semicolon") === "ñ") return "es";
  if (key("Semicolon") === "ò") return "it";
  if (key("Semicolon") === "ç") return "pt";
  if (key("BracketLeft") === "@" && key("Quote") === ":") return "ja"; // JIS
  return null;
}

/** The first of the browser's languages the interface speaks ("it-IT" -> "it"), else null. */
export function browserLanguage(languages = typeof navigator !== "undefined" ? (navigator.languages || [navigator.language]) : []) {
  for (const tag of languages || []) {
    const code = String(tag || "").toLowerCase().split("-")[0];
    if (code && isSupported(code)) return code;
  }
  return null;
}

/** Language to use at startup: saved preference, else the browser's language (UI audit 27/11: an Italian browser
 *  started in English), else keyboard layout, else English. */
export async function chooseLanguage(savedCode) {
  if (savedCode && isSupported(savedCode)) return savedCode;
  return browserLanguage() || (await detectKeyboardLanguage()) || DEFAULT_LANGUAGE;
}

/**
 * Translates the static page (index.html). Elements declare what to translate:
 *   data-i18n                 text content
 *   data-i18n-title           title attribute
 *   data-i18n-placeholder     placeholder attribute
 *   data-i18n-aria-label      aria-label attribute
 * The attribute value is the English source; when empty, the current value is used.
 */
export function translateStaticPage(root = document) {
  const apply = (attribute, read, write) => {
    root.querySelectorAll(`[${attribute}]`).forEach((element) => {
      const source = element.getAttribute(attribute) || read(element);
      element.setAttribute(attribute, source);        // remember the English source for later language changes
      write(element, t(source));
    });
  };
  apply("data-i18n", (e) => e.textContent.trim(), (e, text) => { e.textContent = text; });
  apply("data-i18n-title", (e) => e.title, (e, text) => { e.title = text; });
  apply("data-i18n-placeholder", (e) => e.placeholder, (e, text) => { e.placeholder = text; });
  apply("data-i18n-aria-label", (e) => e.getAttribute("aria-label") || "", (e, text) => e.setAttribute("aria-label", text));
}
