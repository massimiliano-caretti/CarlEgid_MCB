// @ts-check
/**
 * What changed between two versions of an artifact's source (the panel's "Changes" toggle in the Code view, the note
 * after a new version: artifact_viewer.js). Computed here from the two texts the panel already reads (/source), so
 * the whole file is shown with the changes in place, not only the hunks:
 *
 *   lineDiff(before, after)       [{op: "same" | "add" | "del", text}]: common start and end cut first, then the
 *                                 longest common subsequence of the lines in between (past MAX_CELLS the middle is
 *                                 simply "all removed, all added": still right, only coarser)
 *   changeCount(ops)              {added, removed}
 *   renderChanges(before, after, path)   the Code view's element: added lines highlighted, removed ones struck
 *                                 (they carry no line number: the numbers are those of the newer version)
 *   showChangeNote(text, label, onAction)  a toast with one button ("Compare with the previous")
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { codeLines, languageOf } from "./artifact_code_view.js";
import { toastLayer } from "./toast.js";

export const MAX_CELLS = 4_000_000;          // the middle part's lines before x after the LCS table is not built
const NOTE_MS = 8000;

/**
 * @param {string} before
 * @param {string} after
 * @returns {{op: "same"|"add"|"del", text: string}[]}
 */
export function lineDiff(before, after) {
  const a = String(before ?? "").split("\n");
  const b = String(after ?? "").split("\n");
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA -= 1; endB -= 1; }
  /** @type {{op: "same"|"add"|"del", text: string}[]} */
  const ops = a.slice(0, start).map((text) => ({ op: "same", text }));
  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  if (midA.length * midB.length > MAX_CELLS) {
    midA.forEach((text) => ops.push({ op: "del", text }));
    midB.forEach((text) => ops.push({ op: "add", text }));
  } else {
    const n = midA.length;
    const m = midB.length;
    const table = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        table[i][j] = midA[i] === midB[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (midA[i] === midB[j]) { ops.push({ op: "same", text: midA[i] }); i += 1; j += 1; }
      else if (table[i + 1][j] >= table[i][j + 1]) { ops.push({ op: "del", text: midA[i] }); i += 1; }
      else { ops.push({ op: "add", text: midB[j] }); j += 1; }
    }
    while (i < n) { ops.push({ op: "del", text: midA[i] }); i += 1; }
    while (j < m) { ops.push({ op: "add", text: midB[j] }); j += 1; }
  }
  a.slice(endA).forEach((text) => ops.push({ op: "same", text }));
  return ops;
}

/** @param {{op: string}[]} ops */
export function changeCount(ops) {
  return { added: ops.filter((op) => op.op === "add").length, removed: ops.filter((op) => op.op === "del").length };
}

/** "3 lines changed" (added + removed), or that nothing changed in the source. @param {{added: number, removed: number}} count */
export function changeText(count) {
  const total = Number(count?.added || 0) + Number(count?.removed || 0);
  if (!total) return t("No line of the source changed");
  return total === 1 ? t("1 line changed") : t("{count} lines changed", { count: total });
}

/**
 * The Code view with the changes in place.
 * @param {string} before
 * @param {string} after
 * @param {string} path
 * @param {{versions?: string}} [options] versions: "v2 → v3", said above the code
 */
export function renderChanges(before, after, path, { versions = "" } = {}) {
  const language = languageOf(path);
  const ops = lineDiff(before, after);
  const oldTokens = codeLines(before, language);
  const newTokens = codeLines(after, language);
  let oldLine = 0;
  let newLine = 0;
  const rows = ops.map((op) => {
    const tokens = op.op === "del" ? oldTokens[oldLine] : newTokens[newLine];
    const number = op.op === "del" ? "" : String(newLine + 1);
    if (op.op !== "add") oldLine += 1;
    if (op.op !== "del") newLine += 1;
    const sign = op.op === "add" ? "+" : op.op === "del" ? "−" : "";
    return el(`div.artifact-code-line.change-${op.op}`, {}, [
      el("span.artifact-code-number", { text: number, "aria-hidden": "true" }),
      el("span.artifact-code-sign", { text: sign, "aria-hidden": "true" }),
      el(op.op === "del" ? "del.artifact-code-text" : op.op === "add" ? "ins.artifact-code-text" : "span.artifact-code-text", {},
        tokens && tokens.length ? tokens.map((token) => (token.cls ? el(`span.tok-${token.cls}`, { text: token.text }) : token.text))
          : [op.text || "​"]),
    ]);
  });
  const count = changeCount(ops);
  return el("div.artifact-code.artifact-changes", { "data-language": language, role: "region", "aria-label": t("Changes: {path}", { path }) }, [
    el("div.artifact-code-path", {}, [el("span", { text: path }), el("span.muted", { text: [versions, changeText(count)].filter(Boolean).join(" · ") }),
      el("span.artifact-change-stat.add", { text: `+${count.added}` }), el("span.artifact-change-stat.del", { text: `−${count.removed}` })]),
    el("pre.artifact-code-body", { tabindex: "0" }, [el("code", {}, rows)]),
  ]);
}

/**
 * A toast with one action button (the plain toasts of toast.js have none).
 * @param {string} text
 * @param {string} label
 * @param {() => void} onAction
 */
export function showChangeNote(text, label, onAction) {
  const layer = toastLayer();
  if (!layer) return null;
  const note = el("div.toast.artifact-change-note", {}, [el("span", { text }),
    el("button.artifact-change-action", { type: "button", text: label, onclick: () => { note.remove(); onAction(); } })]);
  layer.append(note);
  setTimeout(() => note.remove(), NOTE_MS);
  return note;
}
