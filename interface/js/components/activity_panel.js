/**
 * Activity and notifications.
 *
 *  - bell with the number of unread notifications (periodic check):
 *    new notifications also appear as a toast and as a system notification
 *  - panel with these tabs:
 *      Running                jobs in progress (answers, indexing, scheduled tasks, maintenance)
 *    Running and Scheduled open with "Stop everything of mine" or, after it, the hold and Resume (runs_hold.js)
 *      Scheduled              reminders and recurring tasks: creation, activation, deletion
 *      Calendar and contacts  appointments of the next days and address book
 *      Notifications          history of the notifications (click = opens the linked chat)
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { FRAMEWORK_AVATAR, ICONS } from "../utils/icons.js";
import { deleteAutomationDialog, openAutomationEditor } from "./automation_dialog.js";
import { openDialog } from "./dialog.js";
import { ResultsInbox } from "./results_inbox.js";
import { renderRunsHold } from "./runs_hold.js";
import { showToast } from "./toast.js";
import { TokenSpeed } from "./token_speed.js";

/** Title and body in the current language: engine msg() texts carry their template (older rows only the stored text). */
export function notificationTexts(notification) {
  return {
    title: tEngine(notification.title || "", notification.title_key, notification.title_params),
    body: tEngine(notification.body || "", notification.body_key, notification.body_params),
  };
}

const POLL_INTERVAL_MS = 15000;
const UNREAD_LIST_LIMIT = 50;          // GET /api/notifications returns at most this many (task_store.notifications)
const JOBS_REFRESH_MS = 3000;
const BELL_ICON = '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/>';

// Kinds of running jobs sent by the engine (the Italian ones are the legacy values) and the label shown for each
const JOB_KIND_LABELS = {
  system: mark("system"), sistema: mark("system"), chat: mark("chat"),
  documents: mark("documents"), documenti: mark("documents"),
  reminder: mark("reminder"), agent_task: mark("task"),
  batch: mark("batch job"),                                     // nightly batch jobs (engine/assistant/scheduler/batch_jobs.py)
  forge_review: mark("pull request review"),                    // forge watcher (engine/integrations/forge/watcher.py)
};
const SYSTEM_JOB_KINDS = ["system", "sistema"];
// Outcomes the engine saves in last_status (the Italian ones are the legacy values still stored in existing databases)
const TASK_STATUS_LABELS = {
  "reminder sent": mark("reminder sent"), "promemoria inviato": mark("reminder sent"),
  completed: mark("completed"), completato: mark("completed"),
  running: mark("running"),                                     // an automation started with "Run now"
};
const ERROR_STATUS_PATTERN = /^(?:error|errore): ([\s\S]*)$/;
const PARTIAL_STATUS_PATTERN = /^partial: ([\s\S]*)$/;        // a run that answered, its own evidence partial
const WEEKDAYS = [mark("mon"), mark("tue"), mark("wed"), mark("thu"), mark("fri"), mark("sat"), mark("sun")];    // 0 = Monday

// A button action that calls the engine: a failure is shown as a toast (never an unhandled rejection)
const withToast = (action) => async (...args) => {
  try { await action(...args); } catch (error) { showToast(error.message, { error: true }); }
};

function jobKindLabel(kind) {
  return JOB_KIND_LABELS[kind] ? t(JOB_KIND_LABELS[kind]) : kind;
}

/** Outcome of the last run of a task: the values the engine is known to save are translated, the others shown as they are. */
function taskStatusLabel(status) {
  if (TASK_STATUS_LABELS[status]) return t(TASK_STATUS_LABELS[status]);
  const failure = ERROR_STATUS_PATTERN.exec(status);
  if (failure) return t("error: {details}", { details: failure[1] });
  const partial = PARTIAL_STATUS_PATTERN.exec(status);
  return partial ? t("partial: {details}", { details: partial[1] }) : status;
}

/** Condition of an event trigger in words ("when the page ... changes"). */
function describeEvent(schedule) {
  if (schedule.event === "folder") {
    return t("when a file ({pattern}) appears or changes in {path}", { pattern: schedule.pattern || "*", path: schedule.path });
  }
  if (schedule.event === "feed") {
    return schedule.contains
      ? t("when a new item about \"{text}\" appears in the feed {url}", { url: schedule.url, text: schedule.contains })
      : t("when a new item appears in the feed {url}", { url: schedule.url });
  }
  if (schedule.event === "forge") {
    return t("when {events} happens on the forge of {repo}", { events: (schedule.on || []).join(", "), repo: String(schedule.repo || "").split("/").pop() });
  }
  if (schedule.event === "chat") {
    return schedule.channel
      ? t("when a message on {channel} contains \"{text}\"", { channel: schedule.channel, text: schedule.contains })
      : t("when a message in another chat contains \"{text}\"", { text: schedule.contains });
  }
  if (schedule.event === "webpage") {
    return schedule.contains
      ? t("when the page {url} contains \"{text}\"", { url: schedule.url, text: schedule.contains })
      : t("when the page {url} changes", { url: schedule.url });
  }
  const { from, subject } = schedule;
  if (from && subject) return t("when a new email arrives from \"{from}\" with subject \"{subject}\"", { from, subject });
  if (from) return t("when a new email arrives from \"{from}\"", { from });
  if (subject) return t("when a new email arrives with subject \"{subject}\"", { subject });
  return t("when a new email arrives");
}

/**
 * When a task runs, in the language of the interface: built here from schedule_type and schedule
 * (the description written by the engine is English and is used only for a schedule this code does not know).
 */
function describeSchedule(task) {
  const schedule = task.schedule || {};
  switch (task.schedule_type) {
    case "once": return t("once, {when}", { when: formatTime(schedule.at) });
    case "interval": return t("every {n} minutes", { n: schedule.every_minutes });
    case "daily": return t("every day at {time}", { time: schedule.time });
    case "weekly":
      return t("every {days} at {time}", { days: (schedule.weekdays || []).map((day) => t(WEEKDAYS[day])).join(", "), time: schedule.time });
    case "event": return describeEvent(schedule);
    case "manual": return t("manual only");
    default: return task.description || "";
  }
}

/** Progress of a goal (/goal: a loop with a budget and a verified stop, engine/assistant/scheduler/goals.py); null otherwise. */
function goalProgress(task) {
  const goal = (task.schedule || {}).goal;
  if (task.schedule_type !== "loop" || !goal) return null;
  const state = task.state || {};
  const extra = (key) => Number(state[key] || 0);
  const minutes = (seconds) => Math.round((seconds / 60) * 10) / 10;
  const parts = [t("goal: iteration {n}, {used} of {budget} min", {
    n: state.iteration || 0, used: minutes(Number(state.used_seconds || 0)), budget: minutes(goal.budget_seconds + extra("extra_seconds")) })];
  if (goal.budget_tokens) {
    parts.push(t("{used} of {budget} tokens", { used: state.used_tokens || 0, budget: goal.budget_tokens + extra("extra_tokens") }));
  }
  const last = (state.last_check || {}).status;
  if (last) parts.push(t("last check: {status}", { status: t(last === "passed" ? "passed" : last === "failed" ? "failed" : "not run") }));
  return parts.join(", ");
}

export class ActivityPanel {
  /** @param {EngineClient} client  @param {Function} onOpenConversation */
  constructor(client, onOpenConversation) {
    this.client = client;
    this.onOpenConversation = onOpenConversation;
    this.seenNotificationIds = new Set();
    this.firstPoll = true;
    this.bell = el("button.icon-button.bell-button#activity-bell", { title: t("Activity and notifications"), "aria-label": t("Activity and notifications"), onclick: () => this.open() },
      [icon(BELL_ICON), el("span.bell-badge", { hidden: true })]);
    this.bell.onclick = () => this.open(this.unread ? "notifications" : "jobs");   // unread: straight to them
    document.getElementById("toolbar").before(this.bell);
    this.inbox = new ResultsInbox(client, onOpenConversation, this.bell);    // what ran while the person was away
    this.speed = new TokenSpeed(client, this.inbox.button);                  // live tokens/s, before the inbox
  }

  // ------------------------------------------------------------ periodic notifications
  startPolling() {
    this.poll();
    setInterval(() => this.poll(), POLL_INTERVAL_MS);
    this.inbox.startPolling();
    this.speed.start();
  }

  async poll() {
    let unread = [];
    try { unread = await this.client.notifications(true); } catch (_) { return; }
    this.showUnread(unread.length);
    for (const notification of unread) {
      if (this.seenNotificationIds.has(notification.id)) continue;
      this.seenNotificationIds.add(notification.id);
      if (this.firstPoll) continue;            // at startup the ones already present are not shown again as toasts
      const { title, body } = notificationTexts(notification);
      showToast(`${title}: ${body.slice(0, 120)}`);
      if ("Notification" in window && Notification.permission === "granted") {
        // Phone browsers refuse the constructor (only the service worker may notify): the toast above is enough there
        try { new Notification(title, { body: body.slice(0, 200), icon: FRAMEWORK_AVATAR }); } catch (_) { /* not allowed here */ }
      }
    }
    this.firstPoll = false;
  }

  /** The bell's badge: the real count ("9+" hid how many were waiting), "50+" when the list is full. */
  showUnread(count) {
    this.unread = count;
    const badge = this.bell.querySelector(".bell-badge");
    badge.hidden = !count;
    badge.textContent = count >= UNREAD_LIST_LIMIT ? `${UNREAD_LIST_LIMIT}+` : String(count);   // the engine lists 50
  }

  // ------------------------------------------------------------ panel
  open(initialTab = "jobs") {
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
    const tabs = el("div.tabs");
    // One panel at a time: opened again (bell, "/activity") the old one closes with its refresh timer
    this.closeDialog?.();
    const { close, body, footer } = openDialog({ title: t("Activity"), wide: true,
      onClose: () => { clearInterval(this.refreshTimer); if (this.closeDialog === close) this.closeDialog = null; } });
    this.closeDialog = close;
    body.before(tabs);
    const show = (tab) => {
      clearInterval(this.refreshTimer);
      this.tabSeq = (this.tabSeq || 0) + 1;          // a load still in progress of the previous tab must not draw here
      tabs.querySelectorAll(".tab").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
      clear(body);
      clear(footer);
      ({
        jobs: () => this.renderJobs(body), tasks: () => this.renderTasks(body, footer),
        calendar: () => this.renderCalendar(body), notifications: () => this.renderNotifications(body, footer),
      })[tab]();
    };
    [["jobs", t("Running")], ["tasks", t("Scheduled")], ["calendar", t("Calendar and contacts")], ["notifications", t("Notifications")]]
      .forEach(([id, label]) => tabs.append(el("button.tab", { "data-tab": id, text: label, onclick: () => show(id) })));
    show(initialTab);
  }

  renderJobs(body) {
    const list = el("div");
    const hold = el("div.runs-hold");
    body.append(hold, el("p.muted", { text: t("Jobs running right now (the list refreshes by itself).") }), list);
    const refresh = async () => {
      let jobs = [];
      try { jobs = await this.client.jobs(); } catch (_) { return; }
      clear(list);
      if (!jobs.length) list.append(el("p.muted", { text: t("No job is running.") }));
      for (const job of jobs) {
        // System jobs have constant English names (translated here); the other titles are text of the user
        const title = SYSTEM_JOB_KINDS.includes(job.kind) ? t(job.title) : job.title;
        list.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            el("span.spinner"), el("span.memory-item-name", { text: title }), el("span.memory-type", { text: jobKindLabel(job.kind) }),
            job.elapsed_s != null ? el("span.muted", { text: `${job.elapsed_s}s` }) : null,
            job.conversation_id ? el("button.button.small", { text: t("Open"), onclick: () => this.onOpenConversation(job.conversation_id) }) : null,
            // Owner only: latest turn trace of the chat (exact requests sent to the model, see agent.trace)
            job.conversation_id && appState.get("config")?.access?.owner !== false
              ? el("a.button.small", { text: t("Trace"), title: t("Download the latest turn trace of this chat"), target: "_blank", rel: "noopener",
                  href: this.client.withToken(this.client.url(`/api/traces/${encodeURIComponent(job.conversation_id)}/latest`)) })
              : null,
          ]),
          job.detail ? el("div.memory-item-description", { text: job.detail }) : null,
        ]));
      }
    };
    refresh();
    renderRunsHold(hold, this.client, { onChange: refresh });
    this.refreshTimer = setInterval(refresh, JOBS_REFRESH_MS);
  }

  async renderTasks(body, footer) {
    const list = el("div");
    const hold = el("div.runs-hold");
    body.append(hold, el("p.muted", { text: t("Reminders and tasks that CarlEgid carries out by itself. You can also create them just by asking: \"remind me tomorrow at 9 to...\", \"every Monday summarise my emails\".") }), list);
    const refresh = async () => {
      const tasks = await this.client.tasks();
      // Automations ("turn into automation") are linked to a skill: its name is shown with the task
      const skillNames = tasks.some((task) => task.skill_id)
        ? Object.fromEntries((await this.client.skills().catch(() => [])).map((skill) => [skill.id, skill.name])) : {};
      clear(list);
      if (!tasks.length) list.append(el("p.muted", { text: t("No scheduled activity.") }));
      for (const task of tasks) {
        const toggle = el("button.button.small", { text: task.enabled ? t("Pause") : t("Resume") });
        toggle.addEventListener("click", withToast(async () => { await this.client.toggleTask(task.id, !task.enabled); await refresh(); }));
        if (task.skill_id) {
          list.append(this.renderAutomation(task, skillNames[task.skill_id], toggle, refresh));
          continue;
        }
        const details = [
          describeSchedule(task),
          task.next_run_at ? t("next: {when}", { when: formatTime(task.next_run_at) }) : t("next: none"),
          task.last_status ? t("last outcome: {status}", { status: taskStatusLabel(task.last_status) }) : null,
          task.enabled ? null : t("paused"),
          goalProgress(task),
        ];
        list.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            el(`span.memory-type.${task.kind === "reminder" ? "user" : "project"}`, { text: task.kind === "reminder" ? t("reminder") : t("task") }),
            el("span.memory-item-name", { text: task.title }),
            el("div.memory-item-actions", {}, [
              toggle,
              el("button.icon-button", { title: t("Delete"), onclick: withToast(async () => { await this.client.deleteTask(task.id); await refresh(); }) }, [icon(ICONS.trash)]),
            ]),
          ]),
          el("div.memory-item-description", { text: task.prompt }),
          el("div.memory-item-meta", { text: details.filter(Boolean).join(" · ") }),
        ]));
      }
    };
    footer.append(
      el("button.button", { onclick: () => this.briefingDialog(refresh) }, [t("Morning briefing")]),
      el("button.button.primary", { onclick: () => this.createTaskDialog(refresh) }, [icon(ICONS.plus), t("New activity")]),
    );
    renderRunsHold(hold, this.client, { onChange: () => refresh().catch(() => {}) });
    try { await refresh(); } catch (error) { showToast(error.message, { error: true }); }
  }

  /** An automation: linked skill, run now, edit, pause/resume, delete (asking about the skill). */
  renderAutomation(task, skillName, toggle, refresh) {
    const details = [
      describeSchedule(task),
      task.next_run_at ? t("next: {when}", { when: formatTime(task.next_run_at) }) : null,
      task.last_status ? t("last outcome: {status}", { status: taskStatusLabel(task.last_status) }) : null,
      task.enabled || task.schedule_type === "manual" ? null : t("paused"),
    ];
    const runNow = async () => {
      try {
        await this.client.runAutomation(task.id);
        showToast(t("\"{title}\" started: the result will arrive in the notifications", { title: task.title }));
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    };
    return el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-type.reference", { text: t("automation") }),
        el("span.memory-item-name", { text: task.title }),
        el("div.memory-item-actions", {}, [
          el("button.button.small", { onclick: runNow }, [t("Run now")]),
          el("button.button.small", {
            text: t("Edit"),
            onclick: () => openAutomationEditor(this.client, task.id, { onSaved: refresh, onOpenConversation: this.onOpenConversation }),
          }),
          task.schedule_type === "manual" ? null : toggle,
          el("button.icon-button", {
            title: t("Delete"), onclick: async () => { if (await deleteAutomationDialog(this.client, task)) refresh(); },
          }, [icon(ICONS.trash)]),
        ]),
      ]),
      el("div.memory-item-description", {}, [
        el("span.automation-skill-link", { text: skillName ? t("Skill: {name}", { name: skillName }) : t("Skill deleted") }),
        task.parameters?.length ? ` · ${task.parameters.map((p) => `${p.name}=${p.value}`).join(", ")}` : null,
      ]),
      el("div.memory-item-meta", { text: details.filter(Boolean).join(" · ") }),
    ]);
  }

  /** Morning briefing: a daily message with agenda, reminders, email, weather and news. */
  briefingDialog(refresh) {
    const { close, body, footer } = openDialog({ title: t("Morning briefing") });
    const time = el("input", { type: "time", value: "07:30" });
    const topics = el("input", { placeholder: t("Optional: news topics you care about, e.g. AI, Formula 1") });
    const feeds = el("textarea", { rows: 2, placeholder: t("Optional: RSS / Atom feeds to follow, one address per line") });
    const email = el("input", { type: "checkbox", checked: true });
    body.append(
      el("p.muted", { text: t("Every morning CarlEgid prepares a short briefing: today's appointments, reminders, emails that need an answer, the weather where you are and the news on your topics. You find it in the notifications.") }),
      el("div.form-grid", {}, [
        el("label.form-field", {}, [t("Time"), time]), el("label.form-field", {}, [t("News topics"), topics]),
        el("label.form-field", {}, [t("Feeds"), feeds]),
        el("label.checkbox-row", {}, [email, t("Include the email (CarlEgid reads the inbox without asking, only for the briefing)")]),
      ]),
    );
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Activate the briefing"),
      onclick: async () => {
        try {
          const feedList = feeds.value.split("\n").map((line) => line.trim()).filter(Boolean);
          await this.client.createBriefing({ time: time.value, topics: topics.value.trim(), include_email: email.checked, feeds: feedList });
          close();
          showToast(t("Morning briefing scheduled"));
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  createTaskDialog(refresh) {
    const owner = appState.get("config")?.access?.owner !== false;
    const { close, body, footer } = openDialog({ title: t("New scheduled activity") });
    const title = el("input", { placeholder: t("Title, e.g. Email summary") });
    const kind = el("select", {}, [el("option", { value: "reminder", text: t("Reminder (I notify you)") }), el("option", { value: "agent_task", text: t("Task (CarlEgid carries it out)") })]);
    const prompt = el("textarea", { placeholder: t("Text of the reminder or task to carry out") });
    const scheduleType = el("select", {}, [["once", t("Once")], ["daily", t("Every day")], ["weekly", t("Every week")], ["interval", t("Every N minutes")],
      ["event:webpage", t("When a web page changes")], ["event:folder", t("When a file arrives in a folder")],
      ["event:email", t("When an email arrives")], ["event:feed", t("When a feed has a new item")]]
      .filter(([value]) => owner || !["event:folder", "event:email"].includes(value))
      .map(([value, label]) => el("option", { value, text: label })));
    // Event triggers: the task runs when something happens instead of at a set time
    const pageUrl = el("input", { placeholder: "https://..." });
    const pageContains = el("input", { placeholder: t("Optional: only when the page contains this text") });
    const folderPath = el("input", { placeholder: t("Folder, e.g. ~/Downloads") });
    const folderPattern = el("input", { placeholder: t("Optional: file names, e.g. *.pdf") });
    const mailFrom = el("input", { placeholder: t("Optional: sender") });
    const mailSubject = el("input", { placeholder: t("Optional: word in the subject") });
    const feedUrl = el("input", { placeholder: "https://.../rss" });
    const feedContains = el("input", { placeholder: t("Optional: only items that mention this text") });
    const when = el("input", { type: "datetime-local" });
    const time = el("input", { type: "time", value: "08:30" });
    const minutes = el("input", { type: "number", min: "5", value: "60" });
    const days = WEEKDAYS.map((label, index) =>
      el("label.weekday", {}, [el("input", { type: "checkbox", value: String(index) }), t(label)]));
    const fields = {
      once: el("label.form-field", {}, [t("When"), when]),
      daily: el("label.form-field", {}, [t("Time"), time]),
      interval: el("label.form-field", {}, [t("Every how many minutes"), minutes]),
      weekly: el("div.weekdays", {}, days),
      "event:webpage": el("div.form-grid", {}, [el("label.form-field", {}, [t("Page address"), pageUrl]), el("label.form-field", {}, [t("Text to wait for"), pageContains])]),
      "event:folder": el("div.form-grid", {}, [el("label.form-field", {}, [t("Folder"), folderPath]), el("label.form-field", {}, [t("Files"), folderPattern])]),
      "event:email": el("div.form-grid", {}, [el("label.form-field", {}, [t("From"), mailFrom]), el("label.form-field", {}, [t("Subject"), mailSubject])]),
      "event:feed": el("div.form-grid", {}, [el("label.form-field", {}, [t("Feed address"), feedUrl]), el("label.form-field", {}, [t("Text to wait for"), feedContains])]),
    };
    const dynamic = el("div.form-grid");
    const update = () => {
      clear(dynamic);
      const type = scheduleType.value;
      dynamic.append(fields[type]);
      if (type === "weekly") dynamic.append(fields.daily);
    };
    scheduleType.addEventListener("change", update);
    update();
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Title"), title]), el("label.form-field", {}, [t("Type"), kind]),
      el("label.form-field", {}, [t("Content"), prompt]), el("label.form-field", {}, [t("Repeat"), scheduleType]), dynamic,
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Create"),
      onclick: async () => {
        const type = scheduleType.value;
        const schedule = {
          once: { at: when.value }, daily: { time: time.value }, interval: { every_minutes: Number(minutes.value) },
          weekly: { time: time.value, weekdays: days.map((d) => d.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value)) },
          "event:webpage": { event: "webpage", url: pageUrl.value.trim(), contains: pageContains.value.trim() },
          "event:folder": { event: "folder", path: folderPath.value.trim(), pattern: folderPattern.value.trim() || "*" },
          "event:email": { event: "email", from: mailFrom.value.trim(), subject: mailSubject.value.trim() },
          "event:feed": { event: "feed", url: feedUrl.value.trim(), contains: feedContains.value.trim() },
        }[type];
        try {
          await this.client.createTask({ title: title.value.trim(), kind: kind.value, prompt: prompt.value.trim(),
            schedule_type: type.startsWith("event:") ? "event" : type, schedule });
          close();
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  async renderCalendar(body) {
    body.append(el("p.muted", { text: t("Appointments of the next 30 days and address book. To add one just ask: \"put the dentist on Thursday at 10\", \"save Marco's number\".") }));
    const events = el("div");
    const people = el("div");
    body.append(el("h3", { text: t("Appointments") }), events, el("h3", { text: t("Contacts") }), people);
    const refresh = async () => {
      const [upcoming, contacts] = await Promise.all([this.client.calendarEvents(30), this.client.contacts()]);
      clear(events);
      clear(people);
      if (!upcoming.length) events.append(el("p.muted", { text: t("No appointments.") }));
      for (const event of upcoming) {
        events.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: event.title }),
          el("span.muted", { text: formatTime(event.start_at) + (event.location ? ` · ${event.location}` : "") }),
          event.source === "caldav" ? el("span.memory-type", { text: "CalDAV" }) : el("div.memory-item-actions", {}, [
            el("button.icon-button", { title: t("Delete"), onclick: withToast(async () => { await this.client.deleteCalendarEvent(event.id); await refresh(); }) }, [icon(ICONS.trash)]),
          ]),
        ])]));
      }
      if (!contacts.length) people.append(el("p.muted", { text: t("No contacts.") }));
      for (const contact of contacts) {
        people.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: contact.name }),
          el("span.muted", { text: [contact.email, contact.phone].filter(Boolean).join(" · ") }),
          el("div.memory-item-actions", {}, [
            el("button.icon-button", { title: t("Delete"), onclick: withToast(async () => { await this.client.deleteContact(contact.id); await refresh(); }) }, [icon(ICONS.trash)]),
          ]),
        ])]));
      }
    };
    try { await refresh(); } catch (error) { showToast(error.message, { error: true }); }
  }

  async renderNotifications(body, footer) {
    const list = el("div");
    body.append(list);
    const seq = this.tabSeq;
    let notifications;
    try {
      notifications = await this.client.notifications(false);
    } catch (error) {
      if (seq === this.tabSeq) showToast(error.message, { error: true });
      return;
    }
    if (seq !== this.tabSeq) return;                 // another tab was opened meanwhile (its footer is not ours)
    if (!notifications.length) list.append(el("p.muted", { text: t("No notifications.") }));
    for (const notification of notifications) {
      const { title, body: text } = notificationTexts(notification);
      list.append(el(`div.memory-item${notification.read ? "" : ".unread"}`, {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: title }),
          el("span.muted", { text: formatTime(notification.created_at) }),
          notification.conversation_id
            ? el("button.button.small", { text: t("Open the chat"), onclick: () => this.onOpenConversation(notification.conversation_id) }) : null,
        ]),
        el("div.memory-item-content", { text: text }),
      ]));
    }
    // Seen = read (as GitHub, Slack, Linear): the list keeps their "unread" look for this view, the badge clears now
    const shown = notifications.filter((notification) => !notification.read).map((notification) => notification.id);
    if (shown.length) {
      // The list may not hold every unread one (it shows the latest 50): the list was seen, so all of them are
      const all = (this.unread || 0) >= UNREAD_LIST_LIMIT || (this.unread || 0) > shown.length;
      try { await this.client.markNotificationsRead(all ? null : shown); this.showUnread(all ? 0 : Math.max(0, (this.unread || 0) - shown.length)); }
      catch (_) { /* the next poll shows the engine's count */ }
    }
    footer.append(el("button.button", {
      text: t("Mark all as read"),
      onclick: async () => {
        try { await this.client.markNotificationsRead(); } catch (error) { showToast(error.message, { error: true }); return; }
        this.poll();
        clear(body);
        clear(footer);
        this.renderNotifications(body, footer);
      },
    }));
  }
}
