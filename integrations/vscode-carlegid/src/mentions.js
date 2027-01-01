/**
 * `@` mentions of the chat panel, the VS Code part: suggestions while typing (files, folders, workspace symbols)
 * and the resolution of the mentions of a message into context blocks (lib/mentions.js caps them):
 *
 *   @file:path      text of the file (the unsaved text when it is open in an editor)
 *   @folder:path    list of the files of the folder
 *   @symbol:name    code of the symbol (workspace symbol provider -> range of the document symbol)
 *   @problems       errors and warnings of the workspace (Problems panel)
 *   @terminal       output of the latest command run in a terminal with shell integration (VS Code 1.93+);
 *                   otherwise the text selected in the active terminal
 *   @git-diff       uncommitted changes (built-in Git extension, or `git diff HEAD` in the workspace folder)
 *   @agent:name     not a block: the engine gives the message to that custom agent, or offers it to that domain agent
 *                   alone (suggestions from /api/agents: the custom agents, then the domain agents)
 *
 * Everything stays on this computer until the message is sent; the blocks go to the engine only as "context" cards
 * of the user message.
 */

"use strict";

const path = require("path");
const { execFile } = require("child_process");
const vscode = require("vscode");
const M = require("../lib/mentions");

const FILE_LIST_TTL_MS = 10_000;
const MAX_LISTED_FILES = 5000;
const EXCLUDE = "**/{node_modules,.git,__pycache__,.venv,venv,dist,build,.mypy_cache,.pytest_cache}/**";
const SEVERITIES = ["error", "warning", "info", "hint"];
const GIT_TIMEOUT_MS = 8000;

class MentionResolver {
  constructor(app) {
    this.app = app;
    this.files = null;               // {at, paths: [relative]}
    this.lastTerminal = null;        // {command, output}
    this.disposables = [];
    // Output of the commands run in terminals with shell integration (proposed API until 1.93: guarded)
    if (typeof vscode.window.onDidStartTerminalShellExecution === "function") {
      this.disposables.push(vscode.window.onDidStartTerminalShellExecution((event) => this.capture(event)));
    }
  }

  async capture(event) {
    const execution = event && event.execution;
    if (!execution || typeof execution.read !== "function") return;
    const record = { command: (execution.commandLine && execution.commandLine.value) || "", output: "" };
    this.lastTerminal = record;
    try {
      for await (const data of execution.read()) {
        record.output = M.cleanTerminal(record.output + data, M.LIMITS.terminalChars * 2);
      }
    } catch (_) { /* terminal closed */ }
  }

  root() {
    return this.app.workspaceFolder();
  }

  absolute(relative) {
    const root = this.root();
    if (path.isAbsolute(relative) || !root) return relative;
    return path.join(root, relative);
  }

  async listFiles() {
    if (this.files && Date.now() - this.files.at < FILE_LIST_TTL_MS) return this.files.paths;
    let paths = [];
    try {
      const uris = await vscode.workspace.findFiles("**/*", EXCLUDE, MAX_LISTED_FILES);
      paths = (uris || []).map((uri) => vscode.workspace.asRelativePath(uri, false).replace(/\\/g, "/"));
    } catch (_) { /* no workspace */ }
    this.files = { at: Date.now(), paths };
    return paths;
  }

  // ------------------------------------------------------------------ suggestions
  /** Items of the completion list for a kind and the typed text: [{label, detail, insert}]. */
  async suggest(kind, query) {
    if (kind === "file") {
      return M.rankPaths(await this.listFiles(), query, 30)
        .map((p) => ({ label: path.posix.basename(p), detail: p, insert: M.formatMention("file", p) }));
    }
    if (kind === "folder") {
      const folders = new Set();
      for (const file of await this.listFiles()) {
        let dir = path.posix.dirname(file);
        while (dir && dir !== ".") { folders.add(dir); dir = path.posix.dirname(dir); }
      }
      return M.rankPaths(folders, query, 30).map((p) => ({ label: `${path.posix.basename(p)}/`, detail: p, insert: M.formatMention("folder", p) }));
    }
    if (kind === "symbol") {
      if (!String(query || "").trim()) return [];
      let symbols = [];
      try {
        symbols = await vscode.commands.executeCommand("vscode.executeWorkspaceSymbolProvider", String(query)) || [];
      } catch (_) { /* no provider */ }
      return symbols.slice(0, 30).map((s) => ({
        label: s.name, insert: M.formatMention("symbol", s.name),
        detail: `${s.containerName ? `${s.containerName} · ` : ""}${s.location ? vscode.workspace.asRelativePath(s.location.uri) : ""}`,
      }));
    }
    if (kind === "agent") return this.suggestAgents(query);
    return [];
  }

  /**
   * The custom agents of the engine (assistants, agent files of the chat's project and of the home folder), then
   * CarlEgid's domain agents this user may use (`domain_agents`: disabled and not opened ones are left out by the
   * engine); a custom agent with the same name wins.
   */
  async suggestAgents(query) {
    let agents = [];
    let domain = [];
    try {
      const id = this.app.conversationId;
      const data = await this.app.client.request(`/api/agents${id ? `?conversation_id=${encodeURIComponent(id)}` : ""}`);
      agents = (data && data.agents) || [];
      domain = (data && data.domain_agents) || [];
    } catch (_) { /* older engine without custom agents */ }
    const wanted = String(query || "").toLowerCase();
    const named = (agent) => agent && typeof agent.name === "string" && agent.name.toLowerCase().includes(wanted);
    const taken = new Set(agents.map((agent) => agent && agent.name));
    const kind = typeof this.app.t === "function" ? this.app.t("Domain agent") : "Domain agent";
    return [
      ...agents.filter(named).map((agent) => ({
        label: agent.name, detail: agent.description || agent.label || "", insert: M.formatMention("agent", agent.name) })),
      ...domain.filter((agent) => named(agent) && !taken.has(agent.name)).map((agent) => ({
        label: agent.name, insert: M.formatMention("agent", agent.name),
        detail: [kind, [agent.label, agent.description].filter(Boolean).join(": ")].filter(Boolean).join(" · ") })),
    ].slice(0, 30);
  }

  // ------------------------------------------------------------------ resolution
  /** Context cards for the mentions of a message (unresolvable mentions are reported in `missing`). */
  async resolve(text) {
    const resolved = [];
    const missing = [];
    for (const mention of M.parseMentions(text)) {
      let block = null;
      try {
        block = await this.resolveOne(mention);
      } catch (_) {
        block = null;
      }
      if (block && String(block.text || "").trim()) resolved.push(block);
      else missing.push(M.formatMention(mention.kind, mention.value));
    }
    return { cards: M.contextCards(resolved), missing };
  }

  async resolveOne({ kind, value }) {
    switch (kind) {
      case "file": return this.file(value);
      case "folder": return this.folder(value);
      case "symbol": return this.symbol(value);
      case "problems": return { kind, label: "", text: this.problems() };
      case "terminal": return this.terminal();
      case "git-diff": return { kind, label: "", text: await this.gitDiff() };
      default: return null;
    }
  }

  async file(relative) {
    const uri = vscode.Uri.file(this.absolute(relative));
    const open = (vscode.workspace.textDocuments || []).find((d) => d.uri.scheme === "file" && path.resolve(d.uri.fsPath) === path.resolve(uri.fsPath));
    let text;
    if (open) text = open.getText();
    else {
      const bytes = await vscode.workspace.fs.readFile(uri);
      if (bytes.length > 2_000_000 || bytes.includes(0)) return null;          // huge or binary
      text = Buffer.from(bytes).toString("utf8");
    }
    return { kind: "file", label: relative, text };
  }

  async folder(relative) {
    const prefix = String(relative).replace(/\\/g, "/").replace(/\/+$/, "").replace(/^\.(\/|$)/, "");
    const all = await this.listFiles();
    // "@folder:." (or "./"): the whole workspace
    const files = prefix ? all.filter((p) => p.startsWith(`${prefix}/`)).map((p) => p.slice(prefix.length + 1)) : all;
    return files.length ? { kind: "folder", label: `${prefix || "."}/`, text: M.formatFolder(files) } : null;
  }

  async symbol(name) {
    const symbols = await vscode.commands.executeCommand("vscode.executeWorkspaceSymbolProvider", name) || [];
    const symbol = symbols.find((s) => s.name === name) || symbols[0];
    if (!symbol || !symbol.location) return null;
    const document = await vscode.workspace.openTextDocument(symbol.location.uri);
    let range = symbol.location.range;
    try {
      const outline = await vscode.commands.executeCommand("vscode.executeDocumentSymbolProvider", document.uri) || [];
      const full = findSymbolRange(outline, symbol.name, range.start);
      if (full) range = full;
    } catch (_) { /* no outline: the location range */ }
    const start = range.start.line;
    const end = Math.min(range.end.line, start + M.LIMITS.symbolLines - 1, document.lineCount - 1);
    const text = document.getText(new vscode.Range(start, 0, end, document.lineAt(end).text.length));
    const where = `${vscode.workspace.asRelativePath(document.uri)}:${start + 1}`;
    return { kind: "symbol", label: `${symbol.name} (${where})`, text };
  }

  problems() {
    const problems = [];
    for (const [uri, diagnostics] of vscode.languages.getDiagnostics()) {
      for (const d of diagnostics) {
        problems.push({ file: vscode.workspace.asRelativePath(uri), line: d.range.start.line + 1,
          severity: SEVERITIES[d.severity] || "info", message: d.message, source: d.source || "" });
      }
    }
    return M.formatProblems(problems);
  }

  async terminal() {
    if (this.lastTerminal && this.lastTerminal.output.trim()) {
      const { command, output } = this.lastTerminal;
      return { kind: "terminal", label: command.slice(0, 100), text: `${command ? `$ ${command}\n` : ""}${M.cleanTerminal(output)}` };
    }
    // No shell integration: the text selected in the active terminal (the clipboard is restored afterwards)
    if (!vscode.window.activeTerminal) return null;
    const saved = await vscode.env.clipboard.readText();
    try {
      await vscode.commands.executeCommand("workbench.action.terminal.copySelection");
      const selection = await vscode.env.clipboard.readText();
      return selection && selection !== saved ? { kind: "terminal", label: "selection", text: M.cleanTerminal(selection) } : null;
    } finally {
      await vscode.env.clipboard.writeText(saved);
    }
  }

  async gitDiff() {
    const root = this.root();
    try {
      const extension = vscode.extensions.getExtension("vscode.git");
      const api = extension && extension.isActive && extension.exports && extension.exports.getAPI(1);
      const repository = api && ((root && api.getRepository && api.getRepository(vscode.Uri.file(root))) || api.repositories[0]);
      if (repository && typeof repository.diff === "function") {
        const staged = await repository.diff(true);
        const unstaged = await repository.diff(false);
        const text = [staged, unstaged].filter((part) => part && part.trim()).join("\n");
        if (text) return text;
      }
    } catch (_) { /* fall back to the git command */ }
    if (!root) return "";
    return new Promise((resolve) => {
      execFile("git", ["diff", "HEAD", "--no-color", "--no-ext-diff"], { cwd: root, timeout: GIT_TIMEOUT_MS, maxBuffer: 4 * 1024 * 1024 },
        (error, stdout) => resolve(error ? "" : String(stdout || "")));
    });
  }

  dispose() {
    for (const disposable of this.disposables) disposable.dispose();
  }
}

/** Full range of a document symbol with this name containing the position (DocumentSymbol tree). */
function findSymbolRange(symbols, name, position) {
  for (const symbol of symbols || []) {
    const range = symbol.range || (symbol.location && symbol.location.range);
    if (range && symbol.name === name && range.start.line <= position.line && range.end.line >= position.line) return range;
    const inner = findSymbolRange(symbol.children, name, position);
    if (inner) return inner;
  }
  return null;
}

module.exports = { MentionResolver, findSymbolRange };
