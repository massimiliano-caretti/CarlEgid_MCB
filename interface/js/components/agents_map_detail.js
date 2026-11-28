// @ts-check
/**
 * The agents map's two inner views (AGM-1, opened from agents_map.js): an agent's card over the map and its whole
 * transcript. Both are drawn from the engine's detail of the agent (GET /api/chat/{id}/agents/{agent}, then its
 * stream: agent_detail and agent_step) and redrawn whole when it changes; the actions call back into the map.
 *
 *   card        back arrow, status dot and title; "state · kind · model · in the chat / in the background";
 *               who started it; time · tokens · tool calls; its result (or error, or "still working"); the prompt
 *               and the tool calls (N) folded; Open transcript; a message to the agent (when the engine can take
 *               one: its inbox while it works, or the chat's next message for a question it asked / a run kept for
 *               delegate_task continue; otherwise the reason); Stop while it works, Dismiss once it ended
 *   transcript  the same header, then the time line: the prompt, each step's reasoning and words, each tool call
 *               with its description and an IN box and an OUT box (cut, "Show all" expands), live while it runs
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { formatTokens } from "./activity_line.js";
import {
  cardLine, clockOf, isRunning, kindText, outputOf, starterOf, stateText, statusOf, titleOf, toolSteps,
} from "./agents_map_view.js";

/**
 * @typedef {{agent: any, agents: any[], chatTitle: string, now: number, offset: number, expanded: Set<string>,
 *   draft: string, sending: boolean, notice: string}} DetailState
 * @typedef {{back: () => void, transcript: () => void, stop: () => void, dismiss: () => void,
 *   send: (text: string) => void, draft: (text: string) => void, expand: (key: string) => void}} DetailActions
 */

const BACK = "←";

/** The dot, the title and the back arrow. */
function header(state, actions, backLabel) {
  const agent = state.agent;
  return el("div.agm-detail-head", {}, [
    el("button.agm-back", { type: "button", title: backLabel, "aria-label": backLabel, onclick: actions.back, text: BACK }),
    el(`span.agm-dot.${statusOf(agent)}`, { "aria-hidden": "true" }),
    el("h3.agm-detail-title", { text: titleOf(agent) }),
  ]);
}

/** "running · specialist · qwen3.5:9b · in the chat", who started it, time · tokens · tool calls. */
function facts(state) {
  const agent = state.agent;
  const where = agent.background ? t("in the background") : t("in the chat");
  const parts = [stateText(agent), kindText(agent), agent.model || "", where].filter(Boolean);
  return el("div.agm-facts", {}, [
    el("p.agm-fact-line", { text: parts.join(" · ") }),
    el("p.agm-fact-line", { text: t("Started by {who}", { who: starterOf(agent, state.agents, state.chatTitle) }) }),
    el("p.agm-fact-line.agm-fact-time", { text: timeFacts(agent, state.now) }),
  ]);
}

/** "2 min 05 s · 12k tokens · 7 tool calls" (the line the map's clock refreshes). */
export function timeFacts(agent, now) {
  return `${cardLine(agent, now)} · ${t("{count} tool calls", { count: agent.tools || 0 })}`;
}

/** Its result, its error, or that it is still at work. */
function outcome(agent) {
  if (agent.error) return el("div.agm-result.failed", {}, [el("strong", { text: t("Error") }), el("pre", { text: agent.error })]);
  if (agent.result) return el("div.agm-result", {}, [el("strong", { text: t("Result") }), el("pre", { text: agent.result })]);
  const still = isRunning(agent) ? t("Still working: the result appears here when it ends.") : t("It ended without a result.");
  return el("div.agm-result.empty", { text: still });
}

/** A tool call's IN and OUT boxes. */
function toolBoxes(step, state, actions) {
  const key = `${state.agent.id}:${step.n}`;
  const shown = outputOf(step, state.expanded.has(key));
  const out = step.output === null || step.output === undefined
    ? el("p.agm-pending", { text: t("Running…") })
    : el(`pre.agm-box-text${step.ok === false ? ".failed" : ""}`, { text: shown.text || t("(no output)") });
  return el("div.agm-boxes", {}, [
    el("div.agm-box", {}, [el("span.agm-box-label", { text: t("IN") }), el("pre.agm-box-text", { text: step.input || "" })]),
    el("div.agm-box", {}, [
      el("span.agm-box-label", { text: t("OUT") }), out,
      shown.cut ? el("button.agm-link", { type: "button", text: t("Show all"), onclick: () => actions.expand(key) }) : null,
      shown.more ? el("p.agm-note", { text: t("{count} more characters were not kept", { count: shown.more }) }) : null,
    ]),
  ]);
}

function toolTitle(step) {
  const seconds = typeof step.seconds === "number" ? ` · ${step.seconds} s` : "";
  return `${step.name}${step.description && step.description !== step.name ? ` — ${step.description}` : ""}${seconds}`;
}

/** The message box, or why the agent takes none. */
function messageBox(state, actions) {
  const agent = state.agent;
  if (!agent.message) return agent.message_note ? el("p.agm-note", { text: t(agent.message_note) }) : null;   // the engine's English
  const hint = agent.message === "inbox" ? t("It reads your message at its next step.")
    : t("Sent as your next message in the chat: CarlEgid continues this agent with it.");
  const box = el("textarea.agm-message", { rows: 2, value: state.draft, placeholder: t("Write to this agent…"),
    "aria-label": t("Message to this agent"), oninput: (event) => actions.draft(event.target.value) });
  const send = el("button.agm-button.primary", { type: "button", text: t("Send"), disabled: state.sending,
    onclick: () => actions.send(box.value) });
  return el("div.agm-message-row", {}, [box, send, el("p.agm-note", { text: state.notice || hint })]);
}

function actionsRow(state, actions) {
  const agent = state.agent;
  const running = isRunning(agent);
  return el("div.agm-actions", {}, [
    el("button.agm-button", { type: "button", text: t("Open transcript"), onclick: actions.transcript }),
    running && !agent.stopping ? el("button.agm-button.danger", { type: "button", text: t("Stop"), onclick: actions.stop }) : null,
    !running ? el("button.agm-button", { type: "button", text: t("Dismiss"), onclick: actions.dismiss }) : null,
  ]);
}

/** The agent's card over the map. @param {DetailState} state @param {DetailActions} actions */
export function detailCard(state, actions) {
  const agent = state.agent;
  const steps = agent.steps || [];
  const tools = toolSteps(steps);
  const calls = tools.map((step) => el("details.agm-call", {}, [
    el("summary", { text: toolTitle(step) }), toolBoxes(step, state, actions),
  ]));
  return el("section.agm-detail", { "aria-label": titleOf(agent) }, [
    header(state, actions, t("Back to the map")),
    facts(state),
    outcome(agent),
    el("details.agm-fold", {}, [el("summary", { text: t("Prompt") }), el("pre.agm-prompt", { text: agent.prompt || agent.task || "" })]),
    el("details.agm-fold", {}, [
      el("summary", { text: t("Tool calls ({count})", { count: agent.tools || tools.length }) }),
      calls.length ? el("div.agm-calls", {}, calls) : el("p.agm-note", { text: t("No tool call yet.") }),
      agent.steps_dropped ? el("p.agm-note", { text: t("{count} earlier steps were not kept", { count: agent.steps_dropped }) }) : null,
    ]),
    actionsRow(state, actions),
    messageBox(state, actions),
  ]);
}

/** The whole transcript: the prompt, then every step in order, live. @param {DetailState} state @param {DetailActions} actions */
export function transcriptView(state, actions) {
  const agent = state.agent;
  const items = [el("li.agm-step.prompt", {}, [
    el("span.agm-step-time", { text: clockOf(agent.started_at, state.offset) }),
    el("span.agm-step-label", { text: t("Prompt") }),
    el("pre.agm-step-text", { text: agent.prompt || agent.task || "" }),
  ])];
  if (agent.steps_dropped) items.push(el("li.agm-step.gap", { text: t("{count} earlier steps were not kept", { count: agent.steps_dropped }) }));
  for (const step of agent.steps || []) {
    const time = el("span.agm-step-time", { text: clockOf(step.at, state.offset) });
    if (step.kind === "thinking") {
      items.push(el("li.agm-step.thinking", {}, [time, el("span.agm-step-label", { text: t("Reasoning") }),
        step.thinking ? el("pre.agm-step-text.muted", { text: step.thinking }) : null,
        step.text ? el("pre.agm-step-text", { text: step.text }) : null]));
    } else {
      items.push(el(`li.agm-step.tool${step.ok === false ? ".failed" : ""}`, {}, [time,
        el("span.agm-step-label", { text: toolTitle(step) }), toolBoxes(step, state, actions)]));
    }
  }
  if (!isRunning(agent)) items.push(el("li.agm-step.end", {}, [el("span.agm-step-label", { text: stateText(agent) }), outcome(agent)]));
  else items.push(el("li.agm-step.live", { text: t("Working… new steps appear here as they happen.") }));
  return el("section.agm-transcript", { "aria-label": t("Transcript of {name}", { name: titleOf(agent) }) }, [
    header(state, actions, t("Back to the agent")),
    facts(state),
    el("ol.agm-timeline", {}, items),
    el("p.agm-note", { text: t("{tokens} tokens processed", { tokens: formatTokens(agent.tokens) }) }),
  ]);
}
