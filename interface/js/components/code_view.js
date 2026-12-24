/**
 * Code in the tool steps of the chat, shown the way an agentic IDE shows it:
 *
 *   file     write_file: a header with the path and the language, the content highlighted with line numbers
 *   diff     edit_file / multi_edit / replace_symbol / apply_patch: a unified diff, removed lines red, added green,
 *            context grey, hunk headers, old/new line numbers, the code highlighted INSIDE the diff lines
 *   command  run_python / python_session (Python), run_shell / shell_session (bash) highlighted
 *   output   tool outputs keep a monospace view; terminal colour codes become colours
 *
 * The pure part (diff, hunks, languages, ANSI, the line split of highlighted HTML) is utils/code_render.js.
 *
 * Long contents are bounded: the first COLLAPSED_ROWS rows are drawn, "Show all" draws the rest up to
 * MAX_RENDER_ROWS, beyond that a note says how many lines are left out (Copy always copies everything).
 *
 * Security: tool arguments and outputs are untrusted text. The DOM is built with textContent; the only HTML
 * inserted is the highlight.js output (which escapes the code) re-cut into lines by splitHighlightedLines,
 * which re-emits only highlight.js span tags.
 */

import "../utils/code_render.js";
import { t } from "../i18n/index.js";
import { copyToClipboard, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { loadVendor } from "../utils/vendor_loader.js";

export const CodeRender = globalThis.CarlEgidCodeRender;

export const COLLAPSED_ROWS = 40;          // rows drawn before "Show all"
export const MAX_RENDER_ROWS = 3000;       // rows drawn at most (the rest is only counted)
export const OPEN_DIFF_ROWS = 40;          // a diff this short is shown open, like an IDE shows a small edit
// Rows and colours come from the shared core (also used by the VS Code webview); highlight.js is window.hljs
const viewRows = (view) => CodeRender.viewRows(view);
const colourRows = (rows, language) => CodeRender.colourRows(window.hljs, rows, language);

function fillCode(code, row) {
  if (row.html !== undefined) code.innerHTML = row.html;        // highlight.js output only (escaped code)
  else code.textContent = row.text;
}

const SIGNS = { added: "+", removed: "-", context: " ", plain: "" };

function rowElement(row, view, numbers) {
  if (row.kind === "file") return el("div.cv-row.cv-file", {}, [el("code.cv-text", { text: row.text })]);
  if (row.kind === "hunk") return el("div.cv-row.cv-hunk", {}, [el("code.cv-text", { text: row.text })]);
  const code = el("code.cv-text");
  fillCode(code, row);
  row.node = code;
  if (view.kind === "diff") {
    return el(`div.cv-row.cv-${row.type}`, {}, [
      numbers ? el("span.cv-num", { text: row.oldNo == null ? "" : String(row.oldNo) }) : null,
      numbers ? el("span.cv-num", { text: row.newNo == null ? "" : String(row.newNo) }) : null,
      el("span.cv-sign", { text: SIGNS[row.type] }),
      code,
    ]);
  }
  return el("div.cv-row", {}, [numbers ? el("span.cv-num", { text: String(row.newNo) }) : null, code]);
}

/** "+N −M" of a diff (the minus is U+2212, as in the IDEs). */
export function diffStatElement(stats) {
  return el("span.diff-stat", {}, [
    stats.added ? el("span.diff-stat-added", { text: `+${stats.added}` }) : null,
    stats.removed ? el("span.diff-stat-removed", { text: `−${stats.removed}` }) : null,
  ]);
}

function baseName(path) {
  return String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
}

/**
 * A code view of a tool call. Returns {root, stats, rowCount, setFiles(files)}: setFiles replaces a diff built from
 * the arguments with the diff of the result (real line numbers).
 */
export function renderCodeView(view) {
  const root = el(`div.code-view.code-view-${view.kind}`);
  const body = el("div.code-view-body");
  const header = el("div.code-view-header");
  const copyButton = el("button", { title: t("Copy the code") }, [icon(ICONS.copy), el("span", { text: t("Copy") })]);
  const state = { view, rows: [], drawn: 0, stats: { added: 0, removed: 0 } };
  copyButton.addEventListener("click", async () => {
    await copyToClipboard(view.kind === "diff" ? CodeRender.diffText(state.view.files) : view.code);
    copyButton.replaceChildren(icon(ICONS.check), el("span", { text: t("Copied") }));
    setTimeout(() => copyButton.replaceChildren(icon(ICONS.copy), el("span", { text: t("Copy") })), 1800);
  });
  const more = el("button.code-view-more", { hidden: true });
  const note = el("div.code-view-note", { hidden: true });
  root.append(header, body, more, note);

  const drawHeader = () => {
    const current = state.view;
    const files = current.files || [];
    const path = current.path || (files.length === 1 ? files[0].path : "");
    const label = path || (files.length > 1 ? t("{count} files", { count: files.length }) : "");
    header.replaceChildren(
      label ? el("span.code-view-path", { text: label, title: path || label }) : null,
      el("span.code-view-language", { text: current.language || (current.kind === "diff" ? "diff" : t("code")) }),
      current.kind === "diff" || current.kind === "file" ? diffStatElement(state.stats) : null,
      el("div.code-block-actions", {}, [copyButton]),
    );
  };

  const draw = (limit) => {
    const end = Math.min(state.rows.length, limit);
    if (end > state.drawn) {
      const slice = state.rows.slice(state.drawn, end);
      colourRows(slice, state.view.language);
      body.append(...slice.map((row) => rowElement(row, state.view, state.numbers)));
      state.drawn = end;
    }
    const left = state.rows.length - state.drawn;
    more.hidden = !(left > 0 && state.drawn < MAX_RENDER_ROWS);
    more.textContent = t("Show all {count} lines", { count: state.rows.length });
    note.hidden = !(left > 0 && more.hidden);
    note.textContent = t("{count} more lines not shown", { count: left });
  };

  const rebuild = () => {
    state.rows = viewRows(state.view);
    state.drawn = 0;
    // Line numbers: a diff only when they are real (from the file), a one-line command has none
    state.numbers = state.view.kind === "diff" ? Boolean(state.view.numbered) : !(state.view.kind === "command" && state.rows.length <= 1);
    body.replaceChildren();
    // A text only slightly over the limit is drawn whole (a "show all" for 3 lines is just noise)
    const folded = state.view.collapsedRows || COLLAPSED_ROWS;      // a command folds sooner (tool_step.js)
    draw(state.rows.length <= Math.max(folded * 1.25, folded + 1) ? state.rows.length : folded);
    drawHeader();
  };

  const setView = (next) => {
    state.view = next;
    const counted = next.kind === "file" ? { added: CodeRender.splitLines(next.code).length, removed: 0 }
      : next.kind === "diff" ? CodeRender.diffStats(next.files) : { added: 0, removed: 0 };
    state.stats = counted;
    controller.stats = counted;
    rebuild();
  };

  more.addEventListener("click", () => draw(MAX_RENDER_ROWS));

  const controller = {
    root,
    stats: state.stats,
    get rowCount() { return state.rows.length; },
    setFiles(files) {
      const path = state.view.path || (files.length === 1 ? files[0].path : "");
      setView({ ...state.view, kind: "diff", files, numbered: true, path,
        language: state.view.language || CodeRender.languageFromPath(path) });
    },
    /** Colours again what is drawn (highlight.js arrived after the first drawing). */
    recolour() {
      const drawn = state.rows.slice(0, state.drawn);
      colourRows(drawn, state.view.language);
      drawn.forEach((row) => { if (row.node) fillCode(row.node, row); });
    },
  };
  setView(view);
  if (view.language && !window.hljs) loadVendor("hljs").then(() => controller.recolour(), () => {});
  return controller;
}

/** File name and "+N −M" for the collapsed summary line of a tool step. */
export function summaryDecoration(view, stats) {
  const files = view.files || [];
  const path = view.path || (files.length === 1 ? files[0].path : "");
  const name = baseName(path) || (files.length > 1 ? t("{count} files", { count: files.length }) : "");
  return el("span.tool-code-summary", {}, [
    name ? el("span.tool-file", { text: name, title: path }) : null,
    view.kind === "command" ? null : diffStatElement(stats),
  ]);
}

/** Fills a <pre> with a tool output: terminal colour codes become coloured spans (text only, no HTML). */
export function fillToolOutput(pre, output) {
  const text = String(output ?? "");
  if (!CodeRender.hasAnsi(text) && !text.includes("\r")) {
    pre.textContent = text;
    return;
  }
  pre.replaceChildren(...CodeRender.ansiSegments(text).map((segment) => (segment.classes.length
    ? el(`span.${segment.classes.join(".")}`, { text: segment.text }) : document.createTextNode(segment.text))));
}
