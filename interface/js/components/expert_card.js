/**
 * External expert call card (engine/agents/strategy/expert_call/, opt-in: agent.expert_calls).
 *
 * Every call to the user's own external endpoint is shown: why it was made, where it went, how many characters left
 * this computer (secrets already masked), the exact messages sent and the reply (or the error). Collapsed by default;
 * everything is rendered as text, never as HTML.
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { renderCloudCard } from "./cloud_badge.js";

// The answer's cloud badge, for turn_views.js (the cloud step's requests are cards of this kind: renderCloudCard)
export { showCloudBadge } from "./cloud_badge.js";

const TRIGGER_LABELS = {
  failure: mark("the fix keeps failing"), stuck: mark("the agent is stuck"), selection: mark("choosing between two attempts"),
  // Remote models per role (agent.expert_roles)
  plan: mark("planning the change (planner role)"), review: mark("final review of the changes (reviewer role)"),
};

/**
 * @param {{trigger, detail?, endpoint, model, messages, reply?, error?, chars_sent, secrets_masked, calls_used, budget}} card
 * @returns {HTMLElement}
 */
export function renderExpertCard(card) {
  if (card?.role === "cloud_step") return renderCloudCard(card);   // the coding turn's cloud step (PC-2.1)
  const trigger = TRIGGER_LABELS[card?.trigger] ? t(TRIGGER_LABELS[card.trigger]) : String(card?.trigger || "");
  const details = el("details.expert-card");
  details.append(el("summary", {}, [
    icon(ICONS.hint),
    el("strong", { text: t("External expert: {model}", { model: String(card?.model || "") }) }),
    el("span.muted", { text: ` ${trigger}` }),
    el("span.muted", { text: ` · ${t("{chars} characters sent, {masked} secrets masked", { chars: card?.chars_sent ?? 0, masked: card?.secrets_masked ?? 0 })}` }),
  ]));
  const messages = Array.isArray(card?.messages) ? card.messages : [];
  details.append(el("div.expert-body", {}, [
    el("div.muted", { text: t("Sent to {endpoint} (call {used} of {budget} in this turn)", {
      endpoint: String(card?.endpoint || ""), used: card?.calls_used ?? 0, budget: card?.budget ?? 0 }) }),
    card?.detail ? el("div.muted", { text: String(card.detail) }) : null,
    el("div.tool-detail-label", { text: t("What was sent") }),
    ...messages.map((message) => el("pre.expert-message", { text: `[${String(message?.role || "")}]\n${String(message?.content || "")}` })),
    el("div.tool-detail-label", { text: card?.error ? t("Error") : t("Reply") }),
    el("pre.expert-message", { text: String(card?.error || card?.reply || "") }),
  ]));
  return details;
}
