// @ts-check
/**
 * Settings > Programming: the cloud step of the escalation chain (GET /api/system/cloud-step, owner only), and the
 * project dialog's "never leaves this computer" switch.
 *
 *  renderCloudStepSettings(body, client)  the state first, in plain words (ready, or why a stuck turn would not reach
 *                                         the cloud now), then today's spend against the daily budget, the price, the
 *                                         approval and the last days. Read only: the settings live in
 *                                         config/settings.local.yaml (agent.escalation_cloud ... agent.cloud_prices)
 *  neverLeavesField(project)              the project's switch: {element, value()}
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { money, spendMeter } from "./cloud_badge.js";

const PROBLEMS = {
  off: mark("Off: a stuck coding turn stays on the local models (agent.escalation_cloud)."),
  escalation_off: mark("Off: the escalation itself is off (agent.escalation)."),
  no_cloud_model: mark("No cloud model: the last entry of agent.escalation_models must be a remote model."),
  not_set_up: mark("The model is not set up: switch its provider on, with its key, in Settings > Models."),
  no_price: mark("No price is declared for the model (agent.cloud_prices): its cost could not be counted."),
  no_budget: mark("No daily budget is set (agent.cloud_daily_budget): nothing is sent."),
  never_leaves: mark("Nothing leaves this computer (agent.never_leaves): the cloud step is skipped."),
  budget_used: mark("Today's budget is used up: the cloud step waits for tomorrow."),
};
const INTRO = [
  mark("The last step of the escalation chain: a remote model finishes a turn the local models could not."),
  mark("Off by default, within a daily budget; every request is shown, masked and logged.")];
const WHERE_SET = mark("Set in config/settings.local.yaml (agent.escalation_cloud, cloud_daily_budget, cloud_prices).");
const PRICE = mark("{input} / {output} {currency} per million input / output tokens");
const LOCAL_HINT = mark("No cloud step, expert call or remote model for this project's chats, whatever else is set.");

/** One "label: value" row. @param {string} label @param {any} value */
const row = (label, value) => el("div.cloud-settings-row", {}, [el("span.muted", { text: label }),
  el("span", { text: String(value) })]);

/** The last days' spend as small labelled bars. @param {any} state */
function recentDays(state) {
  const days = Array.isArray(state.recent) ? state.recent.slice(0, 7).reverse() : [];
  if (!days.length) return null;
  const top = Math.max(Number(state.budget) || 0, ...days.map((day) => Number(day.spent) || 0)) || 1;
  return el("ul.cloud-days", { "aria-label": t("The last days") }, days.map((day) => {
    const text = `${day.date}: ${money(day.spent, day.currency)}`;
    const bar = el("span.cloud-day-bar", { "aria-hidden": "true" });
    bar.style.height = `${Math.max(4, Math.round(((Number(day.spent) || 0) / top) * 100))}%`;
    return el("li.cloud-day", { title: text }, [bar, el("span.visually-hidden", { text })]);
  }));
}

/** @param {any} state */
function stateView(state) {
  const usable = Boolean(state.usable);
  const today = state.today || {};
  const head = usable ? t("Ready: a stuck coding turn reaches {model} after the local models.", { model: state.model })
    : t(PROBLEMS[state.problem] || mark("Not available now."));
  const price = state.price ? t(PRICE, { input: state.price.input, output: state.price.output,
    currency: state.currency }) : t("none declared");
  const approval = state.approval === "auto" ? t("without asking (still shown and logged)")
    : t("asks before the first call of each turn");
  return el("div.cloud-settings", {}, [
    el(`p.cloud-settings-state.state-${usable ? "ready" : "off"}`, { role: "status" }, [
      el("span.cloud-badge-icon", { "aria-hidden": "true",
        text: usable ? "☁" : state.never_leaves ? "🔒" : "⊘" }),
      el("span", { text: head })]),
    spendMeter(Number(today.spent) || 0, state),
    row(t("Calls today"), `${today.calls || 0} · ${t("{turns} turns", { turns: today.turns || 0 })}`),
    row(t("Model"), state.model || "-"), row(t("Price"), price), row(t("Approval"), approval),
    row(t("Steps on the cloud model"), t("at most {steps}, then back to the local model", { steps: state.max_steps })),
    recentDays(state), el("p.muted", { text: t(WHERE_SET) })]);
}

/** Settings > Programming's "Cloud step" section; returns `body`. @param {HTMLElement} body @param {any} client */
export function renderCloudStepSettings(body, client) {
  const section = el("div", { "aria-busy": "true" });
  body.append(el("h4", { text: t("Cloud step") }), el("p.muted", { text: INTRO.map((text) => t(text)).join(" ") }),
    section);
  client.request("/api/system/cloud-step").then((state) => section.replaceChildren(stateView(state)))
    .catch((error) => section.replaceChildren(el("p.error-box", { text: error.message })))
    .finally(() => section.removeAttribute("aria-busy"));
  return body;
}

/** The project's "never leaves this computer" switch. @param {any} project */
export function neverLeavesField(project) {
  const box = el("input", { type: "checkbox", checked: Boolean(project?.never_leaves) });
  const element = el("div.form-field", {}, [
    el("label.checkbox-row", {}, [box, el("span.cloud-badge-icon", { "aria-hidden": "true", text: "🔒" }),
      t("Never leaves this computer")]),
    el("span.muted", { text: t(LOCAL_HINT) })]);
  return { element, value: () => box.checked };
}
