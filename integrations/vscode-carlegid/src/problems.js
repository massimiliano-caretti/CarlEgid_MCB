/**
 * Problems found by CarlEgid's verification (static checks, security gate, findings with file:line, surviving
 * mutants, uncovered changed lines) in VS Code's Problems panel, as the diagnostic collection "CarlEgid".
 * Replaced at the end of every turn (and when the chat changes); "CarlEgid: Clear problems" empties it.
 *
 * Source: GET /api/editor/diagnostics/{chat}; with an older engine the verification card of the chat
 * (lib/feeds.js diagnosticsFromCard).
 */

"use strict";

const vscode = require("vscode");
const feeds = require("../lib/feeds");

class ProblemsController {
  constructor(app) {
    this.app = app;
    this.collection = vscode.languages.createDiagnosticCollection("CarlEgid");
    this.refreshSeq = 0;             // only the latest refresh applies its answer
    this.subscriptions = [
      app.on("turnEnd", () => this.refresh()),
      app.on("conversation", () => this.refresh()),
    ];
  }

  async feed() {
    const conversationId = this.app.conversationId;
    if (!conversationId) return { diagnostics: [] };
    if (await this.app.client.has("diagnostics")) {
      return this.app.client.request(`/api/editor/diagnostics/${conversationId}`);
    }
    const conversation = await this.app.client.request(`/api/conversations/${conversationId}`);
    const { card } = feeds.latestVerification((conversation && conversation.messages) || []);
    return { diagnostics: feeds.diagnosticsFromCard(card, (conversation && conversation.code_folder) || this.app.workspaceFolder()) };
  }

  async refresh() {
    const conversationId = this.app.conversationId;
    const seq = ++this.refreshSeq;
    let data;
    try {
      data = await this.feed();
    } catch (_) {
      return;                                         // engine not reachable: keep what is shown
    }
    // Another chat or a newer refresh meanwhile: its own answer is the one to show
    if (seq !== this.refreshSeq || this.app.conversationId !== conversationId) return;
    this.show((data && data.diagnostics) || []);
    this.app.emit("refreshed", { kind: "problems" });
  }

  /** Replaces the CarlEgid problems with these rows ({file, line, message, severity, source, code}). */
  show(diagnostics) {
    this.collection.clear();
    for (const [file, rows] of feeds.groupByFile(diagnostics || [])) {
      const uri = vscode.Uri.file(file);
      this.collection.set(uri, rows.map((row) => {
        const line = Math.max(0, (row.line || 1) - 1);
        const diagnostic = new vscode.Diagnostic(new vscode.Range(line, 0, line, Number.MAX_SAFE_INTEGER),
          row.message, feeds.severityIndex(row.severity));
        diagnostic.source = row.source || "CarlEgid";
        if (row.code) diagnostic.code = row.code;
        return diagnostic;
      }));
    }
  }

  clear() {
    this.collection.clear();
  }

  dispose() {
    for (const subscription of this.subscriptions) subscription.dispose();
    this.collection.dispose();
  }
}

module.exports = { ProblemsController };
