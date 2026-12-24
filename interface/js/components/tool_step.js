// @ts-check
/**
 * One tool step of an assistant turn (turn_views.js), the same for the live stream and the redrawn history:
 *
 *   ● Run the tests in tests/unit/x.py   run_shell                 [Tests failed]   125 lines · 32 s ›
 *     AssertionError: values differ                                (the error line, failed steps only)
 *
 * The dot says the state (running: pulsing; done: green; failed or tests failed: red; a command that went on in the
 * background: blue and pulsing while it runs, "running in background · 2 min 10 s", then green or red when it ends,
 * components/background_steps.js), the title what the step does
 * (utils/tool_step_text.js describeStep: from the call, no model call; else the tool's readable label), the right side
 * the output's lines and the duration (live: ticking while it runs; history: from the stored times).
 *
 * The detail (the code view of the call, its other arguments, the output) is built only when the step is opened
 * (P: a coding turn has hundreds of steps and most are never opened); a small edit opens by itself, as an IDE shows
 * it. A command's code view folds after COMMAND_ROWS lines ("Show all N lines").
 *
 * Kept for the other modules: details, state (sandbox_badge.js puts its badges before it), name, codeView (null until
 * built), decoration.
 */

import { el, icon } from "../utils/dom.js";
import { actionButton } from "./message_buttons.js";
import { ICONS } from "../utils/icons.js";
import { mark, t } from "../i18n/index.js";
import { CodeRender, OPEN_DIFF_ROWS, diffStatElement, fillToolOutput, renderCodeView, summaryDecoration } from "./code_view.js";
import { backgroundRun, countLines, describeStep, failureLine, formatStepDuration, outcomeBadge, resultBody } from "../utils/tool_step_text.js";

export const COMMAND_ROWS = 3;          // a command's lines shown before "Show all N lines"

/** The steps still running and on screen: one shared clock updates their duration once a second. */
const running = new Set();
let clock = null;

/** @param {ToolStep} step */
function ticking(step) {
  running.add(step);
  clock ||= setInterval(tick, 1000);
}

/** What the meta says of a command in the background, by its task's status ("unknown": not asked yet). */
const BACKGROUND_TEXTS = {
  running: mark("running in background"), unknown: mark("in the background"), exited: mark("ran in the background"),
  failed: mark("ran in the background"), stopped: mark("stopped in the background"), gone: mark("ran in the background"),
};

function tick() {
  for (const step of running) {
    if (!step.details.isConnected) { running.delete(step); continue; }
    step.drawMeta();
  }
  if (!running.size) { clearInterval(clock); clock = null; }
}

/** @param {unknown} when an ISO time, a Date or epoch ms (a stored message's created_at) */
function timeOf(when) {
  if (when === null || when === undefined || when === "") return null;
  const value = when instanceof Date ? when.getTime() : typeof when === "number" ? when : Date.parse(String(when));
  return Number.isFinite(value) ? value : null;
}

/** Stats of a code view's text without drawing it (the collapsed row's "+N −M"). */
function statsOf(view) {
  if (view.kind === "file") return { added: CodeRender.splitLines(view.code).length, removed: 0 };
  if (view.kind === "diff") return CodeRender.diffStats(view.files);
  return { added: 0, removed: 0 };
}

function formatArguments(args) {
  if (!args || typeof args !== "object") return String(args ?? "");
  return Object.entries(args).map(([key, value]) => {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.includes("\n") ? `${key}:\n${text}` : `${key}: ${text}`;
  }).join("\n");
}

export class ToolStep {
  /**
   * @param {{callId: string, name: string, rawArgs: any, agent?: string, label: string, extra?: Node | null,
   *   startedAt?: unknown, live?: boolean, later?: ((element: Element, work: () => void) => void) | null}} options
   *   later: an older turn of a long chat (near_view.js): what the row says is worked out when it nears the view
   */
  constructor({ callId, name, rawArgs, agent, label, extra = null, startedAt, live = false, later = null }) {
    this.callId = callId;
    this.name = name;
    this.rawArgs = rawArgs;
    this.args = CodeRender.normalizeArguments(rawArgs);
    this.view = CodeRender.toolCodeView(name, this.args);
    if (this.view?.kind === "command") this.view = { ...this.view, collapsedRows: COMMAND_ROWS };
    this.codeView = null;
    this.resultFiles = null;
    this.result = null;                                        // {output, ok} once known
    /** @type {{name: string, status: string, ended: number | null} | null} a command that went on in the background */
    this.background = null;
    this.started = timeOf(startedAt) ?? Date.now();
    this.finished = null;
    this.live = live;
    this.later = later;
    this.label = label;
    /** @type {StepGroup | null} */
    this.group = null;
    this.decoration = this.view ? summaryDecoration(this.view, statsOf(this.view)) : null;
    this.state = el("span.tool-state.sr-only", { text: t("running...") });
    this.meta = el("span.tool-meta");
    this.badge = el("span.tool-badge", { hidden: true });
    this.errorLine = el("span.tool-error-line", { hidden: true });
    this.details = el("details.tool-step.running", {}, [
      el("summary", {}, [
        this.title = el("span.tool-title", { text: label }),
        el("span.tool-name", { text: name }),
        this.decoration,
        agent ? el("span.tool-agent", { text: agent }) : null,
        extra,
        this.badge,
        this.meta,
        el("span.tool-chevron", {}, [icon(ICONS.chevronDown)]),
        this.state,
        this.errorLine,
      ]),
    ]);
    this.built = false;
    this.defer(() => this.describe());
    this.details.addEventListener("toggle", () => { if (this.details.open) this.build(); });
    // A small edit is shown open, like an IDE shows it; a long one (or a whole file) stays folded
    if (this.view?.kind === "diff" && CodeRender.viewRows(this.view).length <= OPEN_DIFF_ROWS) this.open();
    if (live) ticking(this);
    this.drawMeta();
  }

  /** Now, or when an older turn nears the view. */
  defer(work) {
    if (this.later) this.later(this.details, work); else work();
  }

  /** The title: what the step does, from its call (the tool's readable label stays as the tooltip). */
  describe() {
    const described = describeStep(this.name, this.args);
    if (!described) return;
    this.title.textContent = t(described.template, described.params || undefined);
    this.title.title = this.label;
  }

  open() {
    this.details.open = true;
    this.build();
  }

  /** The detail: the call's code view (or its arguments), the rest of the arguments, the output. Built once. */
  build() {
    if (this.built) return;
    this.built = true;
    if (this.view) this.codeView = renderCodeView(this.view);
    if (this.resultFiles) this.applyFiles(this.resultFiles);
    const rest = this.view && Object.keys(this.view.rest || {}).length ? el("pre.tool-arguments-rest", { text: formatArguments(this.view.rest) }) : null;
    this.output = el("pre.tool-output", { text: "" });
    if (this.result) fillToolOutput(this.output, this.result.output || "");
    this.details.append(el("div.tool-detail", {}, [
      this.codeView ? null : el("div.tool-detail-label", { text: t("Arguments") }),
      this.codeView ? this.codeView.root : el("pre", { text: formatArguments(this.rawArgs) }),
      rest,
      el("div.tool-detail-label", { text: t("Result") }),
      this.output,
    ]));
  }

  /** The result's own diff (real line numbers) replaces the one built from the arguments. */
  applyFiles(files) {
    if (!this.codeView) {
      this.codeView = renderCodeView(CodeRender.resultDiffView(files));
      this.output?.before(this.codeView.root);
    } else {
      this.codeView.setFiles(files);
    }
  }

  /**
   * @param {{output?: unknown, ok?: boolean, finishedAt?: unknown, client?: any}} result
   *   client: follows a command that went on in the background (components/background_steps.js)
   */
  setResult({ output, ok = true, finishedAt, client }) {
    const text = String(output ?? "");
    this.result = { output: text, ok };
    this.finished = timeOf(finishedAt) ?? Date.now();
    running.delete(this);
    const moved = ok ? backgroundRun(text) : null;
    if (moved) {
      this.background = { name: moved.name, status: this.live ? "running" : "unknown", ended: null };
      this.drawBackground();
      if (client) import("./background_steps.js").then((m) => m.watchBackgroundStep(this, client)).catch(() => {});
    } else {
      this.setState(!ok);
    }
    const files = CodeRender.resultDiff(this.name, text, ok);       // real diff of an edit (or a harness run: added)
    if (files) {
      this.resultFiles = files;
      this.decoration?.querySelector(".diff-stat")?.replaceWith(diffStatElement(CodeRender.diffStats(files)));
      if (this.built) this.applyFiles(files);
    }
    if (this.built && this.output) fillToolOutput(this.output, text);
    this.defer(() => this.outcome());
  }

  /**
   * The state of its background task (GET /api/chat/{id}/background-tasks), null when the engine no longer has it.
   * @param {{status?: string, ended_at?: unknown, exit_code?: number | null} | null} task
   */
  setBackgroundTask(task) {
    const background = this.background;
    if (!background) return;
    background.status = task?.status || "gone";
    background.ended = background.status === "running" ? null : timeOf(task?.ended_at);
    this.drawBackground();
    if (background.status === "failed" && task?.exit_code) {
      this.badge.hidden = false;
      this.badge.className = "tool-badge tool-badge-danger";
      this.badge.textContent = t("Exit code {code}", { code: task.exit_code });
    }
  }

  /** The dot and the ticking of a command in the background. */
  drawBackground() {
    const { status } = /** @type {{status: string}} */ (this.background);
    const on = status === "running" || status === "unknown";
    this.details.classList.remove("running", "ok", "failed", "background");
    this.details.classList.add(on ? "background" : status === "failed" ? "failed" : "ok");
    this.state.textContent = on ? t(BACKGROUND_TEXTS.running) : status === "failed" ? t("error") : t("completed");
    if (status === "running") ticking(this); else running.delete(this);
    this.group?.refresh();
    this.drawMeta();
  }

  /** @param {boolean} failed */
  setState(failed) {
    this.details.classList.remove("running", "ok", "failed");
    this.details.classList.add(failed ? "failed" : "ok");
    this.state.textContent = failed ? t("error") : t("completed");
    this.group?.refresh();
  }

  /** The badge, the error line and the meta of a finished step (read from its output). */
  outcome() {
    const { output: text, ok } = /** @type {{output: string, ok: boolean}} */ (this.result);
    const badge = outcomeBadge(this.name, text, ok);
    const failed = !ok || badge?.tone === "danger";
    if (failed && ok && !this.background) this.setState(true);   // a command that ran but its tests failed
    if (badge) {
      this.badge.hidden = false;
      this.badge.className = `tool-badge tool-badge-${badge.tone}`;
      this.badge.textContent = t(badge.template, badge.params || undefined);
    }
    const line = failed ? failureLine(text) : "";
    this.errorLine.hidden = !line;
    this.errorLine.textContent = line;
    this.drawMeta();
  }

  /** "125 lines · 32 s" (lines once the output is known; the duration ticks while the step runs live). */
  drawMeta() {
    const parts = [];
    if (this.result) {
      const lines = countLines(resultBody(this.result.output).body);
      parts.push(lines === 1 ? t("1 line") : lines ? t("{count} lines", { count: lines }) : t("No output"));
    }
    if (this.background) {
      const { status, ended } = this.background;
      const end = status === "running" ? Date.now() : status === "unknown" ? null : ended ?? this.finished;
      const text = t(BACKGROUND_TEXTS[status] || BACKGROUND_TEXTS.gone);
      parts.push(end !== null && end >= this.started ? `${text} · ${formatStepDuration(end - this.started)}` : text);
      this.meta.textContent = parts.join(" · ");
      return;
    }
    const end = this.finished ?? (this.live ? Date.now() : null);
    // stored times have whole seconds: a redrawn step under 1 s shows no duration rather than a wrong one
    if (end !== null && end >= this.started && (this.live || end - this.started >= 1000)) parts.push(formatStepDuration(end - this.started));
    this.meta.textContent = parts.join(" · ");
  }
}

// ------------------------------------------------------------------ groups of reading steps

/** Steps that only read or search: three or more in a row become one group row ("Read 4 files · 2 searches"). */
export const GROUP_KINDS = {
  read_file: "read", inspect_file: "read", file_outline: "read", fetch_webpage: "read", lookup_api: "read",
  search_code: "search", find_files: "search", recall: "search", search_conversations: "search", web_search: "search",
  list_directory: "list",
};
export const GROUP_MIN = 3;

const GROUP_TEXTS = {
  read: [mark("Read 1 file"), mark("Read {count} files")],
  search: [mark("1 search"), mark("{count} searches")],
  list: [mark("Listed 1 folder"), mark("Listed {count} folders")],
};

/** The group row of consecutive reading steps: its dot follows its steps (running, failed, done). */
export class StepGroup {
  /** @param {ToolStep[]} steps the steps it starts with (moved inside it, in order) */
  constructor(steps) {
    this.steps = [];
    this.title = el("span.tool-title");
    this.body = el("div.tool-group-steps");
    this.details = el("details.tool-step.tool-group.ok", {}, [
      el("summary", {}, [this.title, el("span.tool-meta"), el("span.tool-chevron", {}, [icon(ICONS.chevronDown)])]),
      this.body,
    ]);
    steps[0].details.before(this.details);
    steps.forEach((step) => this.add(step));
  }

  /** @param {ToolStep} step */
  add(step) {
    this.steps.push(step);
    step.group = this;
    this.body.append(step.details);
    this.refresh();
  }

  refresh() {
    const counts = { read: 0, search: 0, list: 0 };
    for (const step of this.steps) counts[GROUP_KINDS[step.name]] += 1;
    this.title.textContent = Object.entries(counts).filter(([, count]) => count)
      .map(([kind, count]) => (count === 1 ? t(GROUP_TEXTS[kind][0]) : t(GROUP_TEXTS[kind][1], { count }))).join(" · ");
    const classes = this.steps.map((step) => step.details.classList);
    const state = classes.some((c) => c.contains("running")) ? "running" : classes.some((c) => c.contains("failed")) ? "failed" : "ok";
    this.details.classList.remove("running", "ok", "failed");
    this.details.classList.add(state);
  }
}

/** Under a turn with two or more steps: one button opens every step (each builds its body then), and closes them again. */
export function stepsToggleButton(root) {
  if (root.querySelectorAll("details.tool-step").length < 2) return null;
  const button = actionButton("chevronDown", t("Expand all"), () => {
    const open = !button.classList.contains("steps-open");
    root.querySelectorAll("details.tool-step").forEach((details) => { details.open = open; });
    button.classList.toggle("steps-open", open);
    const title = open ? t("Collapse all") : t("Expand all");
    button.title = title;
    button.setAttribute("aria-label", title);
  });
  return button;
}
