/**
 * Plan card (plan mode, "Plan first").
 *
 * With the switch on, CarlEgid explores with read-only tools and answers with a plan
 * (goal, files, steps, risks, verification), saved as an attachment of kind "plan".
 * The card shows it with three actions:
 *   Approve and run  the plan becomes the task of a normal turn (plan mode off for that turn)
 *   Edit plan        the user changes the text (saved on the engine)
 *   Discard          the plan is set aside
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { enhanceCodeBlocks, renderMarkdown } from "../utils/markdown.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

const STATUS_LABELS = {
  pending: mark("Waiting for your approval"),
  approved: mark("Approved"),
  discarded: mark("Discarded"),
};

/** Saves text and/or status of the plan on the engine; returns the updated plan. */
function savePlan(client, plan, fields) {
  return client.request(`/api/plans/${encodeURIComponent(plan.message_id)}/${encodeURIComponent(plan.id)}`,
    { method: "PATCH", body: fields });
}

/**
 * @param {object} plan attachment {id, message_id, text, status}
 * @param {{ client, onApprovePlan?: Function, onOpenCanvas?: Function }} context
 *        without onApprovePlan (e.g. a shared chat) the card is read-only
 */
export function renderPlanCard(plan, context) {
  const state = { ...plan };
  const root = el("div.plan-card");
  const interactive = Boolean(context.onApprovePlan && state.message_id);

  const run = async (button, action) => {
    button.disabled = true;
    try {
      await action();
    } catch (error) {
      showToast(t("Plan not updated: {error}", { error: error.message }), { error: true });
    } finally {
      button.disabled = false;
    }
  };

  const header = () => el("div.plan-card-header", {}, [
    icon(ICONS.plan),
    el("strong", { text: t("Plan") }),
    el(`span.plan-status.status-${state.status || "pending"}`, { text: t(STATUS_LABELS[state.status] || STATUS_LABELS.pending) }),
  ]);

  const showPlan = () => {
    const body = renderMarkdown(state.text || "");
    enhanceCodeBlocks(body, context.onOpenCanvas);
    const actions = el("div.plan-card-actions");
    if (interactive && state.status !== "discarded") {
      const approve = el("button.button.accent", { text: state.status === "approved" ? t("Run again") : t("Approve and run") });
      approve.addEventListener("click", () => run(approve, async () => {
        Object.assign(state, await savePlan(context.client, state, { status: "approved" }));
        showPlan();
        await context.onApprovePlan(state.text);
      }));
      const edit = el("button.button", { text: t("Edit plan"), onclick: () => showEditor() });
      const discard = el("button.button.danger", { text: t("Discard") });
      discard.addEventListener("click", () => run(discard, async () => {
        Object.assign(state, await savePlan(context.client, state, { status: "discarded" }));
        showPlan();
      }));
      actions.append(approve, edit, discard);
    } else if (interactive) {
      const restore = el("button.button", { text: t("Restore the plan") });
      restore.addEventListener("click", () => run(restore, async () => {
        Object.assign(state, await savePlan(context.client, state, { status: "pending" }));
        showPlan();
      }));
      actions.append(restore);
    }
    root.classList.toggle("discarded", state.status === "discarded");
    root.replaceChildren(...[header(), el("div.plan-card-body", {}, [body]), actions.childElementCount ? actions : null].filter(Boolean));
  };

  const showEditor = () => {
    const area = el("textarea.plan-editor", { value: state.text || "", rows: 14, "aria-label": t("Text of the plan") });
    const save = el("button.button.accent", { text: t("Save") });
    save.addEventListener("click", () => run(save, async () => {
      if (!area.value.trim()) { fieldError(area, t("The plan is empty")); return; }
      Object.assign(state, await savePlan(context.client, state, { text: area.value, status: "pending" }));
      showPlan();
    }));
    root.replaceChildren(header(), area, el("div.plan-card-actions", {}, [
      save, el("button.button", { text: t("Cancel"), onclick: () => showPlan() }),
    ]));
    area.focus();
  };

  showPlan();
  return root;
}
