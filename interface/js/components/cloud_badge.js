// @ts-check
/**
 * The cloud step of a coding turn (engine/agents/strategy/cloud_step/, off by default: agent.escalation_cloud).
 *
 *  showCloudBadge(body, info)  the badge at the top of the answer, from the turn statistics' "cloud" part: the most
 *                              important fact first ("This turn used the cloud", or why it was skipped), then the
 *                              model, why it escalated, the tokens, the cost and today's spend against the budget
 *  renderCloudCard(card)       one request of the step (attachment kind "expert_call", role "cloud_step"): what was
 *                              sent (masked), where, the tokens and the cost; collapsed by default, text only
 * Words and icons together (never a colour alone); the icons are hidden from screen readers, the badge is a labelled
 * note. Its entrance glow stops under reduced motion (activity.css).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { formatTokens } from "./activity_line.js";

const WHY = {
  reset: mark("a strategy reset did not solve the problem"),
  verification: mark("the verification failed {count} times"),
  stalled: mark("{count} steps without progress"),
};
const SKIPPED = {
  never_leaves: mark("this chat never leaves this computer (set by {where})"),
  budget: mark("today's cloud budget is used up"),
  no_budget: mark("no daily cloud budget is set"),
  no_price: mark("no price is declared for this model"),
  not_set_up: mark("the model is not set up"),
  not_approved: mark("you did not approve it"),
  health: mark("this chat holds health data"),
};
const ENDED = {
  max_steps: mark("then back to {model} after {steps} steps"),
  budget: mark("then back to {model}: today's cloud budget is used up"),
};
const ESTIMATED = mark("Some counts were estimated (never under-counted).");

/** "0.0712 USD" (four decimals under one cent, else two). @param {any} value @param {any} currency */
export function money(value, currency) {
  const amount = Number(value) || 0;
  return `${amount.toFixed(amount > 0 && amount < 0.01 ? 4 : 2)} ${String(currency || "")}`.trim();
}

/** The tokens in and out, in words. @param {any} row */
const tokens = (row) => t("{input} tokens in · {output} tokens out", {
  input: formatTokens(row.input_tokens || 0), output: formatTokens(row.output_tokens || 0) });

/** A cost as text, "≈" when some count was estimated. @param {any} row */
const cost = (row) => `${row.estimated ? "≈ " : ""}${money(row.cost, row.currency)}`;

/** Why the turn went to the cloud, in plain words. @param {any} info */
function whyText(info) {
  const why = info?.why || {};
  const text = WHY[why.code] ? t(WHY[why.code], { count: why.count ?? 0 }) : String(info?.reason || "");
  return why.after ? `${text} · ${t("after the local model {model}", { model: String(why.after) })}` : text;
}

/** Today's spend against the daily budget, as words and a bar (role meter). @param {number} spent @param {any} state */
export function spendMeter(spent, state) {
  const budget = Number(state.budget) || 0;
  const share = budget > 0 ? Math.min(1, spent / budget) : 0;
  const label = t("Today: {spent} of {budget}", { spent: money(spent, state.currency),
    budget: money(budget, state.currency) });
  const fill = el("span.cloud-meter-fill");
  fill.style.width = `${Math.round(share * 100)}%`;
  const bar = el("span.cloud-meter-bar", { role: "meter", "aria-label": label, "aria-valuemin": "0",
    "aria-valuemax": String(budget), "aria-valuenow": String(spent),
    "data-level": share >= 0.9 ? "high" : share >= 0.6 ? "mid" : "low" }, [fill]);
  return el("div.cloud-meter", {}, [bar, el("span.cloud-meter-text", { text: label })]);
}

/** The badge's meter: only when a budget is set and today's spend is known. @param {any} info */
const budgetMeter = (info) => (Number(info?.budget) > 0 && info?.spent_today != null
  ? spendMeter(Number(info.spent_today) || 0, info) : null);

/** The reason a skipped step did not run. @param {any} info */
function skippedText(info) {
  const code = info.outcome;
  return SKIPPED[code] ? t(SKIPPED[code], { where: String(info.where || "") }) : String(code || "");
}

/** The badge's element for one turn's "cloud" part (null: none). @param {any} info */
export function cloudBadge(info) {
  if (!info || !info.state || info.state === "idle") return null;
  const skipped = info.state === "skipped";
  const headline = skipped ? t("Cloud step skipped") : t("This turn used the cloud");
  const sign = skipped ? (info.outcome === "never_leaves" ? "🔒" : "⊘") : "☁";
  const head = el("div.cloud-badge-head", {}, [
    el("span.cloud-badge-icon", { "aria-hidden": "true", text: sign }),
    el("strong.cloud-badge-title", { text: headline }),
    el("code.cloud-badge-model", { text: String(info.model || "") }),
    skipped ? null : el("span.cloud-badge-cost", { text: cost(info), title: info.estimated ? t(ESTIMATED) : null }),
  ]);
  const lines = skipped ? [el("div.cloud-badge-line", { text: t("Why skipped: {why}", { why: skippedText(info) }) })]
    : [el("div.cloud-badge-line", { text: t("Why: {why}", { why: whyText(info) }) }),
      el("div.cloud-badge-line.muted", { text: `${tokens(info)} · ${t("{calls} calls", { calls: info.calls || 0 })}`
      })];
  if (info.state === "ended" && ENDED[info.outcome]) {
    lines.push(el("div.cloud-badge-line.muted", { text: t(ENDED[info.outcome], {
      model: String(info.local_model || ""), steps: info.steps || 0 }) }));
  }
  const summary = [headline, info.model, skipped ? skippedText(info) : money(info.cost, info.currency)];
  return el(`div.cloud-badge.state-${skipped ? "skipped" : "used"}`, { role: "note",
    "aria-label": summary.filter(Boolean).join(" · ") }, [head, ...lines, budgetMeter(info)]);
}

/** Puts, replaces or removes the badge at the top of an answer. @param {HTMLElement} body @param {any} info */
export function showCloudBadge(body, info) {
  const old = body.querySelector(":scope > .cloud-badge");
  const badge = cloudBadge(info);
  if (old && badge) old.replaceWith(badge);
  else if (old) old.remove();
  else if (badge) body.prepend(badge);
}

/** One request of the cloud step, as a collapsed card. @param {any} card @returns {HTMLElement} */
export function renderCloudCard(card) {
  const counted = card?.input_tokens != null;
  const details = el("details.expert-card.cloud-card");
  details.append(el("summary", {}, [
    el("span.cloud-badge-icon", { "aria-hidden": "true", text: "☁" }),
    el("strong", { text: t("Cloud step: {model}", { model: String(card?.model || "") }) }),
    el("span.muted", { text: ` · ${t("call {n}", { n: card?.call ?? 1 })}` }),
    counted ? el("span.muted", { text: ` · ${tokens(card)}` }) : null,
    counted ? el("span.cloud-badge-cost", { text: cost(card) }) : null,
  ]));
  const sent = t("Sent to {endpoint}: {chars} characters, {masked} secrets masked", {
    endpoint: String(card?.endpoint || ""), chars: card?.chars_sent ?? 0, masked: card?.secrets_masked ?? 0 });
  const messages = Array.isArray(card?.messages) ? card.messages : [];
  details.append(el("div.expert-body", {}, [
    el("div.muted", { text: sent }),
    card?.detail ? el("div.muted", { text: t("Why: {why}", { why: String(card.detail) }) }) : null,
    card?.estimated ? el("div.muted", { text: t(ESTIMATED) }) : null,
    el("div.tool-detail-label", { text: card?.whole_request ? t("What was sent")
      : t("What was sent (new since the previous call)") }),
    ...messages.map((message) => el("pre.expert-message", {
      text: `[${String(message?.role || "")}]\n${String(message?.content || "")}` })),
    card?.error ? el("div.tool-detail-label", { text: t("Error") }) : null,
    card?.error ? el("pre.expert-message", { text: String(card.error) }) : null,
  ]));
  return details;
}
