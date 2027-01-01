// @ts-check
/**
 * Shared terminal of the chat (a tab of the right panel, "/terminal"): the chat's shell_session terminal and its
 * background processes, live (GET /api/chat/{id}/terminal/stream, engine/agents/runs/user_terminal.py).
 *
 *   - one tab per terminal: "Shell" (what the agent and you ran in the persistent shell) and every background process
 *     (a development server, a watcher) with its state; Stop for a running one
 *   - the output keeps its ANSI colours as text spans (utils/ansi_text.js: never HTML), bounded to MAX_RUNS spans per
 *     terminal; "N bytes not shown" when the engine skipped the start of a long log
 *   - a local address a process printed (http://localhost:5173/) gets a "Preview" button: the preview pane opens it
 *   - you can type a command: it runs in the chat's shell through the same permission path as the agent's
 *     shell_session (its dialogs appear here), and the agent is told at its next step what you ran
 *
 * Owner only: the engine refuses these routes to users connected from the network.
 */

import { t, tEngine } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { AnsiParser, localUrls } from "../utils/ansi_text.js";
import { PermissionDialog } from "./permission_dialog.js";

const SHELL = "shell";
const MAX_RUNS = 4000;                    // spans kept per terminal (the engine keeps the long history on disk)
const RECONNECT_MS = 2000;
const NEAR_BOTTOM_PX = 40;

/**
 * @typedef {{name: string, source: string, command: string, running: boolean, exit_code: number | null,
 *   urls: string[], task_id: string | null}} TerminalProcess
 * @typedef {{parser: AnsiParser, output: HTMLElement, runs: number, urls: Set<string>}} TerminalView
 */

export class TerminalPanel {
  /**
   * @param {{client: any, conversationId: string, onPreview: ((url: string) => void) | null, permissions?: any}} options
   */
  constructor({ client, conversationId, onPreview, permissions = null }) {
    this.client = client;
    this.conversationId = conversationId;
    this.onPreview = onPreview;
    this.permissions = permissions || new PermissionDialog(client);
    /** @type {Map<string, TerminalView>} */
    this.views = new Map();
    /** @type {TerminalProcess[]} */
    this.processes = [];
    this.shell = { open: false, cwd: "" };
    this.selected = SHELL;
    this.running = false;
    this.disposed = false;
    /** @type {AbortController | null} */
    this.abort = null;
    this.tabs = el("div.terminal-tabs", { role: "tablist" });
    this.actions = el("div.terminal-actions");
    this.screen = el("div.terminal-screen");
    this.input = /** @type {HTMLInputElement} */ (el("input.terminal-input", {
      placeholder: t("Type a command for the chat terminal"), spellcheck: false, "aria-label": t("Command"),
    }));
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); this.submit(); }
    });
    this.runButton = /** @type {HTMLButtonElement} */ (el("button.button.small.primary", { text: t("Run"), onclick: () => this.submit() }));
    this.message = el("div.terminal-message", { role: "status" });
    this.root = el("div.terminal-panel", {}, [
      this.tabs, this.actions, this.screen,
      el("div.terminal-prompt", {}, [el("span.terminal-sign", { text: "$" }), this.input, this.runButton]),
      this.message,
      el("p.muted.terminal-hint", { text: t("Your commands run in the chat's terminal with the same permissions as the agent's, and the agent sees them at its next step.") }),
    ]);
    this.view(SHELL);
    this.render();
  }

  // ------------------------------------------------------------ stream
  /** Opens the live stream (again after a broken connection, until dispose()). */
  start() {
    if (this.disposed || this.abort) return;
    const abort = new AbortController();
    this.abort = abort;
    this.client.terminalStream(this.conversationId, (event) => this.handle(event), abort.signal)
      .catch(() => {})
      .finally(() => {
        if (this.abort === abort) this.abort = null;
        if (!this.disposed && !abort.signal.aborted) setTimeout(() => this.start(), RECONNECT_MS);
      });
  }

  dispose() {
    this.disposed = true;
    this.abort?.abort();
    this.abort = null;
  }

  /** @param {any} event */
  handle(event) {
    if (event.type === "terminal_state") {
      this.shell = event.shell || this.shell;
      this.processes = event.processes || [];
      for (const process of this.processes) {
        const view = this.view(process.source);
        (process.urls || []).forEach((url) => view.urls.add(url));
      }
      this.render();
    } else if (event.type === "terminal_output") {
      this.append(event.source, event.data || "", event.missed || 0);
    }
  }

  /**
   * @param {string} source
   * @returns {TerminalView}
   */
  view(source) {
    let view = this.views.get(source);
    if (!view) {
      view = { parser: new AnsiParser(), output: el("pre.terminal-output", { "aria-live": "off" }), runs: 0, urls: new Set() };
      this.views.set(source, view);
    }
    return view;
  }

  /**
   * @param {string} source
   * @param {string} data
   * @param {number} missed
   */
  append(source, data, missed) {
    const view = this.view(source);
    const output = view.output;
    const stick = output.scrollHeight - output.scrollTop - output.clientHeight < NEAR_BOTTOM_PX;
    if (missed > 0) {
      output.append(el("span.terminal-missed", { text: t("… {count} bytes not shown …", { count: missed }) + "\n" }));
      view.runs += 1;
    }
    for (const run of view.parser.feed(data)) {
      output.append(run.classes ? el("span", { class: run.classes, text: run.text }) : el("span", { text: run.text }));
      view.runs += 1;
    }
    while (view.runs > MAX_RUNS && output.firstChild) {
      output.removeChild(output.firstChild);
      view.runs -= 1;
    }
    const before = view.urls.size;
    localUrls(data).forEach((url) => view.urls.add(url));
    if (view.urls.size !== before && source === this.selected) this.renderActions();
    if (stick) output.scrollTop = output.scrollHeight;
  }

  // ------------------------------------------------------------ actions
  async submit() {
    const command = this.input.value.trim();
    if (!command || this.running) return;
    this.running = true;
    this.runButton.disabled = true;
    this.message.textContent = "";
    this.select(SHELL);
    const asked = new Set();
    try {
      await this.client.terminalRun(this.conversationId, command, (event) => {
        if (event.type === "permission_request") {
          event.summary = tEngine(event.summary, event.summary_key, event.summary_params);
          event.warning = event.warning ? tEngine(event.warning, event.warning_key, event.warning_params) : "";
          asked.add(event.request_id);
          this.permissions.show(event);
        } else if (event.type === "permission_resolved") {
          asked.delete(event.request_id);
          this.permissions.dismiss(event.request_id);
        } else if (event.type === "terminal_result") {
          if (event.ran) this.input.value = "";
          else this.message.textContent = t("Not run: {reason}", { reason: String(event.output || "").slice(0, 300) });
        }
      });
    } catch (error) {
      this.message.textContent = t("Not run: {reason}", { reason: error.message });
    } finally {
      asked.forEach((id) => this.permissions.dismiss(id));
      this.running = false;
      this.runButton.disabled = false;
    }
  }

  /** @param {string} name */
  async stop(name) {
    try {
      await this.client.terminalStop(this.conversationId, name);
    } catch (error) {
      this.message.textContent = t("Not stopped: {reason}", { reason: error.message });
    }
  }

  /** @param {string} source */
  select(source) {
    this.selected = source;
    this.render();
  }

  // ------------------------------------------------------------ drawing
  render() {
    clear(this.tabs);
    const entries = [{ source: SHELL, label: t("Shell"), state: this.shell.open ? "running" : "idle" }]
      .concat(this.processes.map((process) => ({
        source: process.source, label: process.name,
        state: process.running ? "running" : (process.exit_code === 0 ? "exited" : "failed"),
      })));
    for (const entry of entries) {
      this.tabs.append(el(`button.terminal-tab.${entry.state}${entry.source === this.selected ? ".active" : ""}`, {
        role: "tab", "aria-selected": String(entry.source === this.selected), onclick: () => this.select(entry.source),
      }, [el("span.terminal-dot", { "aria-hidden": "true" }), entry.label]));
    }
    this.screen.replaceChildren(this.view(this.selected).output);
    this.renderActions();
  }

  renderActions() {
    clear(this.actions);
    const process = this.processes.find((item) => item.source === this.selected);
    if (process) {
      this.actions.append(el("code.terminal-command", { text: process.command }));
      this.actions.append(el("span.muted", {
        text: process.running ? t("running") : t("ended (code {code})", { code: process.exit_code ?? "?" }),
      }));
      if (process.running) this.actions.append(el("button.button.small", { text: t("Stop"), onclick: () => this.stop(process.name) }));
    } else if (this.shell.cwd) {
      this.actions.append(el("code.terminal-command", { text: this.shell.cwd }));
    }
    if (!this.onPreview) return;                            // no preview pane in this host
    for (const url of this.view(this.selected).urls) {
      this.actions.append(el("button.button.small.terminal-preview", {
        text: t("Preview {url}", { url }), title: t("Open this local address in the preview pane"), onclick: () => this.onPreview(url),
      }));
    }
  }
}
