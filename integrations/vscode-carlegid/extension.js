/**
 * VS Code extension for CarlEgid (plain JavaScript, no build step, no dependencies).
 *
 *  - Chat panel (webview): streaming answers with the live activity line, plan cards (approve / edit / discard),
 *    verification and delivery cards, permission requests decided in VS Code, model / effort / verification /
 *    plan-first selectors per task, Stop.                                            src/chat_panel.js
 *  - Review of CarlEgid's file changes: diff editor, per-hunk Accept / Reject (CodeLens and the "Changes" view),
 *    Accept all / Reject all, Undo the whole turn.                                    src/review.js
 *  - Code actions: "Ask CarlEgid to fix this" on diagnostics; Explain / Refactor / Write tests / Find bugs on a
 *    selection.                                                                       src/code_actions.js
 *  - Problems found by the verification in the Problems panel ("CarlEgid").           src/problems.js
 *  - "Review my diff": the uncommitted changes reviewed on demand, findings as problems. src/review_diff.js
 *  - "Review a branch or pull request" / "Security review of my changes": several reviewers, ranked findings with
 *    "Apply the fix" (a normal chat request). src/review_panel.js
 *  - Test evidence in the Testing view, "Run with CarlEgid".                          src/testing.js
 *  - Plan / todo / requirements view, status bar with phase, tokens and context gauge. src/plan_view.js, src/status.js
 *  - Editor context shared with the engine (active file, selection, errors).          src/editor_context.js
 *  - Inline tab completion (fill-in-the-middle, small model chosen by the engine).    src/inline_completion.js
 *  - Jump to the next edit after a signature change (off by default).                 src/next_edit.js
 *  - `@` mentions in the chat input (@file, @folder, @symbol, @problems, @terminal, @git-diff).  src/mentions.js
 *  - Live diffs in the editor while CarlEgid writes (before the review takes over).  src/live_diff.js
 *  - Plan -> act: "Plan first" per chat, plan cards to approve, "Toggle plan mode".   src/chat_panel.js
 *  - Several chats open at once: the panel's chat is listed by the others, "/chats" / "Open chats" opens one or
 *    sends it a message.                                                              src/chat_links.js
 *  - "/add-dir" (the chat's extra folders) and "/worktree" (start / merge / discard).  src/chat_workspace.js
 *  - CarlEgid's face in the chat opens his companion window (animated photograph, his voice reads his answers
 *    while it is open).                                                                 src/companion.js
 *  - A panel that opens asks the engine to load the next turn's model in advance (the engine decides:
 *    residency.prewarm_on_open, off by default).                                      src/prewarm.js
 *
 * Talks only to the configured engine address. Works with older engines: the new features are detected with
 * GET /api/editor/capabilities and fall back to what the engine offers.
 * Installation: scripts/install/install_vscode_extension.sh (then "Developer: Reload Window").
 */

"use strict";

const vscode = require("vscode");
const { CarlEgidApp } = require("./src/app");
const { StatusBar } = require("./src/status");
const { WebActivity } = require("./src/web_activity");
const { ChatPanel } = require("./src/chat_panel");
const { ReviewController } = require("./src/review");
const { ProblemsController } = require("./src/problems");
const { TestingController } = require("./src/testing");
const { PlanView } = require("./src/plan_view");
const { openRunPage } = require("./src/run_page");
const { openProjectView } = require("./src/project_view");
const { watchContext } = require("./src/editor_context");
const { InlineCompletion } = require("./src/inline_completion");
const { MentionResolver } = require("./src/mentions");
const { LiveDiffController } = require("./src/live_diff");
const codeActions = require("./src/code_actions");
const { reviewDiff } = require("./src/review_diff");
const { reviewBranch, securityReview } = require("./src/review_panel");
const { initProject } = require("./src/init_project");
const { reviveTabs } = require("./src/revived_tabs");
const { workspaceVerificationPrompt } = require("./lib/prompts");
const { CompanionRelay, openCompanion } = require("./src/companion");
const { CompanionAsks } = require("./src/companion_asks");

let app = null;

async function openFile(path, line) {
  if (!path) return;
  let uri = vscode.Uri.file(path);
  if (!/^([a-zA-Z]:[\\/]|\/)/.test(path)) {
    const root = app.workspaceFolder();
    if (root) uri = vscode.Uri.joinPath(vscode.Uri.file(root), path);
  }
  const document = await vscode.workspace.openTextDocument(uri);
  const position = new vscode.Position(Math.max(0, (line || 1) - 1), 0);
  await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position), preview: true,
    viewColumn: vscode.ViewColumn.One });
}

function activate(context) {
  app = new CarlEgidApp(context);
  app.companionRelay = new CompanionRelay(app);     // his answers to his companion window while it is open
  const t = app.t;
  const status = new StatusBar(app);
  const web = new WebActivity(app);                 // WEB: grey, green while CarlEgid uses the Internet
  const review = new ReviewController(app, status);
  const problems = new ProblemsController(app);
  const plan = new PlanView(app);
  const mentions = new MentionResolver(app);
  const liveDiff = new LiveDiffController(app, review);
  const inline = new InlineCompletion(app);
  // The card buttons (delivery / verification) of the chat panel and of the Run page
  const cardHooks = {
    openFile,
    openDiff: (path) => review.openDiff(path),
    openReview: () => vscode.commands.executeCommand("carlegid.review.focus"),
    undoTurn: (checkpoint) => review.undoTurn(checkpoint),
  };
  const runPage = () => openRunPage(app, cardHooks);
  const panel = new ChatPanel(app, { mentions, ...cardHooks, openRun: runPage });
  const testing = new TestingController(app, () => panel.show(true));

  // More chat panels in this window, each with its own chat (app.separateSession); the first panel stays the
  // workspace's chat, the one the commands and the code actions talk to
  const separatePanels = new Set();
  const openSeparatePanel = (revived = null) => {
    const extra = new ChatPanel(app.separateSession(), { mentions, ...cardHooks, openRun: runPage });
    separatePanels.add(extra);
    const shown = extra.show(false, revived);
    shown.title = `CarlEgid ${separatePanels.size + 1}`;
    shown.onDidDispose(() => {
      separatePanels.delete(extra);
      extra.dispose();
    });
    return extra;
  };
  context.subscriptions.push({ dispose: () => [...separatePanels].forEach((extra) => extra.dispose()) });
  context.subscriptions.push(...reviveTabs({ panel, openSeparatePanel }));

  /** A request from a command or a code action: shown in the panel, which opens beside the editor. */
  const sendRequest = async (text, extra = {}) => {
    panel.show(true);
    return app.send(text, extra);
  };

  // What he says in CarlEgid's companion window: a message of the workspace's chat (its answer read aloud there)
  const companionAsks = new CompanionAsks(app, (text) => sendRequest(text));
  context.subscriptions.push({ dispose: () => companionAsks.stop() });

  context.subscriptions.push(
    status, web, review, problems, plan, panel, testing, mentions, liveDiff, inline,
    ...watchContext(app, status),
    ...codeActions.register(app, sendRequest),
    vscode.commands.registerCommand("carlegid.openChat", () => panel.show(false)),
    // The CarlEgid button, as Claude Code's: the workspace's chat when no chat panel is open, else one more chat
    vscode.commands.registerCommand("carlegid.newChatPanel", () => (panel.panel ? openSeparatePanel() : panel.show(false))),
    vscode.commands.registerCommand("carlegid.openChats", () => panel.commands.run("chats")),
    vscode.commands.registerCommand("carlegid.ask", async () => {
      const question = await vscode.window.showInputBox({
        prompt: t("Ask CarlEgid (it sees the open project, the active file, the selection and the errors)"),
        placeHolder: t("e.g. fix the error in this function and add a test"),
      });
      if (question) await sendRequest(question);
    }),
    vscode.commands.registerCommand("carlegid.stop", () => app.stop()),
    vscode.commands.registerCommand("carlegid.signIn", async () => {
      if (await app.signIn()) vscode.commands.executeCommand("carlegid.refresh");
    }),
    vscode.commands.registerCommand("carlegid.signOut", async () => {
      await app.signOut();
      vscode.window.showInformationMessage(app.t("Signed out of CarlEgid"));
    }),
    vscode.commands.registerCommand("carlegid.newChat", async () => {
      if (app.busy) {
        vscode.window.showWarningMessage(t("Wait for CarlEgid to finish answering"));
        return;
      }
      await app.setConversation(null);
      vscode.window.showInformationMessage(t("CarlEgid: the next question opens a new chat"));
    }),
    vscode.commands.registerCommand("carlegid.openInBrowser", () => {
      const id = app.conversationId;
      return app.openInterface(id ? `/c/${id}` : "");
    }),
    vscode.commands.registerCommand("carlegid.openCompanion", () => openCompanion(app, { asks: companionAsks })),
    vscode.commands.registerCommand("carlegid.verifyWorkspace", () =>
      sendRequest(workspaceVerificationPrompt(app.workspaceFolder()), { verification: "thorough", planMode: false })),
    vscode.commands.registerCommand("carlegid.reviewDiff", () => reviewDiff(app, problems)),
    vscode.commands.registerCommand("carlegid.reviewBranch", () => reviewBranch(app, problems, sendRequest)),
    vscode.commands.registerCommand("carlegid.securityReview", () => securityReview(app, problems, sendRequest)),
    vscode.commands.registerCommand("carlegid.initProject", () => initProject(app)),
    vscode.commands.registerCommand("carlegid.openRunPage", runPage),
    vscode.commands.registerCommand("carlegid.openProject",
      (id) => openProjectView(app, typeof id === "string" ? id : "")),
    vscode.commands.registerCommand("carlegid.toggleCompletion", () => inline.toggle()),
    vscode.commands.registerCommand("carlegid.liveDiff.open", (target) => liveDiff.openLiveDiff(target)),
    vscode.commands.registerCommand("carlegid.togglePlanMode", async () => {
      const options = await app.setPlanMode(!app.options().planMode);
      vscode.window.showInformationMessage(options.planMode
        ? t("CarlEgid plan mode: the next answer is a plan to approve before anything changes")
        : t("CarlEgid act mode: the next request is carried out directly"));
    }),
    vscode.commands.registerCommand("carlegid.clearProblems", () => problems.clear()),
    vscode.commands.registerCommand("carlegid.refresh", async () => {
      app.client.resetCapabilities();
      app.offerSignIn().catch(() => {});              // an expired session found and cleared
      app.checkVersion().catch(() => {});
      await Promise.all([review.refresh(), problems.refresh(), testing.refresh(), plan.refresh()]);
    }),
    vscode.commands.registerCommand("carlegid.review.refresh", () => review.refresh()),
    vscode.commands.registerCommand("carlegid.review.openDiff", (target, hunkId) => review.openDiff(target, hunkId)),
    vscode.commands.registerCommand("carlegid.review.acceptHunk", (target, hunkId, options) => review.acceptHunk(target, hunkId, options)),
    vscode.commands.registerCommand("carlegid.review.rejectHunk", (target, hunkId) => review.rejectHunk(target, hunkId)),
    vscode.commands.registerCommand("carlegid.review.acceptFile", (target) => review.acceptFile(target)),
    vscode.commands.registerCommand("carlegid.review.rejectFile", (target) => review.rejectFile(target)),
    vscode.commands.registerCommand("carlegid.review.acceptAll", () => review.acceptAll()),
    vscode.commands.registerCommand("carlegid.review.rejectAll", () => review.rejectAll()),
    vscode.commands.registerCommand("carlegid.review.undoTurn", (target) => review.undoTurn(target)),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (["allowApproveEverything", "playfulWords"].some((name) => event.affectsConfiguration(`carlegid.${name}`))) app.emit("options", app.options());
      if (["engineUrl", "interfaceUrl", "caFile"].some((name) => event.affectsConfiguration(`carlegid.${name}`))) {
        app.locator.forget();                         // detected again with the new address / authority
        app.client.resetCapabilities();
        vscode.commands.executeCommand("carlegid.refresh");
      }
    }),
  );
  // First load (the engine may still be starting: every part retries at the end of the next turn)
  app.offerSignIn().catch(() => {});                // signed out with no chat visible: sign-in offered, never forced
  app.checkVersion().catch(() => {});               // the engine's version shown; an older extension says so
  review.refresh();
  problems.refresh();
  testing.refresh();
  plan.refresh();
  return { app };
}

function deactivate() {
  if (app && app.busy) app.turn.controller.abort();
}

module.exports = { activate, deactivate };
