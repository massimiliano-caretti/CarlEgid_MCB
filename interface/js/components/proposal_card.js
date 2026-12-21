/**
 * Proposal card (curated learning, engine/memory/proposals.py).
 *
 *   rule       "Make this a rule? ..." from an implicit correction (undo, revert, "no, not like that"):
 *              Save (becomes a feedback rule), Edit (change the wording, then save), Dismiss
 *   knowledge  an update of the project's engineering knowledge (.carlegid/knowledge.md or CarlEgid.md),
 *              shown as a diff: Save writes the file, Dismiss forgets it; a single entry (decision /
 *              incident) can be edited first
 *   skill      a script that solved the task, proposed as a reusable skill (engine/memory/learning_proposals.py):
 *              Save as a skill (the name can be edited first), Dismiss
 *   workflow   the compact steps of a verified coding turn, proposed as an example for similar requests:
 *              Remember it, Dismiss
 *   recorded_skill  a workflow the owner recorded ("/record-workflow", engine/memory/workflow_recording.py) as a
 *              SKILL.md with placeholders: Save the skill (the name can be edited first; written to the project's
 *              .agents/skills/ or ~/.agents/skills/), Dismiss
 *   shared_label  a short label the self proposes as something the owner and CarlEgid share (a name, a running
 *              joke, a moment, something it already knows of them; engine/memory/shared_labels.py): Keep, Edit, Dismiss
 *   memory_file_deleted  a memory file deleted by hand (memory.memory_files, engine/memory/long_term_memory/files.py):
 *              asked once, Delete the memory or Dismiss (the memory stays and its file is written again)
 *   rule_hook  a saved rule code can check, offered as an automatic check (SG-5, rule_hooks.js): what it will do,
 *              the command field of a "run" hook (typed or confirmed by the user as it is), Make it a check / Keep it
 *              as a sentence; a rule confirmed here shows the next card when the engine offers one (hook_offer)
 *   desktop_note  a note about a program the model proposed with a desk-note line (DESK-13,
 *              engine/tools/desktop/note_commands.py): Keep the note (sent to the model only when CarlEgid works on that
 *              program), Edit, Dismiss; saved by the local owner only
 *   promise_check  a part of a plan together that ended (PI22b; no longer proposed: CarlEgid has no persons):
 *              Kept, Not kept, Dismiss; only this answer counts for trust (PD26), a dismissed card counts nothing
 *
 * A rule whose general version differs from the user's own sentence (engine/memory/correction_learner/generalise.py)
 * shows both, "General rule: ... / Your words: ...", with Keep general / Keep my words / Edit; when the rule is already
 * saved (rule_memory_id: a "from now on..." the user said) the choice rewrites it and there is nothing to dismiss.
 *
 * The state is read from the engine, so a card of an old chat shows what happened to the proposal.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { renderDiff } from "./arena_card.js";
import { showToast } from "./toast.js";
import { ruleHookBody } from "./rule_hooks.js";

const STATUS_TEXT = {
  confirmed: mark("Saved"), dismissed: mark("Dismissed"), expired: mark("Expired: not confirmed in time"),
  withdrawn: mark("No longer proposed (it was a one-off request)"), archived: mark("Archived: never used again"),
};
const KINDS = {
  rule: { title: mark("Make this a rule?"), confirm: mark("Save as a rule"), done: mark("Rule saved"), edit: mark("Edit the rule") },
  knowledge: { title: "", confirm: mark("Write it"), done: mark("Project knowledge updated"), edit: mark("Edit the entry") },
  skill: { title: mark("Save this script as a skill?"), confirm: mark("Save as a skill"), done: mark("Skill saved"), edit: mark("Edit the name of the skill") },
  workflow: { title: mark("Remember how this was done?"), confirm: mark("Remember it"), done: mark("Workflow remembered"), edit: mark("Edit the request") },
  recorded_skill: { title: mark("Save this recorded workflow as a skill?"), confirm: mark("Save the skill"), done: mark("Skill saved"), edit: mark("Edit the name of the skill") },
  shared_label: { title: mark("Keep this as something you two share?"), confirm: mark("Keep it as shared"), done: mark("Kept as something you share"), edit: mark("Edit the label") },
  memory_file_deleted: { title: mark("Its file was deleted: delete this memory too?"), confirm: mark("Delete the memory"), done: mark("Memory deleted"), edit: "" },
  rule_hook: { title: mark("Make this rule an automatic check?"), confirm: mark("Make it a check"), done: mark("Automatic check installed"), edit: "", dismiss: mark("Keep it as a sentence") },
  desktop_note: { title: mark("Keep this note for the program?"), confirm: mark("Keep the note"), done: mark("Note kept"), edit: mark("Edit the note") },
  promise_check: { title: mark("Was this promise kept?"), confirm: mark("Kept"), broken: mark("Not kept"), done: mark("Thank you: noted"), edit: mark("Edit") },
};

function knowledgeTitle(proposal, attachment) {
  if (proposal?.init) return t("Write this draft of {file}?", { file: proposal.target_label || "CarlEgid.md" });
  return proposal?.section && proposal.section !== "all"
    ? t("Add to the project knowledge ({section})?", { section: proposal.section })
    : t("Update the project knowledge ({file})?", { file: proposal?.target_label || attachment.target_label || "" });
}

/** What the proposal would save, folded: the knowledge diff, the script of a skill, the steps of a workflow. */
function preview(kind, proposal, attachment) {
  const data = proposal || attachment;
  if (kind === "knowledge" && (proposal?.diff || attachment.diff)) {
    const details = el("details.proposal-diff", {}, [el("summary", { text: t("Show the changes") }), renderDiff(proposal?.diff || attachment.diff)]);
    if (proposal?.section === "all") details.open = true;
    return details;
  }
  if (kind === "skill" && data.code) {
    return el("details.proposal-diff", {}, [el("summary", { text: t("Show the script") }), el("pre.proposal-code", { text: data.code })]);
  }
  if (kind === "recorded_skill" && (data.steps?.length || proposal?.skill_md)) {
    return el("details.proposal-diff", {}, [el("summary", { text: t("Show the steps") }),
      el("ol.proposal-steps", {}, (data.steps || []).map((step) => el("li", { text: step }))),
      proposal?.skill_md ? el("pre.proposal-code", { text: proposal.skill_md }) : null]);
  }
  if (kind === "workflow" && data.steps?.length) {
    return el("details.proposal-diff", {}, [el("summary", { text: t("Show the steps") }),
      el("ol.proposal-steps", {}, data.steps.map((step) => el("li", { text: step })))]);
  }
  return null;
}

/** "Rule forwarded to N working agents" (a rule saved while sub-agents of the chat work, engine/agents/delegation/inbox.py). */
export function forwardedText(count) {
  return count === 1 ? t("Rule forwarded to 1 working agent") : t("Rule forwarded to {count} working agents", { count });
}

export function renderProposalCard(attachment, client, onChange) {
  const card = el("div.proposal-card", {}, [el("p.muted", { text: t("Loading...") })]);
  const kind = KINDS[attachment.proposal_kind] ? attachment.proposal_kind : "rule";
  const texts = KINDS[kind];
  const knowledge = kind === "knowledge";
  let hookCommand = () => null;                                  // the command field of a "run" hook (rule_hooks.js)

  const render = (proposal) => {
    const text = proposal?.text ?? attachment.text ?? "";
    const words = kind === "rule" && proposal?.status === "pending" ? String(proposal.own_words || "") : "";
    const title = words && proposal.rule_memory_id ? t("Saved as a general rule: which wording do you keep?")
      : knowledge ? knowledgeTitle(proposal, attachment) : t(texts.title);
    const body = [el("div.proposal-header", {}, [el("strong", { text: title })])];
    if (words) body.push(el("p.proposal-text", { text: t("General rule: {rule}", { rule: text }) }),
      el("p.proposal-words", { text: t("Your words: {words}", { words }) }));
    else if (!knowledge || proposal?.section !== "all") body.push(el("p.proposal-text", { text }));
    if (kind === "rule" && proposal?.why) body.push(el("p.muted", { text: t("Why: {why}", { why: proposal.why }) }));
    if (kind === "rule_hook" && proposal) {
      const hook = ruleHookBody(proposal);
      hookCommand = hook.command;
      body.push(...hook.body);
    }
    if (kind === "promise_check" && proposal?.plan) {
      body.push(el("p.muted", { text: proposal.by === "self" ? t("CarlEgid's part of the plan: {plan}", { plan: proposal.plan })
        : t("Your part of the plan: {plan}", { plan: proposal.plan }) }));
    }
    if ((kind === "skill" || kind === "recorded_skill") && (proposal?.description || attachment.description)) {
      body.push(el("p.muted", { text: proposal?.description || attachment.description }));
    }
    if (kind === "recorded_skill" && (proposal?.target_label || attachment.target_label)) {
      body.push(el("p.muted", { text: t("Written to {file} when you save it", { file: proposal?.target_label || attachment.target_label }) }));
    }
    if (kind === "desktop_note" && (proposal?.app || attachment.target_label)) {
      body.push(el("p.muted", { text: t("For the program: {app}", { app: proposal?.app || attachment.target_label }) }));
    }
    if (kind === "memory_file_deleted") body.push(el("p.muted", { text: t("Dismiss keeps the memory and writes its file again.") }));
    const folded = preview(kind, proposal, attachment);
    if (folded) body.push(folded);
    if (!proposal) {
      body.push(el("p.muted", { text: t("This proposal is no longer available.") }));
    } else if (proposal.status !== "pending") {
      const done = proposal.status === "confirmed" && knowledge ? t("Written to {file}", { file: proposal.target_label || "" })
        : proposal.status === "confirmed" && (kind === "memory_file_deleted" || kind === "rule_hook") ? t(texts.done)
          : t(STATUS_TEXT[proposal.status] || proposal.status);
      body.push(el("p.proposal-status", { text: done }));
    } else {
      body.push(actions(proposal));
    }
    card.replaceChildren(...body);
  };

  const run = async (action) => {
    try {
      const updated = await action();
      render(updated);
      if (updated?.hook_offer) {                                 // the rule can be checked by code: the next card
        card.append(renderProposalCard({ proposal_id: updated.hook_offer.id, proposal_kind: "rule_hook",
          text: updated.hook_offer.text }, client, onChange));
      }
      onChange?.();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };

  const confirm = (proposal, value = null) => run(async () => {
    const result = await client.confirmProposal(proposal.id, value);
    showToast(t(texts.done));
    if (result?.forwarded) showToast(forwardedText(result.forwarded));    // the chat's agents at work got it too
    return result;
  });

  const actions = (proposal) => {
    if (kind === "promise_check") {
      return el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t(texts.confirm), onclick: () => confirm(proposal, "kept") }),
        el("button.choice-chip", { text: t(texts.broken), onclick: () => confirm(proposal, "broken") }),
        el("button.choice-chip", { text: t("Dismiss"), onclick: () => run(() => client.dismissProposal(proposal.id)) }),
      ]);
    }
    if (kind === "rule_hook") {
      const install = () => {
        const command = hookCommand();
        if (command === "") return showToast(t("Type the command to run"), { error: true });
        return confirm(proposal, command);
      };
      return el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t(texts.confirm), onclick: install }),
        el("button.choice-chip", { text: t(texts.dismiss), onclick: () => run(() => client.dismissProposal(proposal.id)) }),
      ]);
    }
    const editable = (!knowledge || proposal.entry) && kind !== "memory_file_deleted";
    if (kind === "rule" && proposal.own_words) {                 // the general rule or the user's own words
      return el("div.choice-chips", {}, [
        el("button.choice-chip", { text: t("Keep general"), onclick: () => confirm(proposal) }),
        el("button.choice-chip", { text: t("Keep my words"), onclick: () => confirm(proposal, proposal.own_words) }),
        el("button.choice-chip", { text: t("Edit"), onclick: () => edit(proposal) }),
        proposal.rule_memory_id ? null
          : el("button.choice-chip", { text: t("Dismiss"), onclick: () => run(() => client.dismissProposal(proposal.id)) }),
      ]);
    }
    return el("div.choice-chips", {}, [
      el("button.choice-chip", { text: t(texts.confirm), onclick: () => confirm(proposal) }),
      editable ? el("button.choice-chip", { text: t("Edit"), onclick: () => edit(proposal) }) : null,
      el("button.choice-chip", { text: t("Dismiss"), onclick: () => run(() => client.dismissProposal(proposal.id)) }),
    ]);
  };

  const edit = (proposal) => {
    const input = el("textarea.proposal-edit", { value: proposal.text || "" });
    const save = el("button.button.small.primary", {
      text: t("Save"),
      onclick: () => {
        const value = input.value.trim();
        if (!value) {
          showToast(t("The text is empty"), { error: true });
          return;
        }
        confirm(proposal, value);
      },
    });
    const cancel = el("button.button.small", { text: t("Cancel"), onclick: () => render(proposal) });
    card.replaceChildren(el("strong", { text: t(texts.edit) }), input, el("div.proposal-edit-actions", {}, [cancel, save]));
    input.focus();
  };

  client.proposal(attachment.proposal_id).then(render).catch(() => render(null));
  return card;
}
