// @ts-check
/**
 * Terminal output with ANSI colours, made safe: the text of a terminal is split into runs of plain text, each with the
 * CSS classes of its colour and style (ansi-fg-1, ansi-bright, ansi-bold...). The caller puts every run into a span
 * through textContent, never as HTML, so nothing a program prints can become markup.
 *
 *   new AnsiParser()   feed(text) -> [{text, classes}]: SGR codes (ESC [ ... m) set the colour of the next runs; every
 *                      other escape sequence (cursor moves, titles, clear screen) and control character is dropped
 *                      (tab and new line kept, a carriage return before a new line dropped). An escape cut at the end
 *                      of a chunk waits for the next feed().
 *   localUrls(text)    the http(s)://localhost / 127.0.0.1 / [::1] / 0.0.0.0 addresses in a text (0.0.0.0 shown as
 *                      localhost): the only ones a "Preview" is offered for
 */

const SGR = /\x1b\[([0-9;]*)m/y;
const OTHER_CSI = /\x1b\[[0-9;?]*[ -/]*[@-~]/y;
const OSC = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/y;
// eslint-disable-next-line no-control-regex
const CONTROL = /[\x00-\x08\x0b-\x1f\x7f]/g;
const LOCAL_URL = /\bhttps?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d{1,5})?(?![\w-]|\.\w)(?:\/[^\s"'<>`)\]]*)?/gi;

/** @typedef {{text: string, classes: string}} AnsiRun */

export class AnsiParser {
  constructor() {
    /** @type {{fg: number | null, bg: number | null, bold: boolean, dim: boolean, italic: boolean, underline: boolean}} */
    this.style = { fg: null, bg: null, bold: false, dim: false, italic: false, underline: false };
    this.pending = "";
  }

  /** The CSS classes of the current style ("" = plain). */
  classes() {
    const { fg, bg, bold, dim, italic, underline } = this.style;
    const names = [];
    if (fg !== null) names.push(`ansi-fg-${fg % 8}`, ...(fg >= 8 ? ["ansi-bright"] : []));
    if (bg !== null) names.push(`ansi-bg-${bg % 8}`);
    if (bold) names.push("ansi-bold");
    if (dim) names.push("ansi-dim");
    if (italic) names.push("ansi-italic");
    if (underline) names.push("ansi-underline");
    return names.join(" ");
  }

  /** @param {number[]} codes */
  apply(codes) {
    const style = this.style;
    for (const code of codes.length ? codes : [0]) {
      if (code === 0) Object.assign(style, { fg: null, bg: null, bold: false, dim: false, italic: false, underline: false });
      else if (code === 1) style.bold = true;
      else if (code === 2) style.dim = true;
      else if (code === 3) style.italic = true;
      else if (code === 4) style.underline = true;
      else if (code === 22) Object.assign(style, { bold: false, dim: false });
      else if (code === 23) style.italic = false;
      else if (code === 24) style.underline = false;
      else if (code >= 30 && code <= 37) style.fg = code - 30;
      else if (code >= 90 && code <= 97) style.fg = code - 90 + 8;
      else if (code === 39) style.fg = null;
      else if (code >= 40 && code <= 47) style.bg = code - 40;
      else if (code >= 100 && code <= 107) style.bg = code - 100;
      else if (code === 49) style.bg = null;
    }
  }

  /**
   * @param {string} chunk
   * @returns {AnsiRun[]}
   */
  feed(chunk) {
    const text = this.pending + String(chunk || "");
    this.pending = "";
    /** @type {AnsiRun[]} */
    const runs = [];
    let plain = "";
    const flush = () => {
      const cleaned = plain.replace(/\r\n/g, "\n").replace(CONTROL, "");
      if (cleaned) runs.push({ text: cleaned, classes: this.classes() });
      plain = "";
    };
    let index = 0;
    while (index < text.length) {
      const escape = text.indexOf("\x1b", index);
      if (escape < 0) {
        plain += text.slice(index);
        break;
      }
      plain += text.slice(index, escape);
      SGR.lastIndex = OTHER_CSI.lastIndex = OSC.lastIndex = escape;
      const sgr = SGR.exec(text);
      if (sgr) {
        flush();
        this.apply(sgr[1].split(";").filter((part) => part !== "").map(Number));
        index = SGR.lastIndex;
        continue;
      }
      const other = OTHER_CSI.exec(text) || OSC.exec(text);
      if (other) {
        index = escape + other[0].length;
        continue;
      }
      if (text.length - escape < 64 && !/[\x07@-~]/.test(text.slice(escape + 2))) {
        this.pending = text.slice(escape);                  // an escape cut by the chunk: completed by the next feed
        break;
      }
      index = escape + 1;                                   // a lone ESC: dropped
    }
    flush();
    return runs;
  }
}

/**
 * @param {string} text
 * @returns {string[]}
 */
export function localUrls(text) {
  const found = [];
  for (const match of String(text || "").replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, "").matchAll(LOCAL_URL)) {
    const url = match[0].replace(/[.,;:]+$/, "").replace(/\/\/0\.0\.0\.0/i, "//localhost");
    if (!found.includes(url)) found.push(url);
  }
  return found;
}

/**
 * Whether an address may be shown in the preview pane: http(s) on this computer only (never another host).
 * @param {string} url
 */
export function isLocalUrl(url) {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:")
      && ["localhost", "127.0.0.1", "[::1]"].includes(parsed.hostname) && !parsed.username && !parsed.password;
  } catch (_) {
    return false;
  }
}
