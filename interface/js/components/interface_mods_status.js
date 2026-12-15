// @ts-check
/**
 * The status-line segments of the interface mods (RG-9, engine/assistant/interface_mods/status.py): one short line of
 * plain text in the top bar (div#mod-status, after the bar's spacer), never in, under or over the message box, and
 * not shown when the bar has no room (css/dialogs.css). Each enabled segment is a template over a fixed list of values
 * the interface already holds; the filled-in text is written as text (textContent), never as markup.
 *
 *   model    the model of the chat's last answer (the chat events), else the one chosen (preferences.model)
 *   tokens   the open chat's tokens in the context (appState.contextUsage, the context meter's own value)
 *   context  the same in percent of the model's window
 *   time     HH:MM          date   YYYY-MM-DD
 *   branch   the git branch of the open chat's code project (read once per chat and at the end of each turn, only
 *            while a segment shows it)
 *   agents   the agents running in the open chat's turn (the "agents" chat events, as the Agents-L count)
 *   todos    the open "To do for you" items (appState.todoCount, the sidebar badge's own value)
 *
 * No poller per segment: every change (a chat event, a state key, the minute changing) asks for one shared tick, at
 * most one draw every THROTTLE_MS for all the segments together; the clock is one timer to the next minute, only
 * while a segment shows the time or the date and the page is visible. A draw only writes the texts that changed.
 *
 *  VALUES, MAX_SEGMENTS, MAX_TEMPLATE      the fixed list (status.py VALUES), segments shown at once, a template's size
 *  renderTemplate(template, values)        the line's text: each {value} filled in ("–" when not known yet), capped
 *  currentValues()                         the values now
 *  showStatus(client, mods)                the line holds the enabled segments of `mods` (none: the line goes)
 *  drawStatus()                            draws now (the tick's work; tests measure it)
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { formatTokens } from "./activity_line.js";
import { observeChatEvents } from "./status_bar.js";

export const VALUES = ["model", "tokens", "context", "time", "date", "branch", "agents", "todos"];
export const MAX_SEGMENTS = 3;
export const MAX_TEMPLATE = 120;
const MAX_VALUE = 40;
const MAX_TEXT = 160;
const THROTTLE_MS = 500;
const LINE_ID = "mod-status";
const PLACEHOLDER = new RegExp(`\\{(${VALUES.join("|")})\\}`, "g");
const CONTROL = /[\u0000-\u001f\u007f\u2028\u2029]/g;
const UNKNOWN = "–";

/** @type {{name: string, title: string, template: string, names: Set<string>}[]} */
let segments = [];
/** @type {any} */
let engine = null;
const live = { model: "", agents: 0, branch: "", branchFor: /** @type {string | null} */ (null) };
let listening = false;
/** @type {ReturnType<typeof setTimeout> | null} */
let pending = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let clock = null;
let lastDraw = 0;

const pad = (/** @type {number} */ value) => String(value).padStart(2, "0");

/** A template the engine would keep (a second guard: the engine checked it already). @param {any} template */
function valid(template) {
  return typeof template === "string" && template.length > 0 && template.length <= MAX_TEMPLATE
    && !/[\u0000-\u001f\u007f\u2028\u2029<>]/.test(template);
}

/** @param {string} template @param {Record<string, string>} values */
export function renderTemplate(template, values) {
  const text = String(template || "").replace(PLACEHOLDER, (_, name) => {
    const value = String(values[name] ?? "").replace(CONTROL, " ").trim();
    return value ? (value.length > MAX_VALUE ? `${value.slice(0, MAX_VALUE - 1)}…` : value) : UNKNOWN;
  }).replace(CONTROL, " ");
  return text.length > MAX_TEXT ? `${text.slice(0, MAX_TEXT - 1)}…` : text;
}

/** @returns {Record<string, string>} */
export function currentValues() {
  const usage = appState.get("contextUsage");
  const model = live.model || appState.get("preferences")?.model || "";
  const todos = appState.get("todoCount");
  const now = new Date();
  const measured = usage && Number(usage.window) > 0;
  return {
    model: model === "auto" ? t("Auto") : String(model),
    tokens: measured ? formatTokens(usage.used) : "",
    context: measured ? `${Math.min(100, Math.round((Number(usage.used) / Number(usage.window)) * 100))}%` : "",
    time: `${pad(now.getHours())}:${pad(now.getMinutes())}`,
    date: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`,
    branch: live.branch,
    agents: String(live.agents),
    todos: todos == null ? "" : String(todos),
  };
}

const shows = (/** @type {string} */ name) => segments.some((segment) => segment.names.has(name));

function reducedMotion() {
  return document.documentElement.dataset.motion === "reduce"
    || Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

export function drawStatus() {
  lastDraw = Date.now();
  const line = document.getElementById(LINE_ID);
  if (!line || !segments.length) return;
  const values = currentValues();
  const still = reducedMotion();
  for (const span of Array.from(line.children)) {
    const segment = segments.find((item) => item.name === /** @type {HTMLElement} */ (span).dataset.mod);
    if (!segment) continue;
    const text = renderTemplate(segment.template, values);
    if (span.textContent === text) continue;
    const first = span.textContent === "";
    span.textContent = text;
    /** @type {HTMLElement} */ (span).title = `${segment.title}: ${text}`;
    if (!first && !still) span.animate?.([{ opacity: 0.55 }, { opacity: 1 }], { duration: 360, easing: "ease-out" });
  }
}

/** The shared tick: one draw for every change of the last THROTTLE_MS. */
function schedule() {
  if (!segments.length || pending) return;
  pending = setTimeout(() => { pending = null; drawStatus(); }, Math.max(0, THROTTLE_MS - (Date.now() - lastDraw)));
}

function armClock() {
  if (clock) clearTimeout(clock);
  clock = null;
  if (!segments.length || !(shows("time") || shows("date")) || document.visibilityState === "hidden") return;
  const now = new Date();
  clock = setTimeout(() => { clock = null; schedule(); armClock(); }, (60 - now.getSeconds()) * 1000 - now.getMilliseconds() + 50);
}

async function loadBranch() {
  const id = appState.get("currentConversationId");
  if (!shows("branch") || !engine || live.branchFor === id) return;
  live.branchFor = id;
  if (!id || !appState.get("currentConversation")?.code_folder) {
    live.branch = "";
    schedule();
    return;
  }
  let branch = "";
  try {
    const state = await engine.request(`/api/conversations/${encodeURIComponent(id)}/git`);
    branch = state?.repo ? String(state.branch || t("(detached)")) : "";
  } catch (_) { /* no repository, or the engine is busy: nothing shown */ }
  if (appState.get("currentConversationId") !== id) return;
  live.branch = branch;
  schedule();
}

/** Every chat event (status_bar.js observeChatEvents): the model of the answer, the running agents, a turn's end. */
function observe(/** @type {any} */ event) {
  if (event?.type === "message_start" && event.model) live.model = String(event.model);
  else if (event?.type === "agents") {
    live.agents = (Array.isArray(event.agents) ? event.agents : []).filter((agent) => agent && agent.id).length;
  } else if (event?.type === "activity" && event.phase === "done") {
    live.agents = 0;
    live.branchFor = null;                          // a turn may have made or switched a branch
    loadBranch();
  } else return;
  schedule();
}

/** Installed once, the first time a segment is shown; with no segment each of them returns at once. */
function listen() {
  if (listening) return;
  listening = true;
  observeChatEvents(observe);
  for (const key of ["contextUsage", "todoCount", "preferences"]) appState.on(key, schedule);
  appState.on("currentConversationId", () => {
    Object.assign(live, { model: "", agents: 0, branch: "", branchFor: null });
    loadBranch();
    schedule();
  });
  appState.on("currentConversation", () => loadBranch());
  document.addEventListener("visibilitychange", () => { armClock(); if (document.visibilityState !== "hidden") schedule(); });
}

/** @returns {HTMLElement | null} */
function lineElement() {
  const existing = document.getElementById(LINE_ID);
  if (existing) return existing;
  const spacer = document.querySelector(".topbar .topbar-spacer");
  if (!spacer) return null;
  const line = el(`div.mod-status#${LINE_ID}`, { role: "group", "aria-label": t("Status line of the mods") });
  spacer.after(line);
  return line;
}

/** @param {any} client @param {any[]} mods */
export function showStatus(client, mods) {
  engine = client;
  segments = (mods || []).filter((mod) => mod && mod.kind === "status" && mod.enabled && valid(mod.template))
    .slice(0, MAX_SEGMENTS).map((mod) => ({ name: String(mod.name), title: String(mod.title || mod.name),
      template: mod.template, names: new Set([...mod.template.matchAll(PLACEHOLDER)].map((found) => found[1])) }));
  if (pending) clearTimeout(pending);
  pending = null;
  if (!segments.length) {
    document.getElementById(LINE_ID)?.remove();
    armClock();                                       // stops it
    return;
  }
  const line = lineElement();
  if (!line) return;
  listen();
  line.replaceChildren(...segments.map((segment) => el("span.mod-status-segment", { "data-mod": segment.name })));
  live.branchFor = null;
  loadBranch();
  drawStatus();
  armClock();
}
