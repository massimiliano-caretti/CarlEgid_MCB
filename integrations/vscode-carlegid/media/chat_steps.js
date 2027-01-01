/**
 * Chat webview, the tool steps of an answer as a work log, like the browser's (interface/js/components/tool_step.js):
 *
 *   ● Run the tests in tests/unit/x.py   uv run pytest -q tests/unit/x.py      [Tests failed]   125 lines · 32 s
 *     AssertionError: values differ                                             (the error line, failed steps only)
 *
 * The dot says the state (running: blinking; done: green; failed or tests failed: red), the title what the step does
 * (lib/tool_step_text.js describeStep, a byte-identical copy of the browser's: from the call, no model call; else the
 * verb of lib/tool_rows.js), then the call's main argument when the title does not already say it, the outcome badge,
 * the output's lines and the duration (live: ticking on one shared 1 s clock; a stored chat: from the saved times,
 * none under 1 s).
 *
 * P: a coding turn has hundreds of steps and most are never opened, so the detail of a step (the IN / OUT box, the
 * output) is built only when it is first opened, and the output is only read for what the row says (its tail).
 * Rows of files and edits open a tab beside the chat when clicked; an edit shows its diff at once. Three or more
 * reading / searching steps in a row fold into one group row ("Read 4 files · 2 searches"); an answer with two or
 * more steps gets Expand all / Collapse all beside its Copy button.
 *
 * Part of the chat webview script: media/chat_base.js ... chat_turns.js, chat_steps.js ... chat.js are loaded in
 * this order (lib/webview_scripts.js) and share one global scope.
 */

"use strict";

const S = window.CarlEgidToolStepText;
// Rows that open a tab beside the chat when clicked (the file, or the diff of the edit); the others unfold in place
const TAB_TOOLS = new Set(["read_file", "list_directory", "list_files", "open_project", "edit_file", "multi_edit", "write_file"]);
const STEP_TICK_MS = 1000;
const TOGGLE_MIN_STEPS = 2;           // Expand all / Collapse all under an answer with this many steps or more
const runningSteps = new Set();       // live rows still running and on screen: one clock redraws their duration
let stepClock = null;

function tickSteps() {
  for (const row of runningSteps) {
    if (!row.isConnected) { runningSteps.delete(row); continue; }      // the chat was drawn again meanwhile
    drawStepMeta(row);
  }
  if (!runningSteps.size) stopStepClock();
}

function stopStepClock() {
  clearInterval(stepClock);
  stepClock = null;
}

/** @param when an ISO time, a Date or epoch ms (a stored message's created_at); null when unknown */
function timeOf(when) {
  if (when === null || when === undefined || when === "") return null;
  const value = when instanceof Date ? when.getTime() : typeof when === "number" ? when : Date.parse(String(when));
  return Number.isFinite(value) ? value : null;
}

/** "Wrote 12 lines" / "Added 3 lines, removed 1" of a diff. */
function diffCounts(name, view) {
  const counts = C.diffStats(view.files);
  return name === "write_file" ? t("Wrote {added} lines", counts) : t("Added {added} lines, removed {removed}", counts);
}

function openToolTab(row) {
  vscode.postMessage({ type: "openTool", name: row.call.name, args: row.call.args,
    state: row.classList.contains("running") ? "running" : "done", output: row.call.output || "" });
}

function live(name) {
  return ["edit_file", "multi_edit", "write_file"].includes(name);
}

/**
 * A tool call as one row of the work log. options.live: a step of the running turn (its duration ticks);
 * options.startedAt: the time of a stored call.
 */
function toolRow(name, args, { live: running = false, startedAt = null } = {}) {
  const current = currentTurn();
  flushAnswer();
  current.answer = null;                         // text after the tool goes below it
  const call = args || {};
  const tab = TAB_TOOLS.has(name);
  const { verb, detail } = T.title(name, call, setup.workspace || "");
  const row = el("details", `tool running${tab ? " opens-tab" : ""}`);   // tool rows: no time stamp
  row.call = { name, args: call, output: "" };
  const view = C.toolCodeView(name, call);
  const diffView = asDiffView(view);
  row.step = { view, diffView, started: timeOf(startedAt) ?? Date.now(), finished: null, live: running, result: null,
    built: false, badge: el("span", "tool-badge"), meta: el("span", "tool-meta"), error: el("div", "tool-error") };
  const summary = el("summary");
  const head = el("div", "tool-head");
  const described = S ? S.describeStep(name, call) : null;
  const title = described ? t(described.template, described.params || undefined) : verb;
  head.append(el("span", "dot"), el("span", "verb", title));
  if (detail && !(described && title.includes(detail))) head.append(el("span", `arg${tab ? " file" : ""}`, detail));
  if (described) head.title = detail ? `${verb} ${detail}` : verb;      // the tool and its argument, as before
  if (name === "arena" && (!call.action || call.action === "run")) {
    const attempts = Number(call.attempts) || 0;
    const badge = el("span", "arena-badge", attempts ? t("Arena · {count} attempts", { count: attempts }) : t("Arena"));
    badge.title = t("Several complete attempts at the task, each in an isolated copy of the project; nothing is applied until you choose");
    head.append(badge);
  }
  row.step.badge.hidden = true;
  row.step.error.hidden = true;
  head.append(row.step.badge, row.step.meta);
  const result = el("div", "tool-result");
  summary.append(head, row.step.error, result);
  if (tab) {
    summary.title = live(name) ? t("Open the diff beside the chat") : t("Open the file beside the chat");
    summary.addEventListener("click", (event) => {
      event.preventDefault();                     // a tab instead of folding: clickable while it runs too
      openToolTab(row);
    });
  }
  row.append(summary);
  if (diffView) {
    result.textContent = diffCounts(name, diffView);
    row.codeBlock = diffBlock(diffView);
    row.append(row.codeBlock);
    row.open = true;                              // an edit shows its diff at once
    row.step.built = true;
  }
  row.addEventListener("toggle", () => { if (row.open) buildStep(row); });
  appendStep(current, row, name);
  if (running) {
    runningSteps.add(row);
    stepClock = stepClock || setInterval(tickSteps, STEP_TICK_MS);
  }
  drawStepMeta(row);
  return row;
}

/** One line of the IN / OUT box: the label (a click: the whole text in a tab beside the chat) and the text. */
function ioLine(row, label, kind, text) {
  const { view } = row.step;
  const node = el("div", `io-line io-${kind}`);
  const button = el("button", "io-label", label);
  button.type = "button";
  button.title = kind.startsWith("in") ? t("Open the input in a tab") : t("Open the full output in a tab");
  const openTab = (event) => {
    event.preventDefault();
    event.stopPropagation();
    vscode.postMessage({ type: "openTool", name: row.call.name, args: row.call.args, part: kind.startsWith("in") ? "in" : "out",
      state: row.classList.contains("running") ? "running" : "done", output: row.call.output || "", input: T.inputText(row.call.name, row.call.args) });
  };
  button.addEventListener("click", openTab);
  const body = el("pre", "io-text");
  body.title = button.title;
  if (kind === "in" && view && view.kind === "command" && text === view.code) highlightInto(body, text, view.language);
  else if (kind.startsWith("out")) ansiInto(body, text);
  else body.textContent = text;
  // No scrollbar inside the box: a click opens the whole text in a tab (selecting text does not)
  body.addEventListener("click", (event) => {
    const selection = window.getSelection && window.getSelection();
    if (selection && !selection.isCollapsed && body.contains(selection.anchorNode)) { event.preventDefault(); return; }
    openTab(event);
  });
  node.append(button, body);
  requestAnimationFrame(() => body.classList.toggle("whole", body.scrollHeight <= body.clientHeight + 1));
  return node;
}

/** The OUT line, or the folded output of a file row: the start of the output (the whole text in a tab). */
function stepOutput(row) {
  const { name } = row.call;
  const { output, ok } = row.step.result;
  const info = T.result(name, output, ok);
  if (!info.output) return;
  if (row.io) {
    const more = info.more ? `\n… ${t("… {count} more lines", { count: info.more })}` : "";
    row.io.append(ioLine(row, "OUT", ok === false ? "out failed" : "out", info.output + more));
    const changed = C.resultDiff(name, output, ok);       // a harness run's diff, drawn like an edit's
    if (changed && !row.codeBlock) row.append(row.codeBlock = diffBlock(C.resultDiffView(changed)));
  } else if (!row.codeBlock) {
    const pre = el("pre", "tool-output");
    ansiInto(pre, info.output);
    row.append(pre);
    if (info.more) row.append(el("div", "muted more", t("… {count} more lines", { count: info.more })));
  }
}

/** The detail of a step, built once, when it is first opened: the IN / OUT box (or the output of a file row). */
function buildStep(row) {
  const step = row.step;
  if (!step || step.built) return;
  step.built = true;
  if (!TAB_TOOLS.has(row.call.name)) {
    row.io = el("div", "io");
    const input = T.inputText(row.call.name, row.call.args);
    if (input) row.io.append(ioLine(row, "IN", "in", input));
    row.append(row.io);
  }
  if (step.result) stepOutput(row);
}

function finishToolRow(row, name, output, ok, finishedAt) {
  if (!row || !row.step) return;
  const text = String(output == null ? "" : output);
  const step = row.step;
  row.call.output = text;
  step.result = { output: text, ok };
  step.finished = timeOf(finishedAt) ?? Date.now();
  runningSteps.delete(row);
  // The badge and the error line, read from the output (its tail): a command that ran but whose tests failed is red
  const badge = S ? S.outcomeBadge(name, text, ok !== false) : null;
  const failed = ok === false || Boolean(badge && badge.tone === "danger");
  setStepState(row, failed);
  step.badge.hidden = !badge;
  if (badge) {
    step.badge.className = `tool-badge ${badge.tone}`;
    step.badge.textContent = t(badge.template, badge.params || undefined);
  }
  const line = failed && S ? S.failureLine(text) || (ok === false ? T.firstLine(S.resultBody(text).body) : "") : "";
  step.error.hidden = !line;
  step.error.textContent = line;
  // The result of an edit carries the real diff (line numbers of the file): it replaces the one from the arguments
  const files = ok !== false && step.diffView && row.codeBlock ? C.resultDiff(name, text) : null;
  if (files) {
    const path = files.length === 1 ? files[0].path : "";
    const next = { kind: "diff", numbered: true, files, path, language: C.languageFromPath(path) };
    row.codeBlock.update(next);
    row.querySelector(".tool-result").textContent = diffCounts(name, next);
  }
  if (step.built && !step.diffView) stepOutput(row);
  drawStepMeta(row);
}

function setStepState(row, failed) {
  row.classList.remove("running", "done", "failed");
  row.classList.add(failed ? "failed" : "done");
  if (row.group) refreshGroup(row.group);
}

/** "125 lines · 32 s": the output's lines once known; the duration ticks while a live step runs. */
function drawStepMeta(row) {
  const step = row.step;
  const parts = [];
  if (step.result && S) {
    const lines = S.countLines(S.resultBody(step.result.output).body);
    parts.push(lines === 1 ? t("1 line") : lines ? t("{count} lines", { count: lines }) : t("No output"));
  }
  const end = step.finished ?? (step.live ? Date.now() : null);
  // stored times have whole seconds: a redrawn step under 1 s shows no duration rather than a wrong one
  if (S && end !== null && end >= step.started && (step.live || end - step.started >= 1000)) {
    parts.push(S.formatStepDuration(end - step.started));
  }
  const text = parts.join(" · ");
  if (step.meta.textContent !== text) step.meta.textContent = text;
}

/** The turn is over (or stopped): the steps still running stop ticking, their dot stops blinking. */
function settleSteps() {
  const now = Date.now();
  for (const row of runningSteps) {
    row.step.finished = now;
    row.classList.remove("running");
    drawStepMeta(row);
    if (row.group) refreshGroup(row.group);
  }
  runningSteps.clear();
  stopStepClock();
}

// ------------------------------------------------------------------ groups of reading steps

/**
 * A row joins the turn: three or more reading / searching steps in a row (nothing else between them) fold into one
 * group row; any other step, text or reasoning ends the run.
 */
function appendStep(current, row, name) {
  current.steps = (current.steps || 0) + 1;
  const kind = S ? S.GROUP_KINDS[name] : null;
  const run = current.stepRun;
  const last = current.body.lastElementChild;
  const continues = Boolean(kind && run && last && (last === run.group || last === run.rows[run.rows.length - 1]));
  if (!continues) {
    current.body.append(row);
    current.stepRun = kind ? { rows: [row], group: null } : null;
    return;
  }
  run.rows.push(row);
  if (run.group) {
    run.group.stepsBox.append(row);
    row.group = run.group;
    refreshGroup(run.group);
    return;
  }
  current.body.append(row);
  if (run.rows.length >= S.GROUP_MIN) run.group = stepGroup(current, run.rows);
}

/** The group row of consecutive reading steps ("Read 4 files · 2 searches"): its dot follows its steps. */
function stepGroup(current, rows) {
  const group = el("details", "tool tool-group done");
  const head = el("div", "tool-head");
  group.titleNode = el("span", "verb");
  head.append(el("span", "dot"), group.titleNode);
  const summary = el("summary");
  summary.append(head);
  group.stepsBox = el("div", "tool-group-steps");
  group.append(summary, group.stepsBox);
  group.rows = rows;
  current.body.insertBefore(group, rows[0]);
  for (const row of rows) {
    group.stepsBox.append(row);
    row.group = group;
  }
  refreshGroup(group);
  return group;
}

function refreshGroup(group) {
  group.titleNode.textContent = S.groupParts(group.rows.map((row) => row.call.name))
    .map((part) => t(part.template, part.params || undefined)).join(" · ");
  const has = (name) => group.rows.some((row) => row.classList.contains(name));
  group.classList.remove("running", "done", "failed");
  group.classList.add(has("running") ? "running" : has("failed") ? "failed" : "done");
}

/** Beside the Copy button of an answer with two or more steps: opens every step (each builds its detail then). */
function addStepsToggle(current) {
  if (!current || (current.steps || 0) < TOGGLE_MIN_STEPS || current.stepsToggle) return;
  const button = iconButton("chevronDown", t("Expand all"), () => {
    const open = !button.classList.contains("steps-open");
    current.body.querySelectorAll(".tool").forEach((row) => { row.open = open; });
    button.classList.toggle("steps-open", open);
    button.title = open ? t("Collapse all") : t("Expand all");
    button.setAttribute("aria-label", button.title);
  }, "steps-toggle");
  current.root.append(button);
  current.stepsToggle = button;
}
