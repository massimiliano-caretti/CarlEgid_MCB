/**
 * "To do for you": the things the USER has to do that CarlEgid cannot do itself (engine/memory/user_actions/).
 *
 *   UserActionsPanel     sidebar button with the badge "To do for you (N)" and its dialog: open items with the
 *                        command (copy button), why, due date; Done / Snooze / Dismiss; "looks done" when CarlEgid
 *                        detected it (e.g. the Ollama tuning is now active, a program is now installed)
 *   renderUserActionCard the chat card: "Add to your to-do list?" (Add / Dismiss) for a proposal found in the answer,
 *                        or the item just added (Done). Its state is read from the engine.
 *
 * Every change dispatches the "carlegid:user-actions" window event: badge, panel and cards refresh together
 * (a new card only refreshes the badge, debounced).
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { appState } from "../state/app_state.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const CHANGED = "carlegid:user-actions";
const NO_PROJECT = "__none__";
const BADGE = "carlegid:user-actions-badge";
const REFRESH_MS = 60000;
const PRIORITY_LABELS = { high: mark("high"), normal: mark("normal"), low: mark("low") };
const STATUS_TEXT = {
  open: mark("In your to-do list"), done: mark("Done"), dismissed: mark("Dismissed"),
};
// A reminder asked "now and then" (engine/memory/user_actions/asked.py): saved by this message, or shown again
const REMINDER_TEXT = {
  saved: mark("Saved in your to-do list: CarlEgid will remind you now and then"), due: mark("Reminder"),
};

function changed() {
  window.dispatchEvent(new CustomEvent(CHANGED));
}

const text = (item, field) => tEngine(item[field] || "", item[`${field}_key`], item[`${field}_params`]);

function commandBlock(command) {
  if (!command) return null;
  const copy = el("button.button.small", {
    text: t("Copy"),
    onclick: async () => { await copyToClipboard(command); showToast(t("Command copied")); },
  });
  return el("div.user-action-command", {}, [el("pre", {}, [el("code", { text: command })]), copy]);
}

function dueText(item) {
  if (!item.due) return null;
  const date = new Date(item.due);
  const label = Number.isNaN(date.getTime()) ? item.due : date.toLocaleDateString();
  const late = item.due_ts && item.due_ts * 1000 < Date.now();
  return el(`span.user-action-due${late ? ".late" : ""}`, { text: t("due {date}", { date: label }) });
}

/** One item with its actions (panel and card share it). */
function renderItem(item, client, onUpdate, { compact = false } = {}) {
  const run = async (action, message) => {
    try {
      const updated = await action();
      if (message) showToast(message);
      onUpdate(updated);
      changed();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  const header = el("div.user-action-header", {}, [
    el(`span.user-action-priority.priority-${item.priority}`, { text: t(PRIORITY_LABELS[item.priority] || item.priority) }),
    el("strong.user-action-title", { text: text(item, "title") }),
    dueText(item),
    item.snoozed ? el("span.muted", { text: t("snoozed") }) : null,
  ]);
  const body = [header];
  if (item.why) body.push(el("p.user-action-why", { text: t("Why: {why}", { why: text(item, "why") }) }));
  if (item.details && !compact) body.push(el("p.muted", { text: text(item, "details") }));
  body.push(commandBlock(item.command));
  if (item.detected_done && item.status === "open") {
    body.push(el("div.user-action-detected", {}, [
      el("span", { text: t("It looks done: {reason}", { reason: tEngine(item.detection || "", item.detection_key, item.detection_params) }) }),
      el("button.choice-chip.small", { text: t("Mark as done"), onclick: () => run(() => client.userActionDone(item.id), t("Marked as done")) }),
    ]));
  }
  const buttons = [];
  if (item.status === "proposed") {
    buttons.push(
      el("button.choice-chip", { text: t("Add"), onclick: () => run(() => client.acceptUserAction(item.id), t("Added to your to-do list")) }),
      el("button.choice-chip", { text: t("Dismiss"), onclick: () => run(() => client.dismissUserAction(item.id)) }),
    );
  } else if (item.status === "open") {
    buttons.push(
      el("button.choice-chip.small", { text: t("Done"), onclick: () => run(() => client.userActionDone(item.id), t("Marked as done")) }),
      el("button.choice-chip.small", { text: t("Tomorrow"), title: t("Snooze for a day"), onclick: () => run(() => client.snoozeUserAction(item.id, 1)) }),
      el("button.choice-chip.small", { text: t("Next week"), title: t("Snooze for a week"), onclick: () => run(() => client.snoozeUserAction(item.id, 7)) }),
      el("button.choice-chip.small", { text: t("Dismiss"), onclick: () => run(() => client.dismissUserAction(item.id)) }),
    );
  } else {
    buttons.push(el("button.choice-chip.small", { text: t("Reopen"), onclick: () => run(() => client.reopenUserAction(item.id)) }));
  }
  body.push(el("div.choice-chips.user-action-buttons", {}, buttons));
  return body;
}

/** Chat card of an item (attachment kind "user_action"). */
export function renderUserActionCard(attachment, client) {
  const card = el("div.user-action-card", {}, [el("p.muted", { text: t("Loading...") })]);
  const render = (item) => {
    if (!item) {
      card.replaceChildren(el("p.muted", { text: t("This to-do item is no longer available.") }));
      return;
    }
    const reminder = item.status === "open" && REMINDER_TEXT[attachment.reminder];
    const title = item.status === "proposed" ? t("Add to your to-do list?")
      : reminder ? t(reminder) : t(STATUS_TEXT[item.status] || item.status);
    const children = [el("div.user-action-card-title.muted", { text: title })];
    if (item.status === "done" || item.status === "dismissed") {
      children.push(el("strong", { text: text(item, "title") }),
        el("div.choice-chips", {}, [el("button.choice-chip.small", {
          text: t("Reopen"),
          onclick: async () => { try { render(await client.reopenUserAction(item.id)); changed(); } catch (error) { showToast(error.message, { error: true }); } },
        })]));
    } else {
      children.push(...renderItem(item, client, render, { compact: true }));
    }
    card.replaceChildren(...children);
  };
  const load = () => client.userAction(attachment.action_id).then(render).catch(() => render(null));
  let shown = false;
  const onChange = () => {
    if (card.isConnected) { shown = true; load(); } else if (shown) window.removeEventListener(CHANGED, onChange);
  };
  load();
  window.addEventListener(CHANGED, onChange);
  // The card is placed in the chat right after it is built: from then on, once it leaves the page, the next change
  // event removes the listener (without this a card that never saw an event while shown stayed subscribed forever)
  setTimeout(() => { if (card.isConnected) shown = true; }, 0);
  window.dispatchEvent(new CustomEvent(BADGE));  // a new card: the badge may count a new item
  return card;
}

/** Sidebar button with the badge and the dialog of the list. */
export class UserActionsPanel {
  constructor(client) {
    this.client = client;
    this.button = document.getElementById("open-user-actions");
    this.badge = document.getElementById("user-actions-badge");
    this.timer = null;
    this.pending = null;
    if (this.button) this.button.addEventListener("click", () => this.open());
    window.addEventListener(CHANGED, () => this.refreshBadge());
    window.addEventListener(BADGE, () => this.refreshBadge());
    this.refreshBadge();
    setInterval(() => this.refreshBadge(), REFRESH_MS);
  }

  refreshBadge() {
    clearTimeout(this.pending);
    this.pending = setTimeout(async () => {
      if (!this.button) return;
      try {
        const summary = await this.client.userActionsSummary();
        this.button.hidden = summary.enabled === false;
        const count = summary.active ?? summary.open ?? 0;
        appState.set({ todoCount: summary.enabled === false ? null : count });   // the mods' status segments (RG-9)
        this.badge.textContent = count ? String(count) : "";
        this.badge.hidden = !count;
        this.badge.classList.toggle("high", (summary.high || 0) > 0);
        this.button.title = count ? t("To do for you ({count})", { count }) : t("To do for you");
      } catch (_) {
        /* the engine may be starting: the next refresh tries again */
      }
    }, 150);
  }

  open() {
    let view = "open";
    let project = "";                                   // "" = all projects, NO_PROJECT = items without a project
    let projectNames = new Map();
    const list = el("div.user-action-list");
    const tabs = el("div.choice-chips.user-action-tabs");
    // Project filter: the projects the items belong to, each with its count (shown only when some item has a project)
    const projectFilter = el("select.profile-select.user-action-project", { title: t("Project") });
    projectFilter.hidden = true;
    projectFilter.addEventListener("change", () => { project = projectFilter.value; render(); });
    const { body, footer } = openDialog({ title: t("To do for you"), wide: true, onClose: () => window.removeEventListener(CHANGED, onChange) });
    body.append(el("p.muted", { text: t("Things CarlEgid cannot do for you (commands that need your password, installs, sign-ins, decisions). It reminds you of them and notices when they are done.") }),
      el("div.user-action-filters", {}, [tabs, projectFilter]), list);
    this.client.projects().then((projects) => {
      projectNames = new Map((projects || []).map((item) => [item.id, item.name || item.id]));
      render();
    }).catch(() => { /* without the names the ids are shown */ });

    const fillProjects = (items) => {
      const counts = new Map();
      for (const item of items) counts.set(item.project_id || NO_PROJECT, (counts.get(item.project_id || NO_PROJECT) || 0) + 1);
      const scoped = [...counts.keys()].filter((key) => key !== NO_PROJECT);
      projectFilter.hidden = !scoped.length && !project;
      const options = [el("option", { value: "", text: t("All projects ({count})", { count: items.length }) })];
      for (const key of scoped.sort((a, b) => String(projectNames.get(a) || a).localeCompare(String(projectNames.get(b) || b)))) {
        options.push(el("option", { value: key, text: `${projectNames.get(key) || key} (${counts.get(key)})` }));
      }
      if (counts.has(NO_PROJECT)) options.push(el("option", { value: NO_PROJECT, text: t("Without project ({count})", { count: counts.get(NO_PROJECT) }) }));
      if (project && !counts.has(project)) options.push(el("option", { value: project, text: `${projectNames.get(project) || project} (0)` }));
      projectFilter.replaceChildren(...options);
      projectFilter.value = project;
    };

    let requestId = 0;
    const render = async () => {
      const request = ++requestId;
      tabs.replaceChildren(...[["open", t("Open")], ["proposed", t("Proposed")], ["done", t("Done")], ["dismissed", t("Dismissed")]].map(([key, label]) => (
        el(`button.choice-chip.small${view === key ? ".active" : ""}`, { text: label, onclick: () => { view = key; render(); } }))));
      list.replaceChildren(el("p.muted", { text: t("Loading...") }));
      try {
        const all = await this.client.userActions(view);
        if (request !== requestId) return;          // another tab or filter was chosen meanwhile
        fillProjects(all);
        const items = !project ? all : all.filter((item) => (project === NO_PROJECT ? !item.project_id : item.project_id === project));
        if (!items.length) {
          list.replaceChildren(el("p.muted", { text: view === "open" && !project ? t("Nothing to do: all clear.") : t("No items.") }));
          return;
        }
        list.replaceChildren(...items.map((item) => {
          const row = el("div.user-action-item");
          row.append(...renderItem(item, this.client, () => render()));
          return row;
        }));
      } catch (error) {
        if (request === requestId) list.replaceChildren(el("p.muted", { text: error.message }));
      }
    };
    const onChange = () => render();
    window.addEventListener(CHANGED, onChange);

    // New item written by the user
    const title = el("input", { placeholder: t("Something you have to do..."), "aria-label": t("Something you have to do") });
    const command = el("input", { placeholder: t("Command (optional)"), "aria-label": t("Command (optional)") });
    const add = el("button.button.primary", {
      text: t("Add"),
      onclick: async () => {
        if (!title.value.trim() && !command.value.trim()) return;
        try {
          await this.client.createUserAction({ title: title.value.trim(), command: command.value.trim(),
            ...(project && project !== NO_PROJECT ? { project_id: project } : {}) });   // added to the project shown
          title.value = "";
          command.value = "";
          changed();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    });
    footer.append(el("div.user-action-new", {}, [title, command, add]));
    render();
  }
}
