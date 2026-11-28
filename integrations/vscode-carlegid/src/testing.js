/**
 * CarlEgid's evidence of test runs in VS Code's Testing view (read-only results).
 *
 * The tests CarlEgid ran in the latest turn (GET /api/editor/evidence/{chat}: per-test results of every run,
 * merged into one status per test, with the flags of the verification: regression, pre-existing failure,
 * red/green proof, flaky) appear as a tree file -> tests, with their last result.
 * "Run with CarlEgid" asks CarlEgid to run the selected tests (a chat turn with run_tests: the permissions are
 * asked as usual) and shows the results it recorded. VS Code never runs the tests itself.
 */

"use strict";

const vscode = require("vscode");
const feeds = require("../lib/feeds");
const { runTestsPrompt } = require("../lib/prompts");

const FLAG_TEXTS = {
  regression: "regression (passed before this turn)",
  pre_existing: "already failing before this turn",
  proven: "red/green proven: fails without the change",
  ineffective: "does not fail without the change",
  flaky: "flaky",
};

class TestingController {
  constructor(app, openPanel) {
    this.app = app;
    this.openPanel = openPanel;
    this.controller = vscode.tests.createTestController("carlegid", "CarlEgid");
    this.controller.refreshHandler = () => this.refresh();
    this.controller.createRunProfile(app.t("Run with CarlEgid"), vscode.TestRunProfileKind.Run,
      (request, token) => this.runWithCarlEgid(request, token), true);
    this.evidence = null;
    this.results = new Map();        // test item id -> {testId, status, flags, message}
    this.refreshSeq = 0;             // only the latest refresh applies its answer
    this.subscriptions = [
      app.on("turnEnd", () => this.refresh()),
      app.on("conversation", () => this.refresh()),
    ];
  }

  async feed() {
    const conversationId = this.app.conversationId;
    if (!conversationId) return null;
    if (await this.app.client.has("evidence")) return this.app.client.request(`/api/editor/evidence/${conversationId}`);
    const conversation = await this.app.client.request(`/api/conversations/${conversationId}`);
    const { card } = feeds.latestVerification((conversation && conversation.messages) || []);
    return card ? feeds.evidenceFromCard(card, conversation.code_folder || this.app.workspaceFolder()) : null;
  }

  async refresh() {
    const conversationId = this.app.conversationId;
    const seq = ++this.refreshSeq;
    let evidence;
    try {
      evidence = await this.feed();
    } catch (_) {
      return;
    }
    // Another chat or a newer refresh meanwhile: its own answer is the one to show
    if (seq !== this.refreshSeq || this.app.conversationId !== conversationId) return;
    this.evidence = evidence;
    this.build();
    this.publish();
    this.app.emit("refreshed", { kind: "tests" });
  }

  build() {
    const t = this.app.t;
    const items = [];
    this.results.clear();
    for (const group of feeds.testTree(this.evidence, t("Other tests"))) {
      const uri = group.path ? vscode.Uri.file(group.path) : undefined;
      const parent = this.controller.createTestItem(group.id, group.label, uri);
      parent.canResolveChildren = false;
      for (const test of group.children) {
        const item = this.controller.createTestItem(test.id, test.label, uri);
        item.description = test.flags.map((flag) => t(FLAG_TEXTS[flag] || flag)).join(", ");
        this.results.set(item.id, test);
        parent.children.add(item);
      }
      items.push(parent);
    }
    this.controller.items.replace(items);
  }

  /** The recorded results as a (non-persisted) test run: what CarlEgid observed, nothing re-run here. */
  publish(run) {
    const items = [];
    this.controller.items.forEach((parent) => parent.children.forEach((item) => items.push(item)));
    if (!items.length) return;
    const owned = !run;
    const target = run || this.controller.createTestRun(new vscode.TestRunRequest(), this.app.t("CarlEgid evidence"), false);
    for (const item of items) {
      const result = this.results.get(item.id) || {};
      const message = [result.message, item.description].filter(Boolean).join(" — ");
      if (result.status === "passed") target.passed(item);
      else if (result.status === "skipped") target.skipped(item);
      else if (result.status === "errored") target.errored(item, new vscode.TestMessage(message || this.app.t("Error")));
      else target.failed(item, new vscode.TestMessage(message || this.app.t("Failed in CarlEgid's run")));
    }
    if (owned) target.end();
  }

  /** "Run with CarlEgid": a chat turn that runs the selected tests (or all), then the results it recorded. */
  async runWithCarlEgid(request, token) {
    const ids = [];
    const collect = (item) => {
      const result = this.results.get(item.id);
      if (result) ids.push(result.testId);
      else item.children.forEach(collect);
    };
    (request.include || []).forEach(collect);
    const run = this.controller.createTestRun(request, this.app.t("Run with CarlEgid"), false);
    this.controller.items.forEach((parent) => parent.children.forEach((item) => {
      const result = this.results.get(item.id);
      if (!ids.length || (result && ids.includes(result.testId))) run.enqueued(item);
    }));
    // During a running turn the request is queued as a new turn (never an interjection); a cancellation stops only
    // this run's own turn, or drops it while it waits
    let started = !this.app.busy;
    const cancellation = token.onCancellationRequested(() => { if (started) this.app.stop(); });
    try {
      this.openPanel();
      await this.app.send(runTestsPrompt(ids), { queue: true, cancelled: () => token.isCancellationRequested,
        onStart: () => { started = true; } });
      this.refreshSeq += 1;                                    // an older refresh still running must not overwrite this
      try {
        this.evidence = await this.feed();
      } catch (_) { /* keep the previous evidence */ }
      this.build();
      this.publish(run);
    } finally {
      // Always closed: a failed send must not leave the run spinning in the Testing view
      if (cancellation && typeof cancellation.dispose === "function") cancellation.dispose();
      run.end();
    }
  }

  dispose() {
    for (const subscription of this.subscriptions) subscription.dispose();
    this.controller.dispose();
  }
}

module.exports = { TestingController };
