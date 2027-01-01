/**
 * Code shown in the chat like an agentic IDE shows it: the pure part (no DOM), shared by the web interface and the
 * VS Code chat webview.
 *
 *   languageFromPath     "src/app.py" -> "python" (the highlight.js name; "" when unknown)
 *   lineDiff / buildHunks  line diff of two texts (common prefix/suffix trimmed, LCS on the rest, bounded) grouped
 *                        into hunks with context lines, like `diff -u`
 *   parseUnifiedDiff     the hunks of a unified diff text (apply_patch arguments, the diff in an edit tool's result)
 *   toolCodeView         what a tool call shows instead of its raw arguments: a file (write_file), a diff (edit_file,
 *                        multi_edit, replace_symbol, apply_patch) or a command (run_python, run_shell...), else null
 *   splitHighlightedLines  highlight.js HTML of a whole text cut into one HTML string per line (the spans that
 *                        cross a line end are closed and reopened), so the lines of a diff keep the colours of
 *                        multi-line strings and comments
 *   ansiSegments / stripAnsi  terminal colour codes of a command output turned into styled segments (or removed)
 *   limitLines           the first N lines of a long text and how many are left out
 *
 * Security: everything here works on untrusted text (tool arguments and outputs written by a model). Nothing returns
 * HTML except splitHighlightedLines, which only re-emits the <span class="..."> tags highlight.js produced (class
 * names restricted to [\w -]) and its already-escaped text; any other markup is escaped.
 *
 * The file is a UMD script: an ES module import (web interface) or a <script> (VS Code webview) sets
 * globalThis.CarlEgidCodeRender; node's require() also returns it. The VS Code copy (lib/code_render.js) must stay
 * byte-identical (a test checks it).
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidCodeRender = api;      // also under node: an ES module importing this file sees it as CommonJS
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Above this many DP cells (old lines x new lines after trimming) the changed block is shown as removed + added
  const MAX_DIFF_CELLS = 1000000;
  const CONTEXT_LINES = 3;

  const EXTENSIONS = {
    py: "python", pyw: "python", pyi: "python", ipy: "python",
    js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "javascript",
    ts: "typescript", tsx: "typescript", mts: "typescript", cts: "typescript",
    json: "json", jsonc: "json", ipynb: "json", geojson: "json",
    md: "markdown", markdown: "markdown",
    html: "xml", htm: "xml", xhtml: "xml", xml: "xml", svg: "xml", vue: "xml", xsl: "xml", plist: "xml",
    css: "css", scss: "scss", less: "less",
    sh: "bash", bash: "bash", zsh: "bash", ksh: "bash", bashrc: "bash", zshrc: "bash", profile: "bash",
    c: "c", h: "c", cpp: "cpp", cc: "cpp", cxx: "cpp", hpp: "cpp", hh: "cpp", hxx: "cpp", ino: "cpp",
    cs: "csharp", java: "java", kt: "kotlin", kts: "kotlin", go: "go", rs: "rust", rb: "ruby", php: "php",
    swift: "swift", m: "objectivec", mm: "objectivec", sql: "sql", yaml: "yaml", yml: "yaml",
    toml: "ini", ini: "ini", cfg: "ini", conf: "ini", properties: "ini", env: "bash",
    r: "r", lua: "lua", pl: "perl", pm: "perl", graphql: "graphql", gql: "graphql", vb: "vbnet",
    diff: "diff", patch: "diff", mk: "makefile", wat: "wasm",
  };
  const FILE_NAMES = { makefile: "makefile", gnumakefile: "makefile", dockerfile: "bash", ".gitignore": "bash",
    ".bashrc": "bash", ".zshrc": "bash", ".profile": "bash", ".env": "bash", "cmakelists.txt": "makefile" };

  /** highlight.js language of a file path ("" when unknown). */
  function languageFromPath(path) {
    const name = String(path || "").split(/[\\/]/).pop().toLowerCase();
    if (!name) return "";
    if (FILE_NAMES[name]) return FILE_NAMES[name];
    const dot = name.lastIndexOf(".");
    if (dot < 0) return "";
    return EXTENSIONS[name.slice(dot + 1)] || "";
  }

  /** Lines of a text: "\r\n" as "\n", one final newline does not make an extra empty line. */
  function splitLines(text) {
    const value = String(text == null ? "" : text).replace(/\r\n?/g, "\n");
    if (!value) return [];
    return (value.endsWith("\n") ? value.slice(0, -1) : value).split("\n");
  }

  /**
   * Line diff of two texts: [{type: "context" | "removed" | "added", text, oldNo, newNo}] in order, with 1-based
   * line numbers (oldNo for context/removed, newNo for context/added; offsets shift them).
   */
  function lineDiff(oldText, newText, oldOffset = 0, newOffset = 0) {
    const a = Array.isArray(oldText) ? oldText : splitLines(oldText);
    const b = Array.isArray(newText) ? newText : splitLines(newText);
    let start = 0;
    while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
    let endA = a.length;
    let endB = b.length;
    while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA -= 1; endB -= 1; }
    const middle = middleOps(a.slice(start, endA), b.slice(start, endB));
    const ops = [];
    for (let i = 0; i < start; i += 1) ops.push({ type: "context", text: a[i] });
    ops.push(...middle);
    for (let i = endA; i < a.length; i += 1) ops.push({ type: "context", text: a[i] });
    let oldNo = oldOffset;
    let newNo = newOffset;
    for (const op of ops) {
      if (op.type !== "added") op.oldNo = ++oldNo;
      if (op.type !== "removed") op.newNo = ++newNo;
    }
    return ops;
  }

  /** LCS of the changed middle; too large: everything removed then everything added. */
  function middleOps(a, b) {
    const n = a.length;
    const m = b.length;
    if (!n || !m || n * m > MAX_DIFF_CELLS) {
      return [...a.map((text) => ({ type: "removed", text })), ...b.map((text) => ({ type: "added", text }))];
    }
    const width = m + 1;
    const table = new Uint32Array((n + 1) * width);
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        table[i * width + j] = a[i] === b[j] ? table[(i + 1) * width + j + 1] + 1
          : Math.max(table[(i + 1) * width + j], table[i * width + j + 1]);
      }
    }
    const ops = [];
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (a[i] === b[j]) { ops.push({ type: "context", text: a[i] }); i += 1; j += 1; }
      else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) { ops.push({ type: "removed", text: a[i] }); i += 1; }
      else { ops.push({ type: "added", text: b[j] }); j += 1; }
    }
    while (i < n) ops.push({ type: "removed", text: a[i++] });
    while (j < m) ops.push({ type: "added", text: b[j++] });
    return ops;
  }

  /** Groups diff lines into hunks: each change with `context` unchanged lines around it (all of them when < 0). */
  function buildHunks(ops, context = CONTEXT_LINES) {
    if (context < 0) return ops.length ? [makeHunk(ops)] : [];
    const changed = ops.map((op, index) => (op.type === "context" ? -1 : index)).filter((index) => index >= 0);
    if (!changed.length) return [];
    const ranges = [];
    for (const index of changed) {
      const from = Math.max(0, index - context);
      const to = Math.min(ops.length - 1, index + context);
      const last = ranges[ranges.length - 1];
      if (last && from <= last[1] + 1) last[1] = Math.max(last[1], to);
      else ranges.push([from, to]);
    }
    return ranges.map(([from, to]) => makeHunk(ops.slice(from, to + 1)));
  }

  function makeHunk(lines, header = "") {
    const firstOld = lines.find((line) => line.oldNo != null);
    const firstNew = lines.find((line) => line.newNo != null);
    return {
      oldStart: firstOld ? firstOld.oldNo : null,
      newStart: firstNew ? firstNew.newNo : null,
      oldLines: lines.filter((line) => line.type !== "added").length,
      newLines: lines.filter((line) => line.type !== "removed").length,
      header,
      lines,
    };
  }

  /** "@@ -12,4 +12,6 @@ header" of a hunk (no numbers when they are unknown). */
  function hunkTitle(hunk) {
    const numbers = hunk.oldStart != null || hunk.newStart != null
      ? `@@ -${hunk.oldStart ?? 0},${hunk.oldLines} +${hunk.newStart ?? 0},${hunk.newLines} @@` : "@@";
    return hunk.header ? `${numbers} ${hunk.header}` : numbers;
  }

  const HUNK_HEADER = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$/;

  function cleanPath(raw) {
    const path = String(raw || "").split("\t")[0].trim();
    if (path === "/dev/null") return path;
    return path.replace(/^[ab]\//, "");
  }

  /**
   * Files and hunks of a unified diff: [{oldPath, newPath, path, hunks}]. Text around the diff (the summary line and
   * the excerpt of an edit result) is ignored; hunks without "--- / +++" headers belong to `fallbackPath`.
   */
  function parseUnifiedDiff(text, fallbackPath = "") {
    const lines = splitLines(text);
    const files = [];
    let file = null;
    let index = 0;
    const startFile = (oldPath, newPath) => {
      file = { oldPath, newPath, path: newPath && newPath !== "/dev/null" ? newPath : oldPath, hunks: [] };
      files.push(file);
    };
    while (index < lines.length) {
      const line = lines[index];
      if (line.startsWith("--- ") && index + 1 < lines.length && lines[index + 1].startsWith("+++ ")) {
        startFile(cleanPath(line.slice(4)), cleanPath(lines[index + 1].slice(4)));
        index += 2;
        continue;
      }
      if (!line.startsWith("@@")) { index += 1; continue; }
      if (!file) startFile(fallbackPath, fallbackPath);
      const match = line.match(HUNK_HEADER);
      let oldNo = match ? Number(match[1]) - 1 : null;
      let newNo = match ? Number(match[3]) - 1 : null;
      let oldLeft = match ? (match[2] === undefined ? 1 : Number(match[2])) : Infinity;
      let newLeft = match ? (match[4] === undefined ? 1 : Number(match[4])) : Infinity;
      if (match && Number(match[1]) === 0 && match[2] === "0") oldNo = 0;
      if (match && Number(match[3]) === 0 && match[4] === "0") newNo = 0;
      const header = match ? match[5].trim() : line.replace(/^@@[^@]*@@ ?/, "").trim();
      const hunkLines = [];
      index += 1;
      while (index < lines.length && (oldLeft > 0 || newLeft > 0)) {
        const body = lines[index];
        const sign = body[0];
        if (body.startsWith("\\")) { index += 1; continue; }              // "\ No newline at end of file"
        if (!match && (body.startsWith("@@") || (body.startsWith("--- ") && (lines[index + 1] || "").startsWith("+++ ")))) break;
        if (sign === " " || body === "") {
          if (!match && body === "") break;                               // without counts a blank line ends the hunk
          hunkLines.push({ type: "context", text: body.slice(1), oldNo: oldNo == null ? null : ++oldNo, newNo: newNo == null ? null : ++newNo });
          oldLeft -= 1; newLeft -= 1;
        } else if (sign === "-") {
          hunkLines.push({ type: "removed", text: body.slice(1), oldNo: oldNo == null ? null : ++oldNo, newNo: null });
          oldLeft -= 1;
        } else if (sign === "+") {
          hunkLines.push({ type: "added", text: body.slice(1), oldNo: null, newNo: newNo == null ? null : ++newNo });
          newLeft -= 1;
        } else {
          break;
        }
        index += 1;
      }
      const hunk = makeHunk(hunkLines, header);
      if (match) { hunk.oldStart = Number(match[1]); hunk.newStart = Number(match[3]); }
      hunk.complete = !match || (oldLeft <= 0 && newLeft <= 0);         // false: the diff text was cut short
      file.hunks.push(hunk);
    }
    return files.filter((entry) => entry.hunks.length);
  }

  /** {added, removed} lines of a list of files (or of hunks). */
  function diffStats(filesOrHunks) {
    let added = 0;
    let removed = 0;
    for (const item of filesOrHunks || []) {
      for (const hunk of item.hunks || [item]) {
        for (const line of hunk.lines || []) {
          if (line.type === "added") added += 1;
          else if (line.type === "removed") removed += 1;
        }
      }
    }
    return { added, removed };
  }

  /** The unified diff text of files built here (for the Copy button). */
  function diffText(files) {
    const out = [];
    for (const file of files || []) {
      if (file.path) out.push(`--- a/${file.oldPath || file.path}`, `+++ b/${file.newPath || file.path}`);
      for (const hunk of file.hunks) {
        out.push(hunkTitle(hunk));
        for (const line of hunk.lines) out.push(`${line.type === "added" ? "+" : line.type === "removed" ? "-" : " "}${line.text}`);
      }
    }
    return out.join("\n");
  }

  /** Hunks of edit pairs {old_text, new_text}: the real line numbers are not known from the arguments. */
  function editHunks(edits) {
    const hunks = [];
    for (const edit of edits || []) {
      if (!edit || typeof edit !== "object") continue;
      const ops = lineDiff(typeof edit.old_text === "string" ? edit.old_text : "", typeof edit.new_text === "string" ? edit.new_text : "");
      ops.forEach((op) => { op.oldNo = null; op.newNo = null; });
      if (ops.some((op) => op.type !== "context")) hunks.push(makeHunk(ops));
    }
    return hunks;
  }

  const TEXT_KEYS = ["path", "file_path", "filename"];
  const FILE_TOOLS = new Set(["write_file", "create_file", "append_file"]);
  const COMMAND_TOOLS = { run_python: ["python", "code"], python_session: ["python", "code"],
    run_shell: ["bash", "command"], shell_session: ["bash", "command"] };
  const EDIT_RESULT_TOOLS = new Set(["edit_file", "multi_edit", "replace_symbol", "apply_patch", "write_file"]);
  // Tools whose result holds a unified diff of changes made by another agent (no diff in their arguments)
  const RESULT_DIFF_TOOLS = new Set(["delegate_to_harness"]);

  function argumentPath(args) {
    for (const key of TEXT_KEYS) if (typeof args[key] === "string" && args[key].trim()) return args[key].trim();
    return "";
  }

  /** Arguments of a stored call may be a JSON string. */
  function normalizeArguments(args) {
    if (typeof args === "string") {
      try { const parsed = JSON.parse(args); return parsed && typeof parsed === "object" ? parsed : {}; } catch (_) { return {}; }
    }
    return args && typeof args === "object" ? args : {};
  }

  /**
   * What a tool call shows instead of its raw arguments:
   *   {kind: "file", path, language, code, rest}           write_file and the tools creating a file with its content
   *   {kind: "diff", path, language, files, numbered, rest}  edit_file, multi_edit, replace_symbol, apply_patch
   *   {kind: "command", language, code, rest}               run_python, python_session, run_shell, shell_session
   * or null (the arguments view stays). `rest` holds the other arguments (shown as text under the code).
   */
  function toolCodeView(name, rawArgs) {
    const args = normalizeArguments(rawArgs);
    const path = argumentPath(args);
    const without = (...keys) => Object.fromEntries(Object.entries(args).filter(([key]) => !keys.includes(key)));
    if (FILE_TOOLS.has(name) && typeof args.content === "string") {
      return { kind: "file", path, language: languageFromPath(path), code: args.content, rest: without("content", "path", "file_path") };
    }
    if (name === "edit_file" || name === "multi_edit") {
      const edits = name === "edit_file" ? [args] : (Array.isArray(args.edits) ? args.edits : []);
      const hunks = editHunks(edits);
      if (!hunks.length) return null;
      return { kind: "diff", path, language: languageFromPath(path), numbered: false,
        files: [{ path, oldPath: path, newPath: path, hunks }], rest: without("path", "old_text", "new_text", "edits") };
    }
    if (name === "replace_symbol" && typeof args.new_code === "string") {
      const lines = splitLines(args.new_code).map((text) => ({ type: "added", text, oldNo: null, newNo: null }));
      const symbol = String(args.symbol || "");
      const hunk = makeHunk(lines, String(args.action || "replace") === "insert_after" ? `after ${symbol}` : symbol);
      return { kind: "diff", path, language: languageFromPath(path), numbered: false,
        files: [{ path, oldPath: path, newPath: path, hunks: [hunk] }], rest: without("path", "new_code", "symbol", "action") };
    }
    if (name === "apply_patch" && typeof args.patch === "string") {
      const files = parseUnifiedDiff(args.patch, path);
      if (!files.length) return null;
      return { kind: "diff", path: files.length === 1 ? files[0].path : "", language: files.length === 1 ? languageFromPath(files[0].path) : "",
        numbered: true, files, rest: without("patch", "path") };
    }
    const command = COMMAND_TOOLS[name];
    if (command && typeof args[command[1]] === "string" && args[command[1]].trim()) {
      return { kind: "command", language: command[0], code: args[command[1]], rest: without(command[1]) };
    }
    return null;
  }

  /**
   * The diff in the result of an edit tool (real line numbers), or null: also when the engine cut it short (a long
   * diff ends with "... (N diff lines omitted)"), since the diff built from the arguments is then more complete.
   */
  function resultDiff(name, output, ok = true) {
    if (RESULT_DIFF_TOOLS.has(name)) {                  // a harness run's own diff: its complete files, even after a failure
      const files = parseUnifiedDiff(output).filter((file) => file.hunks.length && file.hunks.every((hunk) => hunk.complete));
      return files.length ? files : null;
    }
    if (!ok || !EDIT_RESULT_TOOLS.has(name)) return null;
    const files = parseUnifiedDiff(output);
    if (!files.length || files.some((file) => file.hunks.some((hunk) => !hunk.complete))) return null;
    return files;
  }

  /** The code view of a result diff for a step that had none (delegate_to_harness). */
  function resultDiffView(files) {
    return { kind: "diff", path: files.length === 1 ? files[0].path : "", numbered: true, files,
      language: files.length === 1 ? languageFromPath(files[0].path) : "", rest: {} };
  }

  // ------------------------------------------------------------------ highlighted lines

  const OPEN_TAG = /^<span class="([\w -]*)">/;
  const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" };

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (char) => ESCAPES[char]);
  }

  /**
   * highlight.js HTML of a whole text -> one HTML string per line, every line with balanced spans. Anything that is
   * not a highlight.js span tag or escaped text is escaped (the output never carries other markup).
   */
  function splitHighlightedLines(html) {
    const lines = [];
    const open = [];                      // class names of the spans open at this point
    let current = "";
    let index = 0;
    const source = String(html || "");
    while (index < source.length) {
      const char = source[index];
      if (char === "<") {
        const rest = source.slice(index, index + 200);
        const tag = rest.match(OPEN_TAG);
        if (tag) {
          open.push(tag[1]);
          current += `<span class="${tag[1]}">`;
          index += tag[0].length;
          continue;
        }
        if (rest.startsWith("</span>") && open.length) {
          open.pop();
          current += "</span>";
          index += 7;
          continue;
        }
        current += "&lt;";
        index += 1;
        continue;
      }
      if (char === "\n") {
        lines.push(current + "</span>".repeat(open.length));
        current = open.map((name) => `<span class="${name}">`).join("");
        index += 1;
        continue;
      }
      if (char === "&") {
        const entity = source.slice(index, index + 12).match(/^&(?:[a-z]+|#\d+|#x[\da-f]+);/i);
        current += entity ? entity[0] : "&amp;";
        index += entity ? entity[0].length : 1;
        continue;
      }
      current += char === ">" ? "&gt;" : char === '"' ? "&quot;" : char;
      index += 1;
    }
    lines.push(current + "</span>".repeat(open.length));
    return lines;
  }

  const MAX_HIGHLIGHT_CHARS = 300000;      // larger texts stay uncoloured (highlighting would freeze the page)

  /** highlight.js HTML of each line (hljs passed in: window.hljs), or null (no hljs, unknown language, too large). */
  function highlightLines(hljs, lines, language) {
    if (!hljs || !language || !hljs.getLanguage(language)) return null;
    const text = lines.join("\n");
    if (text.length > MAX_HIGHLIGHT_CHARS) return null;
    try {
      const split = splitHighlightedLines(hljs.highlight(text, { language, ignoreIllegals: true }).value);
      return split.length === lines.length ? split : null;
    } catch (_) {
      return null;
    }
  }

  /**
   * Rows of a code view: [{kind: "line" | "hunk" | "file", type, text, oldNo, newNo, hunk}]. A file or a command is
   * a list of "plain" lines numbered from 1; a diff has its hunk headers (when they carry numbers or a symbol, or
   * separate several hunks) and a file header per file when there are several.
   */
  function viewRows(view) {
    if (view.kind !== "diff") {
      return splitLines(view.code).map((text, index) => ({ kind: "line", type: "plain", text, newNo: index + 1 }));
    }
    const rows = [];
    const files = view.files || [];
    for (const file of files) {
      if (files.length > 1) rows.push({ kind: "file", text: file.path || "" });
      file.hunks.forEach((hunk, index) => {
        const numbered = hunk.oldStart != null || hunk.newStart != null;
        if (numbered || hunk.header || index > 0) rows.push({ kind: "hunk", text: hunkTitle(hunk) });
        for (const line of hunk.lines) rows.push({ kind: "line", type: line.type, text: line.text, oldNo: line.oldNo, newNo: line.newNo, hunk });
      });
    }
    return rows;
  }

  /**
   * Sets row.html (highlighted line) on the given rows. A diff hunk is highlighted as its old side and its new side,
   * so multi-line strings and comments keep their colours; a context line takes the new side.
   */
  function colourRows(hljs, rows, language) {
    if (!hljs || !language) return;
    const byHunk = new Map();
    const plain = [];
    for (const row of rows) {
      if (row.kind !== "line") continue;
      if (!row.hunk) { plain.push(row); continue; }
      if (!byHunk.has(row.hunk)) byHunk.set(row.hunk, []);
      byHunk.get(row.hunk).push(row);
    }
    if (plain.length) {
      const html = highlightLines(hljs, plain.map((row) => row.text), language);
      if (html) plain.forEach((row, index) => { row.html = html[index]; });
    }
    for (const hunkRows of byHunk.values()) {
      for (const side of ["old", "new"]) {
        const sideRows = hunkRows.filter((row) => row.type !== (side === "old" ? "added" : "removed"));
        const html = highlightLines(hljs, sideRows.map((row) => row.text), language);
        if (!html) continue;
        sideRows.forEach((row, index) => {
          if (side === "old" && row.type === "context") return;
          row.html = html[index];
        });
      }
    }
  }

  // ------------------------------------------------------------------ terminal colours

  // CSI (ESC [ ... final byte), OSC (ESC ] ... BEL or ESC \), other two-byte escapes
  // eslint-disable-next-line no-control-regex
  const ANSI = /\u001b\[([0-9;?]*)([@-~])|\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)?|\u001b[@-Z\\-_]|\u009b[0-9;?]*[@-~]/g;
  const COLOR_NAMES = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"];

  /**
   * Carriage returns of progress bars: only what was written last on each line stays ("10%\r100%" -> "100%"); a
   * carriage return at the end overwrites nothing ("100%\r" -> "100%").
   */
  function collapseCarriageReturns(text) {
    return String(text == null ? "" : text).replace(/\r\n/g, "\n").split("\n")
      .map((line) => (line.includes("\r") ? line.split("\r").filter(Boolean).pop() || "" : line))
      .join("\n");
  }

  function stripAnsi(text) {
    return collapseCarriageReturns(String(text == null ? "" : text).replace(ANSI, ""));
  }

  function hasAnsi(text) {
    return /\u001b|\u009b/.test(String(text || ""));      // eslint-disable-line no-control-regex
  }

  function colorClass(prefix, code) {
    if (code >= 30 && code <= 37) return `${prefix}-${COLOR_NAMES[code - 30]}`;
    if (code >= 90 && code <= 97) return `${prefix}-bright-${COLOR_NAMES[code - 90]}`;
    return "";
  }

  /**
   * Segments [{text, classes: ["ansi-bold", "ansi-fg-red", "ansi-bg-bright-blue"...]}] of a text with SGR colour
   * codes; every other escape sequence is dropped. 256-colour codes 0-15 map to the 16 named colours, the others
   * (and 24-bit colours) are dropped.
   */
  function ansiSegments(text) {
    const source = collapseCarriageReturns(text);
    const segments = [];
    const state = { bold: false, dim: false, italic: false, underline: false, fg: "", bg: "" };
    let last = 0;
    const push = (piece) => {
      if (!piece) return;
      const classes = [];
      if (state.bold) classes.push("ansi-bold");
      if (state.dim) classes.push("ansi-dim");
      if (state.italic) classes.push("ansi-italic");
      if (state.underline) classes.push("ansi-underline");
      if (state.fg) classes.push(state.fg);
      if (state.bg) classes.push(state.bg);
      const previous = segments[segments.length - 1];
      if (previous && previous.classes.join(" ") === classes.join(" ")) previous.text += piece;
      else segments.push({ text: piece, classes });
    };
    ANSI.lastIndex = 0;
    let match;
    while ((match = ANSI.exec(source))) {
      push(source.slice(last, match.index));
      last = ANSI.lastIndex;
      if (match[2] !== "m") continue;                        // cursor moves, erase line...: dropped
      const codes = (match[1] || "0").split(";").map((part) => (part === "" ? 0 : Number(part)));
      for (let i = 0; i < codes.length; i += 1) {
        const code = codes[i];
        if (code === 0) Object.assign(state, { bold: false, dim: false, italic: false, underline: false, fg: "", bg: "" });
        else if (code === 1) state.bold = true;
        else if (code === 2) state.dim = true;
        else if (code === 3) state.italic = true;
        else if (code === 4) state.underline = true;
        else if (code === 22) { state.bold = false; state.dim = false; }
        else if (code === 23) state.italic = false;
        else if (code === 24) state.underline = false;
        else if (code === 39) state.fg = "";
        else if (code === 49) state.bg = "";
        else if ((code >= 30 && code <= 37) || (code >= 90 && code <= 97)) state.fg = colorClass("ansi-fg", code);
        else if ((code >= 40 && code <= 47) || (code >= 100 && code <= 107)) state.bg = colorClass("ansi-bg", code - 10);
        else if (code === 38 || code === 48) {
          const target = code === 38 ? "fg" : "bg";
          if (codes[i + 1] === 5) {
            const value = codes[i + 2];
            state[target] = value < 8 ? colorClass(`ansi-${target}`, 30 + value) : value < 16 ? colorClass(`ansi-${target}`, 82 + value) : "";
            i += 2;
          } else if (codes[i + 1] === 2) {
            state[target] = "";
            i += 4;
          }
        }
      }
    }
    push(source.slice(last));
    return segments;
  }

  /** {lines: the first `max` lines, hidden: how many more there are}. */
  function limitLines(textOrLines, max) {
    const lines = Array.isArray(textOrLines) ? textOrLines : splitLines(textOrLines);
    if (!(max >= 0) || lines.length <= max) return { lines, hidden: 0 };
    return { lines: lines.slice(0, max), hidden: lines.length - max };
  }

  return {
    languageFromPath, splitLines, lineDiff, buildHunks, hunkTitle, parseUnifiedDiff, diffStats, diffText, editHunks,
    toolCodeView, resultDiff, resultDiffView, normalizeArguments, splitHighlightedLines, escapeHtml, highlightLines, viewRows, colourRows,
    ansiSegments, stripAnsi, hasAnsi, limitLines,
  };
}));
