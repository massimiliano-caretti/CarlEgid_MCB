// @ts-check
/**
 * The Code view of the artifact panel: the source of a version (GET /api/artifacts/{id}/source, the file as stored,
 * without the runtime's bridge script) with line numbers and a small syntax highlighting of its own.
 *
 *   languageOf(path)        markup | script | css | python | markdown | plain, from the extension
 *   tokenize(text, lang)    [{cls, text}]: comment, string, number, keyword, tag, attr, heading, or "" (plain)
 *   codeLines(text, lang)   the tokens split into lines (a comment or a string over several lines is cut at each)
 *   renderCode(text, path)  the <div> of the view: every token is text (textContent), never markup
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

export const MAX_HIGHLIGHT_CHARS = 300_000;    // past this the text is shown plain (still with line numbers)
export const MAX_LINES = 20_000;

const LANGUAGES = {
  markup: ["html", "htm", "svg", "xml", "vue"],
  script: ["js", "mjs", "cjs", "jsx", "ts", "tsx", "json"],
  css: ["css"],
  python: ["py"],
  markdown: ["md", "markdown"],
};

/** The language of a file name, from its extension ("plain" when unknown). @param {string} path */
export function languageOf(path) {
  const extension = String(path || "").split(".").pop()?.toLowerCase() || "";
  for (const [language, extensions] of Object.entries(LANGUAGES)) if (extensions.includes(extension)) return language;
  return "plain";
}

const STRING = String.raw`"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'`;
const NUMBER = String.raw`\b(?:0x[\da-fA-F]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)\b`;
const SCRIPT_WORDS = "const|let|var|function|return|if|else|for|while|do|switch|case|break|continue|new|class|extends|"
  + "import|from|export|default|async|await|try|catch|finally|throw|typeof|instanceof|in|of|this|null|undefined|true|"
  + "false|yield|delete|void|static|get|set|super";
const PYTHON_WORDS = "def|class|return|if|elif|else|for|while|in|not|and|or|is|import|from|as|with|try|except|finally|"
  + "raise|pass|break|continue|lambda|yield|async|await|None|True|False|self|global|nonlocal";

/** For each language: one pattern whose groups are, in order, the classes listed with it. */
const GRAMMARS = {
  script: { classes: ["comment", "string", "number", "keyword"], pattern: new RegExp(
    String.raw`(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|(${STRING}|\x60(?:[^\x60\\]|\\.)*\x60)|(${NUMBER})|\b(${SCRIPT_WORDS})\b`, "g") },
  python: { classes: ["comment", "string", "number", "keyword"], pattern: new RegExp(
    String.raw`(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|${STRING})|(${NUMBER})|\b(${PYTHON_WORDS})\b`, "g") },
  css: { classes: ["comment", "string", "keyword", "attr", "number"], pattern: new RegExp(
    String.raw`(\/\*[\s\S]*?\*\/)|(${STRING})|(@[\w-]+)|([\w-]+(?=\s*:[^:{};]*[;}]))|(#[\da-fA-F]{3,8}\b|-?\d*\.?\d+(?:px|em|rem|%|vh|vw|s|ms|deg)?\b)`, "g") },
  markup: { classes: ["comment", "tag", "attr", "string"], pattern: new RegExp(
    String.raw`(<!--[\s\S]*?-->)|(<\/?[A-Za-z][\w:.-]*|\/?>)|([\w:@.-]+(?==))|(${STRING})`, "g") },
  markdown: { classes: ["heading", "string", "keyword", "attr"], pattern: new RegExp(
    String.raw`(^#{1,6} [^\n]*)|(\x60\x60\x60[\s\S]*?\x60\x60\x60|\x60[^\x60\n]+\x60)|(\*\*[^*\n]+\*\*|__[^_\n]+__)|(\[[^\]\n]*\]\([^)\n]*\))`, "gm") },
};

/**
 * The tokens of a text: a run of plain text has cls "".
 * @param {string} text
 * @param {string} language
 * @returns {{cls: string, text: string}[]}
 */
export function tokenize(text, language) {
  const source = String(text ?? "");
  const grammar = GRAMMARS[language];
  if (!grammar || source.length > MAX_HIGHLIGHT_CHARS) return source ? [{ cls: "", text: source }] : [];
  const tokens = [];
  let last = 0;
  grammar.pattern.lastIndex = 0;
  for (let found = grammar.pattern.exec(source); found; found = grammar.pattern.exec(source)) {
    if (!found[0]) { grammar.pattern.lastIndex += 1; continue; }
    if (found.index > last) tokens.push({ cls: "", text: source.slice(last, found.index) });
    const group = found.slice(1).findIndex((value) => value !== undefined);
    tokens.push({ cls: grammar.classes[group] || "", text: found[0] });
    last = found.index + found[0].length;
  }
  if (last < source.length) tokens.push({ cls: "", text: source.slice(last) });
  return tokens;
}

/**
 * The tokens line by line (at most MAX_LINES lines).
 * @param {string} text
 * @param {string} language
 * @returns {{cls: string, text: string}[][]}
 */
export function codeLines(text, language) {
  const lines = [[]];
  for (const token of tokenize(text, language)) {
    const parts = token.text.split("\n");
    parts.forEach((part, index) => {
      if (index > 0) lines.push([]);
      if (part) lines[lines.length - 1].push({ cls: token.cls, text: part });
    });
    if (lines.length > MAX_LINES) break;
  }
  return lines.slice(0, MAX_LINES);
}

/**
 * The view of a source: a numbered row per line.
 * @param {string} text
 * @param {string} path
 * @param {{truncated?: boolean}} [options]
 */
export function renderCode(text, path, { truncated = false } = {}) {
  const language = languageOf(path);
  const lines = codeLines(text, language);
  const rows = lines.map((tokens, index) => el("div.artifact-code-line", {}, [
    el("span.artifact-code-number", { text: String(index + 1), "aria-hidden": "true" }),
    el("span.artifact-code-text", {}, tokens.length
      ? tokens.map((token) => (token.cls ? el(`span.tok-${token.cls}`, { text: token.text }) : token.text)) : ["​"]),
  ]));
  return el("div.artifact-code", { "data-language": language, role: "region", "aria-label": t("Source: {path}", { path }) }, [
    el("div.artifact-code-path", {}, [el("span", { text: path }), truncated ? el("span.muted", { text: t("(cut: the file is longer)") }) : null]),
    el("pre.artifact-code-body", { tabindex: "0" }, [el("code", {}, rows)]),
  ]);
}
