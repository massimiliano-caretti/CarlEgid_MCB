// @ts-check
/**
 * The projects on the agents board (PC-7.1): one project run by several agents over sessions and days, next to the
 * live sessions. Drawn by the board (agents_map_board.js) on each of its looks; the engine side is
 * engine/api/routes/chat/agent_projects.py, the same project and task ids as `carlegid project`, ACP and VS Code.
 *
 *   card      a project: its state, "3/5 done · 1 running · 1 blocked", the shared budget as thin meters (seconds,
 *             tokens, attempts; red when spent; the seconds are working time, the time spent waiting for the model is
 *             shown beside them and never counted), Run / Resume, Stop, and the tasks on demand
 *   lanes     the tasks in four lanes, read left to right: Running, Needs you (blocked, failed, stopped), Waiting,
 *             Done. Each task: its role, the files it owns, what it used, the session working on it, its evidence
 *             (commands, tests: unfolded on a click) and, when it waits for you, why; Stop on a running worker,
 *             Reopen (with a note for the role) on a blocked, failed or stopped one
 *   patch     the integrated patch (agents_map_patch.js): nothing reaches the folder before "Apply…" and its
 *             confirmation, which names the files; a patch its integration checks did not verify is "Apply
 *             unverified…" and its dialog says so; Discard throws it away; conflicts are listed, never combined; two
 *             tasks that changed the same file get "Rebase and retry": the later one runs again on top of the
 *             earlier one's changes
 *   log       the last decisions that changed the plan, with who and why
 *   new       a goal, an optional code folder, read-only, start now: the planner splits it when it runs
 *   long run  (A63-01, only when the engine offers it: agent.project_long_runs) a project made as a long run shows its
 *             window as a meter (the time to its deadline), its last checkpoint, the evidence kept and the tasks that
 *             need reconciliation; Stop becomes Pause (Resume goes on within the same deadline) and Cancel ends it
 * The board's look (one request at a time while it is open) also reads GET /api/projects/agents, and the project of
 * every open card; an engine without the route (404) hides the section.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { applyPatch, baseView, outcomeView, patchView } from "./agents_map_patch.js";
import { showToast } from "./toast.js";

export { outcomeLine, rebaseTargets } from "./agents_map_patch.js";

export const PROJECTS_ROUTE = "/api/projects/agents";
/** @type {[string, string[]][]} */
export const LANES = [["running", ["running"]], ["blocked", ["blocked", "failed", "stopped"]],
  ["waiting", ["ready", "waiting"]], ["done", ["done"]]];
const EVIDENCE_SHOWN = 6;
const FILES_SHOWN = 3;
const DECISIONS_SHOWN = 5;

/** @param {number} value */
export function shortNumber(value) {
  const number = Number(value) || 0;
  return number >= 10000 ? `${Math.round(number / 1000)}k` : number >= 1000
    ? `${(number / 1000).toFixed(1).replace(/\.0$/, "")}k`
    : String(Math.round(number));
}

/** @param {string} status */
export function laneOf(status) {
  return (LANES.find(([, statuses]) => statuses.includes(status)) || LANES[2])[0];
}

/** "3/5 done · 1 running · needs you: 1" @param {any} project */
export function progressLine(project) {
  const counts = project?.counts || {};
  const needs = (counts.blocked || 0) + (counts.failed || 0) + (counts.stopped || 0);
  return [t("{done}/{total} done", { done: counts.done || 0, total: project?.total || 0 }),
    counts.running ? t("{count} running", { count: counts.running }) : "",
    needs ? t("needs you: {count}", { count: needs }) : ""].filter(Boolean).join(" · ");
}

/** The budget meters: [{kind, text, ratio (0..1, null = no limit), spent}] @param {any} budget */
export function budgetParts(budget) {
  const units = { seconds: "s", tokens: t("tokens"), attempts: t("attempts") };
  return Object.entries(units).map(([kind, unit]) => {
    const item = budget?.[kind] || {};
    const used = Number(item.used) || 0;
    const limit = Number(item.limit) || 0;
    return { kind, ratio: limit ? Math.min(1, used / limit) : null, spent: Boolean(limit) && used >= limit,
      text: limit ? `${shortNumber(used)}/${shortNumber(limit)} ${unit}` : `${shortNumber(used)} ${unit}` };
  });
}

/** "waited 42 s for the model (not counted)", or "" @param {any} seconds */
export function waitingText(seconds) {
  const waited = Math.round(Number(seconds) || 0);
  return waited ? t("waited {seconds} s for the model (not counted)", { seconds: waited }) : "";
}

/** "3 h 12 min", "12 min", "40 s" @param {any} seconds */
export function durationText(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours) return t("{hours} h {minutes} min", { hours, minutes });
  return minutes ? t("{minutes} min", { minutes }) : t("{seconds} s", { seconds: total });
}

/** A long run's state in words @param {string} state */
export function longRunState(state) {
  return ({ planned: t("planned"), active: t("running"), paused: t("paused"), cancelled: t("cancelled"),
    deadline: t("deadline reached"), quota: t("budget spent"), waiting: t("needs you"), ended: t("done") })[state]
    || state;
}

/** The facts of a long run under its meter: deadline, checkpoint, evidence kept @param {any} longRun */
export function longRunFacts(longRun) {
  const left = longRun?.seconds_left;
  const deadline = left === null || left === undefined || !longRun?.deadline_at ? ""
    : left > 0 ? t("deadline in {time}", { time: durationText(left) }) : t("deadline passed");
  const at = longRun?.checkpoint_at ? new Date(longRun.checkpoint_at) : null;
  const checkpoint = at && !Number.isNaN(at.getTime())
    ? t("checkpoint at {time}", { time: at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) }) : "";
  const evidence = longRun?.evidence ? t("{count} evidence kept", { count: longRun.evidence }) : "";
  return [deadline, checkpoint, evidence].filter(Boolean).join(" · ");
}

/** @param {string} status */
function statusText(status) {
  return ({ planned: t("planned"), running: t("running"), stopped: t("stopped"), blocked: t("needs you"),
    done: t("done"), failed: t("failed"), waiting: t("waiting"), ready: t("ready") })[status] || status;
}

export class ProjectsPanel {
  /** @param {any} client @param {{onChange?: () => void, openChat?: (id: string) => any}} [options] */
  constructor(client, options = {}) {
    this.client = client;
    this.options = options;
    this.available = true;
    this.projects = /** @type {any[]} */ ([]);
    this.details = new Map();
    this.expanded = new Set();
    this.evidence = new Set();
    this.reopening = "";
    this.creating = false;
    this.longRuns = /** @type {any} */ (null);       // {enabled, default_hours, max_hours} when the engine offers them
    // The open form and the reopen note are kept across the board's looks: what is typed is never wiped
    this.formNode = /** @type {any} */ (null);
    this.reopenNode = /** @type {any} */ (null);
  }

  changed() { this.options.onChange?.(); }

  /** One look: the list, then the open (or running) projects in full. */
  async load() {
    if (!this.available) return;
    try {
      const data = await this.client.request(PROJECTS_ROUTE);
      this.projects = Array.isArray(data?.projects) ? data.projects : [];
      this.longRuns = data?.long_runs?.enabled ? data.long_runs : null;
    } catch (error) {
      if (/** @type {any} */ (error)?.status === 404) this.available = false;
      return;
    }
    const wanted = this.projects.filter((project) => this.expanded.has(project.id) || project.running);
    await Promise.all(wanted.map((project) => this.client.request(`${PROJECTS_ROUTE}/${project.id}`)
      .then((detail) => this.details.set(project.id, detail)).catch(() => null)));
  }

  /** The section of the board (null when the engine has no projects route). */
  view() {
    if (!this.available) return null;
    const head = el("header.agp-head", {}, [
      el("h3.agp-heading", { text: t("Projects") }),
      el("span.agb-note", { text: t("One goal, several agents, every step with its evidence") }),
      el("button.agm-button", { type: "button", text: this.creating ? t("Close") : t("New project"),
        onclick: () => { this.creating = !this.creating; this.formNode = null; this.changed(); } }),
    ]);
    const cards = this.projects.map((project) => this.card(project));
    if (this.creating) this.formNode ||= this.form();
    return el("section.agp-projects", { "aria-label": t("Projects") }, [head, this.creating ? this.formNode : null,
      cards.length ? el("div.agp-list", {}, cards) : el("p.agb-note", {
        text: t("No project yet: a project splits a bigger goal into tasks for several agents.") })]);
  }

  /** @param {any} project */
  card(project) {
    const open = this.expanded.has(project.id);
    const detail = this.details.get(project.id);
    const meters = budgetParts(project.budget).map((part) => el(`span.agp-meter.${part.spent ? "spent" : "ok"}`,
      { title: part.kind }, [el("span.agp-meter-text", { text: part.text }), part.ratio === null ? null
        : el("span.agp-meter-bar", {}, [
          el("span.agp-meter-fill", { style: `width: ${Math.round(part.ratio * 100)}%` })])]));
    const running = project.running || project.status === "running";
    const long = project.long_run?.state ? project.long_run : null;
    const fresh = long && ["deadline", "cancelled", "ended"].includes(long.state);
    return el(`article.agp-project.${project.status}`, { "data-project": project.id,
      "aria-label": `${project.title}: ${statusText(project.status)}` }, [
      el("header.agp-project-head", {}, [
        el(`span.agm-dot.${running ? "running" : project.status === "blocked" ? "waiting" : "finished"}`,
          { "aria-hidden": "true" }),
        el("button.agb-title", { type: "button", text: project.title, title: t("Show the tasks"),
          "aria-expanded": open ? "true" : "false", onclick: () => this.toggle(project.id) }),
        el(`span.agb-state.${running ? "running" : project.status === "blocked" ? "waiting" : ""}`,
          { text: statusText(project.status) }),
      ]),
      el("p.agp-progress", { text: progressLine(project) }),
      outcomeView(project),
      project.note ? el("p.agb-note", { text: project.note }) : null,
      el("div.agp-meters", { "aria-label": t("Budget used") }, meters),
      long ? this.longRun(long) : null,
      waitingText(project.waiting_s) ? el("p.agb-note.agp-waiting", { text: waitingText(project.waiting_s) }) : null,
      open && detail ? baseView(detail) : null,
      open && detail ? this.lanes(detail) : null,
      open && detail ? this.patch(detail) : null,
      open && detail ? this.log(detail) : null,
      el("div.agb-actions", {}, [
        running ? el(`button.agm-button${long ? "" : ".danger"}`, { type: "button", text: long ? t("Pause") : t("Stop"),
          title: long ? t("Pause the long run: its running tasks stop and are saved; Resume goes on within its deadline")
            : t("Stop the project: its running tasks stop and are saved"),
          onclick: () => this.act(project.id, "stop") })
          : project.status !== "done" ? el("button.agm-button.primary", { type: "button",
            text: project.status === "planned" ? t("Run") : t("Resume"),
            title: fresh ? t("A new window opens, with a new deadline; done tasks are never run again")
              : t("Done tasks are never run again"), onclick: () => this.act(project.id, "run") }) : null,
        long && !fresh ? el("button.agm-button.danger", { type: "button", text: t("Cancel"),
          title: t("Cancel the long run: its running tasks stop and it never resumes by itself"),
          onclick: () => this.act(project.id, "cancel") }) : null,
        el("button.agm-button", { type: "button", text: open ? t("Hide the tasks") : t("Show the tasks"),
          onclick: () => this.toggle(project.id) }),
        project.conversation_id ? el("button.agm-button", { type: "button", text: t("Open its chat"),
          title: t("The workers' agents map and permissions are in the project's chat"),
          onclick: () => this.options.openChat?.(project.conversation_id) }) : null,
      ]),
    ]);
  }

  /** A long run's window, checkpoint, evidence and what needs reconciliation (A63-01) @param {any} longRun */
  longRun(longRun) {
    const hours = Number(longRun.hours) || 0;
    const left = Number(longRun.seconds_left);
    const ratio = hours && longRun.deadline_at && Number.isFinite(left)
      ? Math.min(1, Math.max(0, 1 - left / (hours * 3600))) : null;
    const pending = Array.isArray(longRun.pending) ? longRun.pending : [];
    const unknown = pending.filter((item) => item.kind === "reconcile").map((item) => item.task);
    const facts = longRunFacts(longRun);
    return el(`div.agp-long.${longRun.state}`, { role: "group", "aria-label": t("Long run") }, [
      el("div.agp-long-head", {}, [
        el("span.agb-chip.agp-long-chip", { text: `${t("Long run")} · ${longRunState(longRun.state)}` }),
        ratio === null ? null : el(`span.agp-meter.${ratio >= 1 ? "spent" : "ok"}`, {}, [
          el("span.agp-meter-bar", { role: "progressbar", "aria-label": t("Long run"), "aria-valuemin": "0",
            "aria-valuemax": "100", "aria-valuenow": String(Math.round(ratio * 100)) }, [
            el("span.agp-meter-fill", { style: `width: ${Math.round(ratio * 100)}%` })])]),
      ]),
      facts ? el("p.agb-facts", { text: facts }) : null,
      unknown.length ? el("p.agp-reconcile", { text: t("needs reconciliation: {tasks}", { tasks: unknown.join(", ") }) })
        : null,
    ]);
  }

  /** @param {any} detail */
  lanes(detail) {
    const tasks = Array.isArray(detail.tasks) ? detail.tasks : [];
    const names = { running: t("Running"), blocked: t("Needs you"), waiting: t("Waiting"), done: t("Done") };
    return el("div.agp-lanes", {}, LANES.map(([lane]) => {
      const own = tasks.filter((task) => laneOf(task.status) === lane);
      return el(`section.agp-lane.${lane}`, { "aria-label": names[lane] }, [
        el("h4.agp-lane-head", {}, [el("span", { text: names[lane] }),
          el("span.agp-count", { text: String(own.length) })]),
        ...own.map((task) => this.task(detail, task)),
      ]);
    }));
  }

  /** @param {any} detail @param {any} task */
  task(detail, task) {
    const key = `${detail.id}/${task.id}`;
    const result = task.result || {};
    const evidence = Array.isArray(result.evidence) ? result.evidence : [];
    const files = (task.files || []).slice(0, FILES_SHOWN).map((file) => el("span.agb-chip.agp-file", { text: file }));
    if ((task.files || []).length > FILES_SHOWN) {
      files.push(el("span.agb-chip", { text: `+${task.files.length - FILES_SHOWN}` }));
    }
    const used = [task.spent?.seconds ? `${Math.round(task.spent.seconds)} s` : "",
      task.spent?.tokens ? `${shortNumber(task.spent.tokens)} ${t("tokens")}` : "",
      task.spent?.attempts > 1 ? t("{count} attempts", { count: task.spent.attempts }) : "",
      waitingText(task.spent?.waiting)].filter(Boolean).join(" · ");
    const reopenable = ["blocked", "failed", "stopped"].includes(task.status);
    return el(`article.agp-task.${task.status}`, { "data-task": task.id }, [
      el("header.agp-task-head", {}, [el("code.agp-id", { text: task.id }),
        el("span.agp-task-title", { text: task.title })]),
      el("div.agb-chips", {}, [el("span.agb-chip.agp-role", { text: task.role }), ...files]),
      task.status === "running" && task.assignee ? el("p.agb-note", { text: task.assignee }) : null,
      task.note ? el("p.agp-why", { text: task.note }) : null,
      used ? el("p.agb-facts", { text: used }) : null,
      evidence.length ? el("button.agb-chip.agp-evidence", { type: "button",
        "aria-expanded": String(this.evidence.has(key)),
        text: evidence.length === 1 ? t("1 evidence") : t("{count} evidence", { count: evidence.length }),
        onclick: () => { this.flip(this.evidence, key); this.changed(); } }) : null,
      this.evidence.has(key) ? el("ul.agp-evidence-list", {}, evidence.slice(0, EVIDENCE_SHOWN).map((item) =>
        el(`li.${item.kind}`, {}, [el("span.agp-kind", { text: item.kind }), el("span", { text: item.text })]))) : null,
      this.reopening === key ? (this.reopenNode ||= this.reopenForm(detail, task)) : null,
      el("div.agb-actions", {}, [
        task.status === "running" ? el("button.agm-button.danger", { type: "button", text: t("Stop"),
          title: t("Stop this worker; the other tasks go on"),
          onclick: () => this.act(detail.id, `tasks/${task.id}/stop`) }) : null,
        reopenable && this.reopening !== key ? el("button.agm-button", { type: "button", text: t("Reopen…"),
          onclick: () => { this.reopening = key; this.reopenNode = null; this.changed(); } }) : null,
      ]),
    ]);
  }

  /** @param {any} detail @param {any} task */
  reopenForm(detail, task) {
    const note = el("input.agp-input", { type: "text", placeholder: t("A note for the role (optional)"),
      "aria-label": t("A note for the role (optional)") });
    return el("div.agp-reopen", {}, [note,
      el("button.agm-button.primary", { type: "button", text: t("Reopen"), onclick: () => {
        this.reopening = "";
        this.act(detail.id, `tasks/${task.id}/reopen`, { note: /** @type {any} */ (note).value || "" });
      } }),
      el("button.agm-button", { type: "button", text: t("Cancel"),
        onclick: () => { this.reopening = ""; this.changed(); } })]);
  }

  /** The integrated patch, its checks and the decision on it (agents_map_patch.js) @param {any} detail */
  patch(detail) {
    return patchView(detail, this);
  }

  /** @param {any} detail */
  log(detail) {
    const decisions = (detail.decisions || []).slice(-DECISIONS_SHOWN).reverse();
    if (!decisions.length) return null;
    return el("details.agp-log", {}, [el("summary", { text: t("Decisions") }), el("ol", {}, decisions.map((item) =>
      el("li", {}, [el("strong", { text: `${item.who}: ` }), el("span", { text: item.text }),
        item.why ? el("span.agb-note", { text: ` — ${item.why}` }) : null])))]);
  }

  form() {
    const goal = el("textarea.agp-input", { rows: 2, placeholder: t("The goal, in your words"),
      "aria-label": t("Goal") });
    const folder = el("input.agp-input", { type: "text", placeholder: t("Code folder (optional, absolute path)"),
      "aria-label": t("Code folder") });
    const readOnly = el("input", { type: "checkbox" });
    const offline = el("input", { type: "checkbox" });
    const local = el("input", { type: "checkbox" });
    const checked = (node) => Boolean(/** @type {any} */ (node).checked);
    const start = el("input", { type: "checkbox", checked: true });
    const longRuns = this.longRuns;
    const most = Number(longRuns?.max_hours) || 24;
    const long = el("input", { type: "checkbox" });
    const hours = el("input.agp-input.agp-hours", { type: "number", min: "0.05", step: "0.5", max: String(most),
      value: String(longRuns?.default_hours || 4), "aria-label": t("Deadline in hours (at most {hours})", { hours: most }),
      title: t("Deadline in hours (at most {hours})", { hours: most }) });
    const value = (node) => String(/** @type {any} */ (node).value || "").trim();
    return el("form.agp-form", { onsubmit: (/** @type {any} */ event) => {
      event.preventDefault();
      if (!value(goal)) return;
      this.create({ goal: value(goal), folder: value(folder), run: Boolean(/** @type {any} */ (start).checked),
        permissions: { mode: checked(readOnly) ? "read_only" : "isolated",
          ...(checked(offline) ? { network: "off" } : {}), ...(checked(local) ? { remote_model: "off" } : {}) },
        ...(longRuns && checked(long) ? { long_run: true,
          long_run_hours: Math.min(most, Math.max(0.05, Number(value(hours)) || Number(longRuns.default_hours) || 4)) }
          : {}) });
    } }, [goal, folder,
      el("label.agp-check", {}, [readOnly, el("span", { text: t("Read only: the roles only read") })]),
      el("label.agp-check", {}, [offline, el("span", { text: t("No web tools for the workers") })]),
      el("label.agp-check", {}, [local, el("span", { text: t("Nothing leaves this computer (no remote model)") })]),
      el("label.agp-check", {}, [start, el("span", { text: t("Start now") })]),
      longRuns ? el("div.agp-long-form", {}, [el("label.agp-check", {}, [long, el("span", {
        text: t("Long run: a deadline, a checkpoint after every step, resumed after a restart once checked again") })]),
      hours]) : null,
      el("button.agm-button.primary", { type: "submit", text: t("Create the project") })]);
  }

  // ---------------------------------------------------------------- actions

  /** @param {Set<string>} set @param {string} key */
  flip(set, key) { if (set.has(key)) set.delete(key); else set.add(key); }

  /** @param {string} id */
  async toggle(id) {
    this.flip(this.expanded, id);
    if (this.expanded.has(id) && !this.details.has(id)) {
      try {
        this.details.set(id, await this.client.request(`${PROJECTS_ROUTE}/${id}`));
      } catch (_) { /* the next look tries again */ }
    }
    this.changed();
  }

  /** @param {string} id @param {string} action @param {any} [body] */
  async act(id, action, body = {}) {
    try {
      const detail = await this.client.request(`${PROJECTS_ROUTE}/${id}/${action}`, { method: "POST", body });
      if (detail?.id) this.details.set(id, detail);
      if (action === "run") showToast(t("The project runs: done tasks are never run again"));
      if (action === "checks") showToast(t("Checking: the project's tests run on exactly this combination"));
      if (action === "cancel") showToast(t("The long run is cancelled: it never resumes by itself"));
    } catch (error) {
      showToast(String(/** @type {any} */ (error)?.message || error), { error: true });
    }
    await this.load();
    this.changed();
  }

  /** @param {any} detail @param {boolean} [unverified] */
  async apply(detail, unverified = false) {
    await applyPatch(detail, this, unverified);
  }

  /** @param {any} body */
  async create(body) {
    try {
      const detail = await this.client.request(PROJECTS_ROUTE, { method: "POST", body });
      this.creating = false;
      this.formNode = null;
      if (detail?.id) {
        this.details.set(detail.id, detail);
        this.expanded.add(detail.id);
      }
    } catch (error) {
      showToast(String(/** @type {any} */ (error)?.message || error), { error: true });
    }
    await this.load();
    this.changed();
  }
}
