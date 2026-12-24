// @ts-check
/**
 * What the collapsed row of a tool step says without opening it (components/tool_step.js), computed from the call and
 * its output alone: no model call, no request, no DOM (tested with node).
 *
 *   resultBody(output)            the output without the engine's "Exit code: N / --- output ---" header, and N
 *   countLines(text)              lines of a text ("" = 0; a final newline is not a line)
 *   testCounts(output)            {passed, failed, errors} from the summary of CarlEgid's run_tests, pytest, jest,
 *                                 vitest or cargo test (null when no summary is found)
 *   outcomeBadge(name, output, ok)  {tone: "ok" | "danger", template, params} for the row: tests failed / passed,
 *                                 the exit code of a failed command, a time limit; null when nothing worth a badge
 *   failureLine(output)           the line that names the error (AssertionError: ..., error[E0308]: ..., FAILED ...)
 *   describeStep(name, args)      {template, params}: what the step does ("Run the tests in {target}"), or null
 *   formatStepDuration(ms)        "0.4 s", "12 s", "4 min 18 s"
 *   GROUP_KINDS, GROUP_MIN        the steps that only read or search ("read" | "search" | "list"): GROUP_MIN or more
 *                                 in a row fold into one group row
 *   groupParts(names)             [{template, params}] of a group row ("Read 4 files", "2 searches"), in that order
 *   backgroundRun(output)         {name, pid} of a run_shell command that went on in the background
 *                                 (engine/tools/code/background_commands.py), else null
 *
 * Templates are English (marked with mark()); the caller translates them with t(). Parameters are never translated.
 *
 * Shared by the web chat (components/tool_step.js) and the VS Code chat panel (media/chat_steps.js). The file is a
 * UMD script: an ES module import (web interface) or a <script> (VS Code webview) sets
 * globalThis.CarlEgidToolStepText; node's require() also returns it. The copies (interface/js/utils/tool_step_text.js,
 * the canonical one, and integrations/vscode-carlegid/lib/tool_step_text.js) must stay byte-identical: a test checks it.
 */

(function (root, factory) {
  const api = factory();
  // @ts-ignore: CommonJS only (node's require(); an ES module importing this file under node sees it as CommonJS)
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) /** @type {any} */ (root).CarlEgidToolStepText = api;
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  /** Marks an English template for the catalogs (scripts/i18n/extract_i18n.py); the caller translates it. */
  const mark = (/** @type {string} */ text) => text;

  const EXIT_HEADER = /^Exit code: (-?\d+)\n(?:--- output ---\n)?/;
  const MAX_LINE = 140;
  const TAIL = 6000;           // summaries and errors are at the end: only the tail of a long output is read
  const SUMMARY = 1500;        // pytest, jest and vitest print their counts in the last lines

  /** The head (CarlEgid's own run_tests header) and the tail of a long text. */
  function ends(text) {
    return text.length <= 2 * TAIL ? text : `${text.slice(0, 400)}\n${text.slice(-TAIL)}`;
  }

  /** @param {unknown} output */
  function resultBody(output) {
    const text = String(output ?? "");
    const head = EXIT_HEADER.exec(text);
    return head ? { body: text.slice(head[0].length), exit: Number(head[1]) } : { body: text, exit: null };
  }

  /** @param {unknown} text */
  function countLines(text) {
    const value = String(text ?? "");
    if (!value) return 0;
    let lines = 1;
    for (let i = value.indexOf("\n"); i !== -1; i = value.indexOf("\n", i + 1)) lines += 1;
    return value.endsWith("\n") ? lines - 1 : lines;
  }

  const COUNT_WORDS = { passed: "passed", failed: "failed", error: "errors", errors: "errors" };

  /** "1 failed, 10 passed, 1852 deselected, 1 error" -> {passed, failed, errors} */
  function countsOf(phrase) {
    const found = { passed: 0, failed: 0, errors: 0 };
    let any = false;
    for (const match of phrase.matchAll(/(\d+) (passed|failed|errors?)\b/g)) {
      found[COUNT_WORDS[match[2]]] += Number(match[1]);
      any = true;
    }
    return any ? found : null;
  }

  /** @param {unknown} output */
  function testCounts(output) {
    const full = String(output ?? "");
    if (!/passed|failed|error/.test(full.length > 2 * TAIL ? full.slice(-TAIL) + full.slice(0, 400) : full)) return null;
    const own = /Tests \([^)]*\): (?:ALL PASSED|THERE ARE FAILURES) - (\d+) passed, (\d+) failed, (\d+) errors/.exec(full.slice(0, 400));
    if (own) return { passed: Number(own[1]), failed: Number(own[2]), errors: Number(own[3]) };
    const text = full.includes("test result: ") ? ends(full) : full.slice(-SUMMARY);
    const cargo = [...text.matchAll(/test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed/g)];
    if (cargo.length) {
      return cargo.reduce((sum, m) => ({ passed: sum.passed + Number(m[1]), failed: sum.failed + Number(m[2]), errors: 0 }),
        { passed: 0, failed: 0, errors: 0 });
    }
    const jest = [...text.matchAll(/^Tests:\s+(.*\d+ total)\s*$/gm)].pop();
    if (jest) return countsOf(jest[1]);
    const vitest = [...text.matchAll(/^\s*Tests\s+((?:\d+ (?:failed|passed|skipped)\s*\|?\s*)+)\(\d+\)\s*$/gm)].pop();
    if (vitest) return countsOf(vitest[1]);
    // pytest's last line: "=== 1 failed, 10 passed in 3.21s ===" or, with -q, "1 failed, 10 passed in 32.54s"
    const pytest = [...text.matchAll(/^[= ]*((?:\d+ \w+(?:, )?)+) in [\d.]+s\b/gm)].pop();
    return pytest ? countsOf(pytest[1]) : null;
  }

  const TEST_TOOLS = new Set(["run_tests", "run_shell", "shell_session", "run_python", "python_session"]);

  /**
   * @param {string} name @param {unknown} output @param {boolean} ok
   * @returns {{tone: "ok" | "danger", template: string, params: Record<string, unknown> | null} | null}
   */
  function outcomeBadge(name, output, ok) {
    if (TEST_TOOLS.has(name)) {
      const counts = testCounts(output);
      if (counts && counts.failed + counts.errors > 0) return { tone: "danger", template: mark("Tests failed"), params: null };
      if (counts && counts.passed > 0) {
        return { tone: "ok", template: mark("{count} tests passed"), params: { count: counts.passed } };
      }
    }
    if (ok) return null;
    const text = String(output ?? "");
    if (/\btimed out\b|\btimeout after\b|\bstopped after \d+ ?s\b/i.test(text)) return { tone: "danger", template: mark("Timed out"), params: null };
    const { exit } = resultBody(text);
    return exit ? { tone: "danger", template: mark("Exit code {code}"), params: { code: exit } } : null;
  }

  const ERROR_LINE = /^(?:E\s+)?(?:[\w.]*(?:Error|Exception|Exit)\b:?.*|error(?:\[\w+\])?:.*|FAILED .*|panic(?:ked)?\b.*|fatal: .*)$/;

  const ERROR_HINT = /Error|Exception|Exit|error|FAILED|panic|fatal/;

  /** @param {unknown} output */
  function failureLine(output) {
    const text = resultBody(output).body;
    let end = text.length;
    for (let seen = 0; end > 0 && seen < 300; seen += 1) {
      const start = text.lastIndexOf("\n", end - 1) + 1;
      const raw = text.slice(start, end);
      end = start - 1;
      if (!ERROR_HINT.test(raw)) continue;
      const line = raw.trim();
      if (ERROR_LINE.test(line) && !/^\d+ (?:failed|passed)/.test(line)) {
        const shown = line.replace(/^E\s+/, "");
        return shown.length > MAX_LINE ? `${shown.slice(0, MAX_LINE - 1)}…` : shown;
      }
    }
    return "";
  }

  // ------------------------------------------------------------------ what a step does

  /** The last path segment, or the text itself. */
  function base(path) {
    return String(path || "").split(/[\\/]/).filter(Boolean).pop() || String(path || "");
  }

  function short(text, limit = 48) {
    const value = String(text || "").trim();
    return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
  }

  /** Words of a shell line without its quotes (enough to recognise the program and its first arguments). */
  function words(line) {
    return [...line.matchAll(/"([^"]*)"|'([^']*)'|(\S+)/g)].map((m) => m[1] ?? m[2] ?? m[3]);
  }

  /** The command that matters in a line: after "cd x &&", variables, timeout, uv run, env, nice, sudo. */
  function mainCommand(command) {
    const first = String(command || "").split("\n")[0];
    const parts = first.split(/\s*(?:&&|;)\s*/).filter((part) => part && !/^(?:cd|export|source|set)\b/.test(part.trim()));
    let list = words(parts[0] || first);
    const skip = (/** @type {RegExp} */ test, count = 1) => { while (list.length && test.test(list[0])) list = list.slice(count); };
    skip(/^\w+=/);
    for (;;) {
      const before = list.length;
      if (["timeout"].includes(list[0])) list = list.slice(list[1] && /^\d/.test(list[1]) ? 2 : 1);
      if (["env", "nice", "sudo", "time", "exec", "command"].includes(list[0])) list = list.slice(1);
      if (list[0] === "uv" && list[1] === "run") list = list.slice(2);
      if (["poetry", "pipenv", "pdm"].includes(list[0]) && list[1] === "run") list = list.slice(2);
      skip(/^\w+=/);
      if (list.length === before) break;
    }
    if (/^python\d?(?:\.\d+)?$|\/python\d?(?:\.\d+)?$/.test(list[0] || "") && list[1] === "-m") list = list.slice(2);
    return list;
  }

  const SHELL_STEPS = [
    [/^(?:pytest|py\.test)$/, (w) => target(w.slice(1)) ? { template: mark("Run the tests in {target}"), params: { target: target(w.slice(1)) } } : { template: mark("Run the tests"), params: null }],
    [/^(?:npm|pnpm|yarn|bun)$/, (w) => (w[1] === "test" || (w[1] === "run" && /^test/.test(w[2] || ""))) ? { template: mark("Run the tests"), params: null }
      : ["install", "i", "add", "ci"].includes(w[1]) ? { template: mark("Install the packages"), params: null }
      : w[1] === "run" && w[2] ? { template: mark("Run the {script} script"), params: { script: short(w[2], 24) } } : null],
    [/^cargo$/, (w) => w[1] === "test" ? { template: mark("Run the tests"), params: null } : w[1] ? { template: mark("Cargo: {action}"), params: { action: w[1] } } : null],
    [/^go$/, (w) => w[1] === "test" ? { template: mark("Run the tests"), params: null } : null],
    [/^(?:git)$/, (w) => w[1] ? { template: mark("Git: {action}"), params: { action: w.slice(1, w[1] === "-C" ? 4 : 2).filter((x) => x !== "-C").pop() || w[1] } } : null],
    [/^(?:grep|rg|ag|ack|git-grep)$/, (w) => {
      const pattern = w.slice(1).find((x) => !x.startsWith("-"));
      return pattern ? { template: mark("Search for {pattern}"), params: { pattern: `"${short(pattern, 32)}"` } } : null;
    }],
    [/^(?:ls|tree|du)$/, (w) => ({ template: mark("List {path}"), params: { path: short(w.slice(1).find((x) => !x.startsWith("-")) || ".", 40) } })],
    [/^find$/, () => ({ template: mark("Find files"), params: null })],
    [/^(?:cat|head|tail|less|bat|wc)$/, (w) => {
      const file = w.slice(1).filter((x) => !x.startsWith("-") && !/^\d+$/.test(x)).pop();
      return file ? { template: mark("Read {file}"), params: { file: base(file) } } : null;
    }],
    [/^sed$/, (w) => w.includes("-n") || w.includes("-n'") ? { template: mark("Read {file}"), params: { file: base(w[w.length - 1]) } }
      : w.includes("-i") ? { template: mark("Edit {file}"), params: { file: base(w[w.length - 1]) } } : null],
    [/^(?:mkdir)$/, (w) => ({ template: mark("Create the folder {path}"), params: { path: short(w.filter((x) => !x.startsWith("-"))[1] || "", 40) } })],
    [/^(?:cp|rsync)$/, () => ({ template: mark("Copy files"), params: null })],
    [/^mv$/, () => ({ template: mark("Move files"), params: null })],
    [/^(?:rm|rmdir)$/, () => ({ template: mark("Delete files"), params: null })],
    [/^(?:make|cmake|ninja)$/, (w) => ({ template: mark("Build {target}"), params: { target: w.slice(1).find((x) => !x.startsWith("-")) || w[0] } })],
    [/^(?:pip|pip3|conda|mamba|apt|apt-get|brew)$/, (w) => ["install", "add"].includes(w[1]) ? { template: mark("Install the packages"), params: null } : null],
    [/^(?:curl|wget)$/, (w) => {
      const url = w.slice(1).find((x) => /^https?:\/\//.test(x));
      return url ? { template: mark("Download {url}"), params: { url: short(url.replace(/^https?:\/\//, ""), 40) } } : null;
    }],
    [/^(?:ruff|eslint|flake8|pylint|mypy|tsc|clippy)$/, (w) => ({ template: mark("Check the code with {tool}"), params: { tool: w[0] } })],
    [/^(?:python\d?(?:\.\d+)?|node|deno|ruby|bash|sh)$/, (w) => {
      const script = w.slice(1).find((x) => x === "-" || !x.startsWith("-"));
      if (!script || script === "-" || script.startsWith("<") || w.includes("-c") || w.includes("-e")) return { template: mark("Run an inline {language} script"), params: { language: w[0].replace(/\d.*$/, "") } };
      return { template: mark("Run {file}"), params: { file: base(script) } };
    }],
  ];

  /** The test file or folder named in pytest's arguments. */
  function target(rest) {
    const paths = rest.filter((x) => !x.startsWith("-") && /[/.]|::/.test(x));
    return paths.length ? short(paths.length > 1 ? `${base(paths[0])} +${paths.length - 1}` : paths[0].replace(/^tests\//, "tests/"), 44) : "";
  }

  const COMMAND_ARG = { run_shell: "command", shell_session: "command", run_python: "code", python_session: "code" };

  /**
   * @param {string} name @param {Record<string, any>} args
   * @returns {{template: string, params: Record<string, unknown> | null} | null}
   */
  function describeStep(name, args) {
    const value = args && typeof args === "object" ? args : {};
    const path = value.path || value.file_path || value.file || "";
    if (name === "read_file" && path) {
      const from = Number(value.offset || value.start_line || 0);
      const count = Number(value.limit || 0);
      return from && count ? { template: mark("Read {file}, lines {from}-{to}"), params: { file: base(path), from, to: from + count - 1 } }
        : { template: mark("Read {file}"), params: { file: base(path) } };
    }
    if ((name === "edit_file" || name === "multi_edit" || name === "replace_symbol") && path) return { template: mark("Edit {file}"), params: { file: base(path) } };
    if (name === "write_file" && path) return { template: mark("Write {file}"), params: { file: base(path) } };
    if (name === "run_tests") {
      const where = short(value.target || value.path || value.selection || "", 44);
      return where ? { template: mark("Run the tests in {target}"), params: { target: where } } : { template: mark("Run the tests"), params: null };
    }
    if ((name === "search_files" || name === "grep" || name === "search_code") && (value.pattern || value.query)) {
      return { template: mark("Search for {pattern}"), params: { pattern: `"${short(value.pattern || value.query, 32)}"` } };
    }
    if (name === "run_python" || name === "python_session") {
      return value.code || value.input ? { template: mark("Run an inline {language} script"), params: { language: "python" } } : null;
    }
    const key = COMMAND_ARG[name];
    if (!key || typeof value[key] !== "string") return null;
    const list = mainCommand(value[key]);
    const program = base(list[0] || "");
    for (const [test, make] of SHELL_STEPS) {
      if (/** @type {RegExp} */ (test).test(program)) return /** @type {any} */ (make)([program, ...list.slice(1)]);
    }
    return null;
  }

  /** @param {number} ms */
  function formatStepDuration(ms) {
    const value = Math.max(0, Number(ms) || 0);
    if (value < 1000) return `${(value / 1000).toFixed(1)} s`;
    const seconds = Math.round(value / 1000);
    if (seconds < 60) return `${seconds} s`;
    const minutes = Math.floor(seconds / 60);
    return minutes >= 60 ? `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`
      : `${minutes} min ${String(seconds % 60).padStart(2, "0")} s`;
  }

  // ------------------------------------------------------------------ groups of reading steps

  /** Steps that only read or search: GROUP_MIN or more in a row become one group row ("Read 4 files · 2 searches"). */
  const GROUP_KINDS = {
    read_file: "read", inspect_file: "read", file_outline: "read", fetch_webpage: "read", lookup_api: "read",
    search_code: "search", find_files: "search", recall: "search", search_conversations: "search", web_search: "search",
    list_directory: "list",
  };
  const GROUP_MIN = 3;

  const GROUP_TEXTS = {
    read: [mark("Read 1 file"), mark("Read {count} files")],
    search: [mark("1 search"), mark("{count} searches")],
    list: [mark("Listed 1 folder"), mark("Listed {count} folders")],
  };

  /** @param {string[]} names the tool names of a group's steps @returns {{template: string, params: {count: number} | null}[]} */
  function groupParts(names) {
    /** @type {Record<string, number>} */
    const counts = { read: 0, search: 0, list: 0 };
    for (const name of names) if (GROUP_KINDS[name]) counts[GROUP_KINDS[name]] += 1;
    return Object.entries(counts).filter(([, count]) => count)
      .map(([kind, count]) => (count === 1 ? { template: GROUP_TEXTS[kind][0], params: null } : { template: GROUP_TEXTS[kind][1], params: { count } }));
  }

  const MOVED = /^Running in the background as (bg-[0-9a-f]+) \(PID (\d+)\)/;

  /** @param {unknown} output @returns {{name: string, pid: number} | null} */
  function backgroundRun(output) {
    const found = MOVED.exec(String(output ?? "").slice(0, 200));
    return found ? { name: found[1], pid: Number(found[2]) } : null;
  }

  return { resultBody, countLines, testCounts, outcomeBadge, failureLine, describeStep, formatStepDuration,
    GROUP_KINDS, GROUP_MIN, groupParts, backgroundRun };
}));
