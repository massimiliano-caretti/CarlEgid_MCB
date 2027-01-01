/**
 * "CarlEgid Plan" view: the current phase of the running turn, the latest plan (plan mode) with its steps and
 * status, the todo list and the requirements checklist of the turn with their statuses.
 * Fed live by the attachments of the running turn; otherwise read from the chat history.
 * Actions on the plan (approve / edit / discard) are in the chat panel; clicking an item opens the panel.
 */

"use strict";

const vscode = require("vscode");
const render = require("../lib/render");

const ICONS = { completed: "pass", met: "pass", in_progress: "loading~spin", pending: "circle-large-outline",
  unchecked: "circle-large-outline", unmet: "error", cancelled: "circle-slash" };
const PLAN_STATUS = { pending: "Waiting for your approval", approved: "Approved", discarded: "Discarded" };

class PlanView {
  constructor(app) {
    this.app = app;
    this.history = [];               // cards of the chat (plan, todos, requirements), latest last
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
    this.lastFire = 0;
    this.refreshSeq = 0;             // only the latest refresh applies its answer
    this.tree = vscode.window.createTreeView("carlegid.plan", { treeDataProvider: this });
    this.subscriptions = [
      app.on("event", (event) => {
        if (event.type === "attachment") this.fire();
        else if (event.type === "activity" && Date.now() - this.lastFire > 1000) this.fire();
      }),
      app.on("turnEnd", () => this.refresh()),
      app.on("conversation", () => this.refresh()),
      app.on("planUpdated", () => this.refresh()),
    ];
  }

  fire() {
    this.lastFire = Date.now();
    this.emitter.fire();
  }

  async refresh() {
    const id = this.app.conversationId;
    const seq = ++this.refreshSeq;
    const history = [];
    if (id) {
      try {
        const conversation = await this.app.client.request(`/api/conversations/${id}`);
        for (const message of (conversation && conversation.messages) || []) {
          for (const card of message.attachments || []) {
            if (card && ["plan", "todos", "requirements"].includes(card.kind)) history.push(card);
          }
        }
      } catch (_) { /* engine not reachable */ }
    }
    // Another chat or a newer refresh meanwhile: its own answer is the one to show
    if (seq !== this.refreshSeq || this.app.conversationId !== id) return;
    this.history = history;
    this.fire();
  }

  latest(kind) {
    const live = [...this.app.attachments].reverse().find((card) => card.kind === kind);
    return live || [...this.history].reverse().find((card) => card.kind === kind) || null;
  }

  getTreeItem(element) {
    return element.item;
  }

  node(label, options = {}) {
    const item = new vscode.TreeItem(label, options.children && options.children.length
      ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.None);
    if (options.description) item.description = options.description;
    if (options.icon) item.iconPath = new vscode.ThemeIcon(options.icon);
    if (options.tooltip) item.tooltip = options.tooltip;
    item.command = { command: "carlegid.openChat", title: "CarlEgid" };
    return { item, children: options.children || [] };
  }

  getChildren(element) {
    if (element) return element.children;
    const t = this.app.t;
    const roots = [];
    if (this.app.busy && this.app.activity) {
      const extra = (Date.now() - this.app.activityAt) / 1000;
      const parts = render.activityParts(this.app.activity, t, extra);
      roots.push(this.node(parts.phase, { icon: "sync~spin",
        description: [parts.elapsed, parts.tokens, parts.context].filter(Boolean).join(" · ") }));
    }
    const plan = this.latest("plan");
    if (plan) {
      const steps = render.planSteps(plan.text).map((step, index) => this.node(`${index + 1}. ${step.text}`, { tooltip: step.text }));
      roots.push(this.node(t("Plan"), { icon: "list-ordered", description: t(PLAN_STATUS[plan.status] || PLAN_STATUS.pending),
        children: steps.length ? steps : [this.node(String(plan.text || "").split("\n")[0].slice(0, 120))] }));
    }
    for (const [kind, title] of [["todos", t("Todo list")], ["requirements", t("Requirements")]]) {
      const card = this.latest(kind);
      if (!card || !(card.items || []).length) continue;
      const done = card.items.filter((item) => ["completed", "met"].includes(item.status)).length;
      roots.push(this.node(title, { icon: kind === "todos" ? "checklist" : "tasklist", description: `${done}/${card.items.length}`,
        children: card.items.map((item) => this.node(item.text || "", { icon: ICONS[item.status] || "circle-large-outline",
          tooltip: `${item.status || ""}${item.evidence ? ` — ${item.evidence}` : ""}` })) }));
    }
    if (!roots.length) roots.push(this.node(t("No plan yet: turn on \"Plan first\" in the panel to get one before the work starts.")));
    return roots;
  }

  dispose() {
    for (const subscription of this.subscriptions) subscription.dispose();
    this.tree.dispose();
  }
}

module.exports = { PlanView };
