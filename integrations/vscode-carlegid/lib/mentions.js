/**
 * `@` mentions of the chat input, the pure part: what is being typed at the caret, the tokens inserted
 * (`@file:src/app.py`, `@folder:src`, `@symbol:parse_args`, `@problems`, `@terminal`, `@git-diff`; a value with
 * spaces is quoted: `@file:"my notes.md"`), the mentions of a message, and the size caps of the context blocks
 * sent to the engine as "context" cards of the user message (engine/integrations/channels/cards.py).
 * `@agent:name` is not a context block: parseMentions skips it, the token stays in the text and the engine gives the
 * message to that custom agent (engine/agents/custom), or offers it to that domain agent alone (engine/domains).
 *
 * Shared by the extension (Node) and the chat webview (window.CarlEgidMentions). No VS Code dependency.
 */

(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.CarlEgidMentions = factory();
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const KINDS = [
    { kind: "file", argument: true, description: "Attach a file of the workspace" },
    { kind: "folder", argument: true, description: "Attach the list of files of a folder" },
    { kind: "symbol", argument: true, description: "Attach the code of a function, class or symbol" },
    { kind: "problems", argument: false, description: "Attach the errors and warnings of the workspace" },
    { kind: "terminal", argument: false, description: "Attach the latest terminal output (or the terminal selection)" },
    { kind: "git-diff", argument: false, description: "Attach the uncommitted changes (git diff)" },
    // Not a context block: the token stays in the message and the engine gives the message to that agent
    { kind: "agent", argument: true, description: "Give the message to an agent (custom agents, then CarlEgid's domain agents)" },
  ];
  const ARGUMENT_KINDS = KINDS.filter((k) => k.argument).map((k) => k.kind);
  const PLAIN_KINDS = KINDS.filter((k) => !k.argument).map((k) => k.kind);

  const LIMITS = {
    maxMentions: 8,          // context blocks per message
    blockChars: 8000,        // one block
    totalChars: 24000,       // all the blocks of a message (the engine caps again)
    folderEntries: 200,
    problems: 60,
    symbolLines: 200,
    terminalChars: 6000,
  };

  /** The mention being typed at the caret: {start, end, kind|null, query} or null. */
  function mentionAt(text, caret) {
    const source = String(text || "");
    const end = Math.max(0, Math.min(caret === undefined ? source.length : caret, source.length));
    let start = end;
    let inQuote = false;
    while (start > 0) {
      const ch = source[start - 1];
      if (ch === "\"") inQuote = !inQuote;
      if (/\s/.test(ch) && !inQuote) break;
      start -= 1;
    }
    const token = source.slice(start, end);
    if (!token.startsWith("@")) return null;
    const body = token.slice(1);
    const colon = body.indexOf(":");
    if (colon < 0) return { start, end, kind: null, query: body };
    const kind = body.slice(0, colon).toLowerCase();
    if (!ARGUMENT_KINDS.includes(kind)) return null;
    return { start, end, kind, query: body.slice(colon + 1).replace(/^"/, "").replace(/"$/, "") };
  }

  /** The kinds whose name starts with the typed text. */
  function kindSuggestions(query) {
    const wanted = String(query || "").toLowerCase();
    return KINDS.filter((k) => k.kind.startsWith(wanted));
  }

  /** Token inserted for a mention ("@problems", "@file:src/a.py", '@file:"a b.py"'). */
  function formatMention(kind, value) {
    if (!ARGUMENT_KINDS.includes(kind)) return `@${kind}`;
    const text = String(value || "");
    return /[\s"]/.test(text) ? `@${kind}:"${text.replace(/"/g, "")}"` : `@${kind}:${text}`;
  }

  /** The mentions of a message, in order, without duplicates: [{kind, value}]. */
  function parseMentions(text) {
    const found = [];
    const seen = new Set();
    const pattern = /(^|\s)@(file|folder|symbol):(?:"([^"\n]+)"|(\S+))|(^|\s)@(problems|terminal|git-diff)(?=$|[\s.,;:!?)\]])/g;
    let match;
    while ((match = pattern.exec(String(text || ""))) !== null) {
      const kind = match[2] || match[6];
      const value = match[2] ? (match[3] || match[4] || "").replace(/[.,;:!?)\]]+$/, "") : "";
      const key = `${kind}\u0000${value}`;
      if (seen.has(key) || (match[2] && !value)) continue;
      seen.add(key);
      found.push({ kind, value });
      if (found.length >= LIMITS.maxMentions) break;
    }
    return found;
  }

  function truncate(text, limit) {
    const value = String(text || "");
    if (value.length <= limit) return { text: value, truncated: false };
    const cut = value.slice(0, limit);
    const newline = cut.lastIndexOf("\n");
    return { text: newline > limit * 0.6 ? cut.slice(0, newline + 1) : cut, truncated: true };
  }

  /**
   * Context cards of resolved mentions ([{kind, label, text}]) within the caps: each block at most blockChars,
   * all together at most totalChars (later blocks are cut or dropped).
   */
  function contextCards(resolved, limits = LIMITS) {
    const cards = [];
    let left = limits.totalChars;
    for (const block of resolved || []) {
      if (!block || !String(block.text || "").trim() || cards.length >= limits.maxMentions || left < 200) continue;
      const { text, truncated } = truncate(block.text, Math.min(limits.blockChars, left));
      left -= text.length;
      const card = { kind: "context", mention: block.kind, label: String(block.label || "").slice(0, 120), text };
      if (truncated) card.truncated = true;
      cards.push(card);
    }
    return cards;
  }

  /** "path:line [severity] message (source)" lines, errors first. */
  function formatProblems(problems, limit = LIMITS.problems) {
    const order = { error: 0, warning: 1, info: 2, hint: 3 };
    const sorted = [...(problems || [])].sort((a, b) => (order[a.severity] ?? 4) - (order[b.severity] ?? 4));
    const lines = sorted.slice(0, limit).map((p) => `${p.file}:${p.line} [${p.severity}] ${String(p.message || "").split("\n")[0]}${p.source ? ` (${p.source})` : ""}`);
    if (sorted.length > limit) lines.push(`… ${sorted.length - limit} more`);
    return lines.join("\n");
  }

  /** Listing of a folder: relative paths, sorted, capped. */
  function formatFolder(paths, limit = LIMITS.folderEntries) {
    const sorted = [...new Set(paths || [])].sort();
    const lines = sorted.slice(0, limit);
    if (sorted.length > limit) lines.push(`… ${sorted.length - limit} more files`);
    return lines.join("\n");
  }

  /** Terminal output without ANSI escapes and carriage-return redraws, the LAST `limit` characters. */
  function cleanTerminal(text, limit = LIMITS.terminalChars) {
    const clean = String(text || "")
      .replace(/\u001b\][^\u0007\u001b]*(\u0007|\u001b\\)/g, "")      // OSC (shell integration marks, titles)
      .replace(/\u001b\[[0-9;?]*[ -/]*[@-~]/g, "")                   // CSI (colors, cursor)
      .replace(/\r(?!\n)/g, "\n")
      .replace(/\r\n/g, "\n");
    return clean.length > limit ? clean.slice(clean.length - limit) : clean;
  }

  /** Rank of a path for a typed query (lower is better; -1 = no match). */
  function pathRank(path, query) {
    const value = String(path).toLowerCase();
    const wanted = String(query || "").toLowerCase();
    if (!wanted) return value.split("/").length;
    const base = value.split("/").pop();
    if (base.startsWith(wanted)) return 0;
    if (base.includes(wanted)) return 1;
    if (value.includes(wanted)) return 2;
    return -1;
  }

  function rankPaths(paths, query, limit = 30) {
    return [...paths]
      .map((path) => ({ path, rank: pathRank(path, query) }))
      .filter((entry) => entry.rank >= 0)
      .sort((a, b) => a.rank - b.rank || a.path.length - b.path.length || a.path.localeCompare(b.path))
      .slice(0, limit)
      .map((entry) => entry.path);
  }

  return { KINDS, ARGUMENT_KINDS, PLAIN_KINDS, LIMITS, mentionAt, kindSuggestions, formatMention, parseMentions,
    contextCards, formatProblems, formatFolder, cleanTerminal, rankPaths, truncate };
}));
