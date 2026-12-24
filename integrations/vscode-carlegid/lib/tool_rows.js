/**
 * Compact rows of the tool calls in the chat ("● Read calc.py", "● Bash  npm test", "● Update calc.py" with its
 * diff), as the chat of an agentic IDE shows them: a verb, the main argument, a one-line result, and the details
 * (output, diff) folded under the row.
 *
 * Pure module (no DOM, no VS Code): used by the webview (window.CarlEgidToolRows) and tested with `node --test`.
 * Works on the live events (tool_call / tool_result) and on the stored messages of a chat (assistant.tool_calls +
 * the tool messages), so the history looks like the live turn.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CarlEgidToolRows = api;
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const MAX_DETAIL_CHARS = 120;
  const MAX_OUTPUT_LINES = 40;
  const MAX_DIFF_LINES = 60;

  // tool name -> [verb, argument keys tried in order]
  const TOOLS = {
    read_file: ["Read", ["path"]],
    read_files: ["Read", ["paths"]],
    write_file: ["Write", ["path"]],
    edit_file: ["Update", ["path"]],
    multi_edit: ["Update", ["path"]],
    replace_symbol: ["Update", ["path", "symbol"]],
    delete_file: ["Delete", ["path"]],
    list_directory: ["List", ["path"]],
    list_files: ["List", ["path"]],
    search_code: ["Search", ["query", "pattern"]],
    grep: ["Search", ["pattern", "query"]],
    find_files: ["Search", ["pattern", "query"]],
    run_shell: ["Bash", ["command"]],
    shell_session: ["Bash", ["command", "input"]],
    run_python: ["Python", ["filename", "code"]],
    run_tests: ["Test", ["target", "command"]],
    update_todos: ["Update Todos", []],
    web_search: ["Web Search", ["query"]],
    fetch_url: ["Fetch", ["url"]],
    search_documents: ["Search documents", ["query"]],
    open_project: ["Open project", ["path"]],
    git_commit: ["Git commit", ["message"]],
    install_package: ["Install", ["package", "name"]],
    delegate: ["Task", ["task", "description"]],
    delegate_parallel: ["Tasks", ["tasks"]],
    delegate_to_harness: ["Harness", ["task"]],
    arena: ["Arena", ["task"]],
    ask_user: ["Question", ["question"]],
  };

  function firstLine(value, max = MAX_DETAIL_CHARS) {
    const text = String(value == null ? "" : value).split("\n").find((line) => line.trim()) || "";
    const trimmed = text.trim();
    return trimmed.length > max ? `${trimmed.slice(0, max - 1)}…` : trimmed;
  }

  function shortPath(value, root) {
    const text = String(value || "");
    const base = String(root || "").replace(/[\\/]+$/, "");
    if (base && (text.startsWith(`${base}/`) || text.startsWith(`${base}\\`))) return text.slice(base.length + 1);   // POSIX or Windows
    return text;
  }

  function argumentText(value, root) {
    if (Array.isArray(value)) return value.map((item) => shortPath(typeof item === "string" ? item : JSON.stringify(item), root)).join(", ");
    if (value && typeof value === "object") return JSON.stringify(value);
    return shortPath(value, root);
  }

  /** "Read" / "Bash"... and the main argument of a call. */
  function title(name, args, root = "") {
    const known = TOOLS[name];
    const verb = known ? known[0] : String(name || "tool").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
    const keys = known ? known[1] : Object.keys(args || {});
    let detail = "";
    for (const key of keys) {
      const value = args && args[key];
      if (value !== undefined && value !== null && value !== "") {
        detail = firstLine(argumentText(value, root));
        break;
      }
    }
    return { verb, detail };
  }

  function splitLines(text) {
    return String(text || "").replace(/\r\n/g, "\n").replace(/\n$/, "").split("\n");
  }

  /** -/+ lines of what an edit call replaces (from its arguments: the file itself is not needed). */
  function diffLines(name, args) {
    if (!args || typeof args !== "object") return [];
    let lines = [];
    if (name === "write_file" && typeof args.content === "string") {
      lines = splitLines(args.content).map((line) => ["+", line]);
    } else if (name === "edit_file" || name === "multi_edit") {
      const edits = name === "edit_file" ? [args] : (Array.isArray(args.edits) ? args.edits : []);
      edits.forEach((edit, index) => {
        if (!edit || typeof edit !== "object") return;
        if (index) lines.push(["@", "…"]);
        if (typeof edit.old_text === "string") lines.push(...splitLines(edit.old_text).map((line) => ["-", line]));
        if (typeof edit.new_text === "string") lines.push(...splitLines(edit.new_text).map((line) => ["+", line]));
      });
    }
    if (lines.length > MAX_DIFF_LINES) lines = [...lines.slice(0, MAX_DIFF_LINES), ["@", `… +${lines.length - MAX_DIFF_LINES}`]];
    return lines;
  }

  /** "Added 3 lines, removed 1 line" of an edit (counts of the diff lines). */
  function diffSummary(lines) {
    const added = lines.filter(([sign]) => sign === "+").length;
    const removed = lines.filter(([sign]) => sign === "-").length;
    return { added, removed };
  }

  /** The one-line result under the row and the folded output. */
  function result(name, output, ok) {
    const text = String(output == null ? "" : output);
    const lines = splitLines(text);
    const shown = lines.slice(0, MAX_OUTPUT_LINES);
    const more = Math.max(0, lines.length - shown.length);
    let summary;
    if (ok === false) summary = firstLine(text) || "failed";
    else if (name === "read_file") summary = `${text ? lines.length : 0} lines`;
    else summary = firstLine(text);
    return { summary, output: shown.join("\n"), more };
  }

  /**
   * The rows of a stored chat: for each assistant message, its tool calls paired with the tool messages that
   * answer them (by tool_call_id, else in order). Returns [{messageId, rows: [{id, name, args, ok, output, startedAt,
   * finishedAt}]}]: the times of the call's message and of its answer (a step's duration; null when unknown).
   */
  function rowsFromMessages(messages) {
    const list = (messages || []).filter(Boolean);
    const results = new Map();
    for (const message of list) {
      if (message.role === "tool" && message.tool_call_id) results.set(message.tool_call_id, message);
    }
    const out = [];
    list.forEach((message, index) => {
      if (message.role !== "assistant" || !(message.tool_calls || []).length) return;
      // The tool messages right after this one that carry no id answer its id-less calls in order
      const unpaired = [];
      for (let next = index + 1; next < list.length && list[next].role === "tool"; next += 1) {
        if (!list[next].tool_call_id) unpaired.push(list[next]);
      }
      out.push({
        messageId: message.id,
        rows: message.tool_calls.map((call) => {
          const name = call.name || (call.function && call.function.name) || "tool";
          let args = call.arguments || (call.function && call.function.arguments) || {};
          if (typeof args === "string") {
            try { args = JSON.parse(args); } catch (_) { args = {}; }
          }
          const answer = (call.id ? results.get(call.id) : unpaired.shift()) || null;
          return { id: call.id || "", name, args, ok: answer ? answer.tool_ok !== false : null, output: answer ? answer.content || "" : "",
            startedAt: message.created_at || null, finishedAt: answer ? answer.created_at || null : null };
        }),
      });
    });
    return out;
  }

  // The argument that IS the input of a call (the IN box): a command, code, a query...
  const INPUT_KEYS = ["command", "code", "input", "query", "pattern", "url", "target", "task", "question", "message"];

  /** The IN text of a call: its main input argument, else all its arguments as JSON ("" without arguments). */
  function inputText(name, args) {
    if (!args || typeof args !== "object") return "";
    for (const key of INPUT_KEYS) {
      if (typeof args[key] === "string" && args[key].trim()) return args[key];
    }
    const keys = Object.keys(args);
    return keys.length ? JSON.stringify(args, null, 2) : "";
  }

  return { TOOLS, title, diffLines, diffSummary, result, rowsFromMessages, firstLine, inputText, MAX_OUTPUT_LINES };
}));
