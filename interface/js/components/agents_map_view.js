// @ts-check
/**
 * Pure helpers of the agents map (AGM-1, agents_map.js): the tree of the agents, their status, the card lines, the
 * merge of the stream's updates, and the transcript's cut outputs. No DOM here; the texts come translated through
 * t() of the caller's catalog (i18n/pages/agents_map).
 */

import { mark, t } from "../i18n/index.js";
import { formatDuration, formatTokens } from "./activity_line.js";
import { KIND_TEXTS, STATE_TEXTS } from "./agents_badge.js";

export const OUTPUT_SHOWN = 600;            // characters of a tool's output shown before "Show all"

const ENDED = new Set(["finished", "failed", "stopped", "waiting"]);
const MORE_STATES = {
  finished: mark("finished"),
  failed: mark("failed"),
  stopped: mark("stopped"),
  waiting: mark("waiting for your answer"),
  stopping: mark("stopping"),
};

/** @typedef {{id: string, parent?: string, name?: string, kind?: string, title?: string, task?: string,
 *   state?: string, started_at?: number, ended_at?: number|null, model?: string, tokens?: number, tools?: number,
 *   background?: boolean, stopping?: boolean, result?: string, error?: string, steps?: any}} Agent */

/** @param {Agent} agent */
export function isRunning(agent) {
  return !ENDED.has(String(agent?.state || ""));
}

/** The dot's class: running, waiting, finished, failed, stopped, stopping or queued. @param {Agent} agent */
export function statusOf(agent) {
  const state = String(agent?.state || "");
  if (agent?.stopping && isRunning(agent)) return "stopping";
  if (state === "queued" || state === "starting") return "queued";
  if (ENDED.has(state)) return state;
  return "running";
}

/** The state in words. @param {Agent} agent */
export function stateText(agent) {
  const status = statusOf(agent);
  const state = String(agent?.state || "");
  const known = status === "stopping" ? MORE_STATES.stopping : STATE_TEXTS[state] || MORE_STATES[state];
  return known ? t(known) : state;
}

/** The kind in words. @param {Agent} agent */
export function kindText(agent) {
  const kind = String(agent?.kind || "");
  return KIND_TEXTS[kind] ? t(KIND_TEXTS[kind]) : kind;
}

/** Seconds the agent has worked (until its end), against the engine's clock. @param {Agent} agent @param {number} now */
export function elapsedOf(agent, now) {
  const end = agent?.ended_at || now;
  return Math.max(0, Number(end || 0) - Number(agent?.started_at || 0));
}

/** "2 min 05 s · 12k tokens". @param {Agent} agent @param {number} now */
export function cardLine(agent, now) {
  return `${formatDuration(elapsedOf(agent, now))} · ${t("{tokens} tokens used", { tokens: formatTokens(agent?.tokens) })}`;
}

/** The card's title: its short title, else its name. @param {Agent} agent */
export function titleOf(agent) {
  return String(agent?.title || agent?.task || agent?.name || agent?.kind || agent?.id || "");
}

/**
 * The tree: the agents whose parent is not on the map hang from the root; each list in starting order.
 * @param {Agent[]} agents
 * @returns {{roots: Agent[], children: Map<string, Agent[]>}}
 */
export function treeOf(agents) {
  const ordered = [...agents].sort((a, b) => Number(a.started_at || 0) - Number(b.started_at || 0));
  const known = new Set(ordered.map((agent) => agent.id));
  const children = new Map();
  const roots = [];
  for (const agent of ordered) {
    const parent = agent.parent && known.has(agent.parent) && agent.parent !== agent.id ? agent.parent : "";
    if (!parent) roots.push(agent);
    else children.set(parent, [...(children.get(parent) || []), agent]);
  }
  return { roots, children };
}

/**
 * The map's list after an update of the stream: changed agents replaced (or added), the others kept.
 * @param {Agent[]} agents @param {Agent[]} updates
 */
export function mergeAgents(agents, updates) {
  const byId = new Map(agents.map((agent) => [agent.id, agent]));
  for (const update of updates || []) {
    if (update?.id) byId.set(update.id, { ...(byId.get(update.id) || {}), ...update });
  }
  return [...byId.values()];
}

/** A step into the transcript's list (a completed tool call replaces its pending one, by number). */
export function mergeStep(steps, step) {
  const index = steps.findIndex((known) => known.n === step.n);
  if (index < 0) return [...steps, step].sort((a, b) => a.n - b.n);
  const next = [...steps];
  next[index] = step;
  return next;
}

/** The tool calls among the steps. */
export function toolSteps(steps) {
  return (steps || []).filter((step) => step.kind === "tool");
}

/**
 * The output of a tool as shown: cut at OUTPUT_SHOWN unless expanded; `more`: characters left out by the engine.
 * @param {any} step @param {boolean} expanded
 */
export function outputOf(step, expanded) {
  const text = step?.output === null || step?.output === undefined ? "" : String(step.output);
  const cut = !expanded && text.length > OUTPUT_SHOWN;
  const kept = text.endsWith("…") ? text.length - 1 : text.length;
  return { text: cut ? `${text.slice(0, OUTPUT_SHOWN)}…` : text, cut, more: Math.max(0, Number(step?.output_chars || 0) - kept) };
}

/** HH:MM:SS of an engine time (seconds), shifted by the browser-engine clock offset. */
export function clockOf(seconds, offset = 0) {
  if (!seconds) return "";
  const date = new Date((Number(seconds) + offset) * 1000);
  return [date.getHours(), date.getMinutes(), date.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}

/** The "started by" name: the parent agent's title, else the chat. @param {Agent} agent @param {Agent[]} agents */
export function starterOf(agent, agents, chatTitle) {
  const parent = agent?.parent ? agents.find((known) => known.id === agent.parent) : null;
  return parent ? titleOf(parent) : chatTitle;
}
