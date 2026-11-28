/**
 * Localization of the extension without vscode-nls: English source strings, translated at run time with the
 * tables in l10n/<language>.json (it, de, es, fr, pt, ru, ja, zh; English is the key itself).
 * The texts of package.json (commands, views, settings) are in package.nls.json / package.nls.<language>.json,
 * which VS Code applies by itself.
 *
 * t("Running {name}…", {name: "run_tests"}): the table entry (or the English text) with {placeholders} filled in.
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const fs = require("fs");
const path = require("path");

const LANGUAGES = ["it", "de", "es", "fr", "pt", "ru", "ja", "zh"];
const TABLE_DIR = path.join(__dirname, "..", "l10n");
const cache = new Map();

/** "pt-br" -> "pt", "zh-cn" -> "zh", "en-us" -> "en"; unknown languages -> "en". */
function engineLanguage(vscodeLanguage) {
  const code = String(vscodeLanguage || "en").toLowerCase().split(/[-_]/)[0];
  return LANGUAGES.includes(code) ? code : "en";
}

/**
 * The language of the panel and of CarlEgid's answers: carlegid.language when set, else VS Code's display language,
 * and when VS Code is in English (its default) the system's own (LC_ALL / LC_MESSAGES / LANG: the owner's keyboard
 * and system are Italian, 2026-11-06: "coerente con la mia tastiera quindi in italiano").
 */
function chosenLanguage(setting, vscodeLanguage, env = process.env) {
  const asked = String(setting || "auto").toLowerCase();
  if (asked !== "auto") return engineLanguage(asked);
  const editor = engineLanguage(vscodeLanguage);
  if (editor !== "en") return editor;
  const system = env.LC_ALL || env.LC_MESSAGES || env.LANG || "";
  return system && !/^(c|posix)(\.|$)/i.test(system) ? engineLanguage(system) : "en";
}

/** The translation table of a language ({} for English or an unknown language). */
function tableFor(vscodeLanguage) {
  const code = engineLanguage(vscodeLanguage);
  if (code === "en") return {};
  if (!cache.has(code)) {
    let table = {};
    try {
      table = JSON.parse(fs.readFileSync(path.join(TABLE_DIR, `${code}.json`), "utf8"));
    } catch (_) { /* missing table: English */ }
    cache.set(code, table);
  }
  return cache.get(code);
}

function fill(text, params) {
  return params ? String(text).replace(/\{(\w+)\}/g, (match, name) => (name in params ? String(params[name]) : match)) : String(text);
}

/** The translator of a language: t(template, params). */
function translator(vscodeLanguage) {
  const table = tableFor(vscodeLanguage);
  const t = (text, params) => fill(Object.prototype.hasOwnProperty.call(table, text) ? table[text] : text, params);
  t.language = engineLanguage(vscodeLanguage);
  t.table = table;
  return t;
}

module.exports = { LANGUAGES, chosenLanguage, engineLanguage, tableFor, translator, fill };
