/**
 * Memory panel: long-term memories (types user/feedback/project/reference),
 * permanent instructions (like CLAUDE.md) and working memory of the current chat.
 * Every rule (feedback) shows its automatic check (SG-5, rule_hooks.js): what it enforces, when it fired, on / off,
 * remove; or what it could enforce and "Make it a check"; or why it stays a sentence.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, downloadBlob, el, icon } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { showToast, toastLayer } from "./toast.js";
import { forwardedText, renderProposalCard } from "./proposal_card.js";
import { openDeletedMemories, openMemoryHistory } from "./memory_history.js";
import { renderRuleHookRow } from "./rule_hooks.js";
import { isStale, staleBadge, staleDecision } from "./memory_checks.js";

const MEMORY_TYPES = ["user", "feedback", "project", "reference"];
const TYPE_LABELS = { user: mark("User"), feedback: mark("Feedback"), project: mark("Project"), reference: mark("Reference") };
// Marker the engine writes in rules learned from the user's corrections (engine/memory/correction_learner/)
const LEARNED_MARK = "Learned from a correction on";
// Origin of a learned rule: explicit (said by the user) or confirmed (a proposal the user saved); older ones are explicit
const ORIGIN_LABELS = { explicit: mark("Learned: you said it"), confirmed: mark("Learned: proposal you confirmed") };
// Where a memory came from (SR26-31, engine/memory/long_term_memory/helpers.py ORIGINS); older memories are "unknown"
const SOURCE_LABELS = {
  user: mark("Saved by you"), model: mark("Saved by CarlEgid"), document: mark("From a document"),
  imported: mark("Imported"), unknown: mark("Origin unknown"),
};

/** The small label of where the memory came from (a document one not yet confirmed is shown as a warning). */
function sourceLabel(memory) {
  const origin = SOURCE_LABELS[memory.origin] ? memory.origin : "unknown";
  const unverified = origin === "document" && memory.confirmed === 0;
  return el(`span.memory-origin.${origin}${unverified ? ".unverified" : ""}`, {
    text: t(SOURCE_LABELS[origin]), title: t("Where this memory came from"),
  });
}

/** Memories that need the user: inferred and not confirmed yet, past their review date, or naming something stale. */
function needsAttention(memory, check = null) {
  return memory.confirmed === 0 || Boolean(memory.review_overdue) || isStale(check);
}

function ruleOrigin(content) {
  const match = /origin: (explicit|confirmed)/.exec(content || "");
  return match ? match[1] : "explicit";
}
const LEARNED_TOAST_MS = 9000;

/** "Learned: ..." with Undo, shown when the engine turned a correction of the user into a feedback rule. */
export function showLearnedToast(client, event, onChange) {
  const layer = toastLayer();
  if (!layer || !event?.memory_id) return;
  const undo = el("button.button.small", {
    text: t("Undo"),
    onclick: async () => {
      toast.remove();
      try {
        // A new rule is deleted; a rule merged into an existing one gets its previous text back
        if (event.created || !event.previous) await client.deleteMemory(event.memory_id);
        else await client.updateMemory(event.memory_id, {
          description: event.previous.description, content: event.previous.content, type: event.previous.type || "feedback",
        });
        showToast(t("Rule forgotten"));
        onChange?.();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    },
  });
  const forwarded = event.forwarded ? ` · ${forwardedText(event.forwarded)}` : "";   // the chat's agents at work got it
  const toast = el("div.toast.learned-toast", {}, [el("span", { text: t("Learned: {rule}", { rule: event.rule }) + forwarded }), undo]);
  layer.append(toast);
  setTimeout(() => toast.remove(), LEARNED_TOAST_MS);
}

export class MemoryPanel {
  constructor(client) {
    this.client = client;
  }

  open(initialTab = "memories") {
    const tabs = el("div.tabs");
    const { body, footer, close } = openDialog({ title: t("CarlEgid's memory"), wide: true });
    this.closePanel = close;
    body.before(tabs);
    // Every tab change invalidates the loads still in progress of the previous tab
    this.currentTab = null;
    const show = (tab) => {
      this.currentTab = tab;
      tabs.querySelectorAll(".tab").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
      clear(body);
      clear(footer);
      const render = { memories: this.renderMemories, skills: this.renderSkills, instructions: this.renderInstructions, working: this.renderWorkingMemory }[tab];
      render.call(this, body, footer, tab).catch((error) => showToast(error.message, { error: true }));
    };
    [["memories", t("Memories")], ["skills", t("Learned skills")], ["instructions", t("Permanent instructions")], ["working", t("Working memory (chat)")]]
      .forEach(([id, label]) => tabs.append(el("button.tab", { "data-tab": id, text: label, onclick: () => show(id) })));
    show(initialTab);
  }

  // ------------------------------------------------------------ memories
  stillOn(tab) {
    return this.currentTab === tab;
  }

  async renderMemories(body, footer, tab) {
    body.append(el("p.muted", { text: t("Lasting facts that CarlEgid remembers in every chat. They are extracted automatically from the conversations or saved on request (\"remember that...\").") }));
    const proposals = el("div.memory-proposals");
    const list = el("div");
    body.append(proposals, list);
    let fresh = false;              // "Check again": every memory's references probed now (SG-8)
    const refresh = async () => {
      const [memories, pending, hooks, checks] = await Promise.all([this.client.memories(),
        this.client.proposals().catch(() => []), this.client.ruleHooks().catch(() => null),
        this.client.memoryChecks(fresh).catch(() => null)]);
      fresh = false;
      if (!this.stillOn(tab)) return;
      const checkOf = (memory) => checks?.memories?.[memory.id] || null;
      this.renderProposals(proposals, pending, refresh);
      clear(list);
      if (!memories.length) list.append(el("p.muted", { text: t("No memory saved.") }));
      // One section per type; Feedback first: the rules CarlEgid follows, including those learned from corrections
      for (const type of ["feedback", ...MEMORY_TYPES.filter((value) => value !== "feedback")]) {
        const ofType = memories.filter((memory) => memory.type === type);
        if (!ofType.length) continue;
        list.append(el("h4.memory-section", { text: t(TYPE_LABELS[type]) }));
        if (type === "feedback" && ofType.some((memory) => memory.content?.includes(LEARNED_MARK))) {
          list.append(el("p.muted", { text: t("Rules marked as learned come from your instructions or from proposals you confirmed: delete them to undo.") }));
        }
        // Unconfirmed, overdue and stale memories first: they wait for a decision
        const waiting = (memory) => needsAttention(memory, checkOf(memory));
        const ordered = [...ofType.filter(waiting), ...ofType.filter((memory) => !waiting(memory))];
        for (const memory of ordered) list.append(this.memoryItem(memory, refresh, hooks, checkOf(memory)));
      }
      for (const memory of memories.filter((item) => !MEMORY_TYPES.includes(item.type))) list.append(this.memoryItem(memory, refresh, hooks, checkOf(memory)));
    };
    footer.append(
      // The map (P33) is loaded only when opened
      el("button.button", { text: t("Map"), onclick: () => import("./memory_map.js")
        .then(({ openMemoryMap }) => openMemoryMap(this.client, { closePanel: this.closePanel, onChange: refresh }))
        .catch((error) => showToast(error.message, { error: true })) }),
      el("button.button", { text: t("Deleted memories"), onclick: () => openDeletedMemories(this.client, refresh) }),
      el("button.button", { text: t("Check again"), title: t("Check now the files, functions, settings, programs and local addresses the memories name"),
        onclick: () => { fresh = true; refresh().catch((error) => showToast(error.message, { error: true })); } }),
      el("button.button.primary", { onclick: () => this.editMemory(null, refresh) }, [icon(ICONS.plus), t("New memory")]));
    await refresh();
  }

  /** Proposals waiting for a decision: rules from implicit corrections, project-knowledge updates (with the diff). */
  renderProposals(section, pending, refresh) {
    clear(section);
    if (!pending.length) return;
    section.append(
      el("h4.memory-section", { text: t("Proposals waiting for you") }),
      el("p.muted", { text: t("CarlEgid saves a rule by itself only when you say so (\"from now on...\", \"always/never...\"). What it inferred from an undo or a correction waits here: save it, edit it or dismiss it. Proposals expire after a few days.") }),
      ...pending.map((proposal) => renderProposalCard(
        { proposal_id: proposal.id, proposal_kind: proposal.kind, text: proposal.text, diff: proposal.diff,
          target_label: proposal.target_label }, this.client, refresh)),
    );
  }

  /** Runs a memory action of the panel (confirm, keep, delete) and refreshes the list. */
  async memoryAction(action, refresh, done) {
    try {
      await action();
      if (done) showToast(done);
      refresh();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /** "Unconfirmed" (Confirm / Delete) and "Review overdue" (Keep / Delete) rows of a memory. */
  memoryDecision(memory, refresh) {
    const remove = () => el("button.button.small", {
      text: t("Delete"), onclick: () => this.memoryAction(() => this.client.deleteMemory(memory.id), refresh, t("Memory deleted")),
    });
    if (memory.confirmed === 0) {
      return el("div.memory-decision", {}, [
        el("span", { text: memory.origin === "document"
          ? t("CarlEgid read this in a document: it is not verified. Is it right?")
          : t("CarlEgid inferred this from a conversation. Is it right?") }),
        el("button.button.small.primary", {
          text: t("Confirm"), onclick: () => this.memoryAction(() => this.client.confirmMemory(memory.id), refresh, t("Memory confirmed")),
        }),
        remove(),
      ]);
    }
    if (memory.review_overdue) {
      return el("div.memory-decision", {}, [
        el("span", { text: t("Is this still true?") }),
        el("button.button.small.primary", {
          text: t("Keep"), onclick: () => this.memoryAction(() => this.client.keepMemory(memory.id), refresh, t("Memory kept")),
        }),
        remove(),
      ]);
    }
    return null;
  }

  /** A rule's automatic check (rule_hooks.js); "Make it a check" puts its card in the same place. */
  ruleHookSlot(memory, hooks, refresh) {
    if (memory.type !== "feedback" || !hooks) return null;
    const slot = el("div.rule-hook-slot");
    const row = renderRuleHookRow(this.client, memory, hooks, refresh, (proposal) => slot.replaceChildren(renderProposalCard(
      { proposal_id: proposal.id, proposal_kind: proposal.kind, text: proposal.text }, this.client, refresh)));
    if (!row) return null;
    slot.append(row);
    return slot;
  }

  memoryItem(memory, refresh, hooks = null, check = null) {
    const meta = [t("Updated {when} · used {count} times", { when: formatTime(memory.updated_at), count: memory.use_count })];
    if (memory.review_at && !memory.review_overdue) meta.push(t("review on {date}", { date: memory.review_at }));
    // EV-4: when the fact was last stated (unknown for the memories of before) and until when it holds
    meta.push(memory.as_of ? t("as of {date}", { date: memory.as_of }) : t("as of: unknown"));
    if (memory.valid_until && !memory.expired) meta.push(t("holds until {date}", { date: memory.valid_until }));
    return el(`div.memory-item${needsAttention(memory, check) ? ".needs-decision" : ""}`, {}, [
      el("div.memory-item-header", {}, [
        el(`span.memory-type.${memory.type}`, { text: TYPE_LABELS[memory.type] ? t(TYPE_LABELS[memory.type]) : memory.type }),
        memory.content?.includes(LEARNED_MARK)
          ? el(`span.memory-type.learned.${ruleOrigin(memory.content)}`, { text: t(ORIGIN_LABELS[ruleOrigin(memory.content)]) })
          : null,
        memory.confirmed === 0 ? el("span.memory-type.unconfirmed", { text: t("Unconfirmed") }) : null,
        sourceLabel(memory),
        memory.review_overdue ? el("span.memory-type.overdue", { text: t("Review overdue") }) : null,
        memory.expired ? el("span.memory-type.expired", {
          text: t("Expired"), title: t("It held until {date}: kept here, no longer given to the model", { date: memory.valid_until }),
        }) : null,
        staleBadge(check),
        el("span.memory-item-name", { text: memory.name }),
        el("div.memory-item-actions", {}, [
          el("button.icon-button", { title: t("Edit"), onclick: () => this.editMemory(memory, refresh) }, [icon(ICONS.edit)]),
          el("button.icon-button", { title: t("History"), "aria-label": t("History"),
            onclick: () => openMemoryHistory(this.client, memory, refresh) }, [icon(ICONS.undo)]),
          el("button.icon-button", {
            title: t("Delete"),
            onclick: async () => {
              try { await this.client.deleteMemory(memory.id); refresh(); } catch (error) { showToast(error.message, { error: true }); }
            },
          }, [icon(ICONS.trash)]),
        ]),
      ]),
      el("div.memory-item-description", { text: memory.description }),
      el("div.memory-item-content", { text: memory.content }),
      // "Remember where I put this": the photo saved with the memory (the user's own only)
      memory.photo_url ? el("img.memory-item-photo", {
        src: this.client.withToken(this.client.url(memory.photo_url)), alt: t("Photo of the memory"), loading: "lazy",
      }) : null,
      memory.why ? el("div.memory-item-why", { text: t("Why: {why}", { why: memory.why }) }) : null,
      el("div.memory-item-meta", { text: meta.join(" · ") }),
      this.ruleHookSlot(memory, hooks, refresh),
      this.memoryDecision(memory, refresh),
      staleDecision(check, {
        onUpdate: () => this.editMemory(memory, refresh),
        onDelete: () => this.memoryAction(() => this.client.deleteMemory(memory.id), refresh, t("Memory deleted")),
        onIgnore: () => this.memoryAction(() => this.client.ignoreMemoryCheck(memory.id), refresh, t("Kept as it is")),
      }),
    ]);
  }

  editMemory(memory, refresh) {
    const { close, body, footer } = openDialog({ title: memory ? t("Edit memory") : t("New memory") });
    // The type values (user, feedback...) are data and stay as they are: only the label shown is translated
    const type = el("select", {}, MEMORY_TYPES.map((value) => el("option", { value, text: t(TYPE_LABELS[value]), selected: memory?.type === value })));
    const description = el("input", { value: memory?.description || "", placeholder: t("One-line summary") });
    const content = el("textarea", { value: memory?.content || "", placeholder: t("The fact to remember. For feedback/projects add Why and How to apply it.") });
    // EV-4: the day the fact stops holding (empty = no limit; untouched = read from the text, "until 30 June")
    const until = el("input", { type: "date", value: memory?.valid_until || "", title: t("Empty: it always holds") });
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Type"), type]),
      el("label.form-field", {}, [t("Description"), description]),
      el("label.form-field", {}, [t("Content"), content]),
      el("label.form-field", {}, [t("Holds until"), until]),
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Save"),
      onclick: async () => {
        const fields = { type: type.value, description: description.value.trim(), content: content.value.trim() };
        if (until.value !== (memory?.valid_until || "")) fields.valid_until = until.value;
        if (!fields.description || !fields.content) return showToast(t("Description and content are needed"), { error: true });
        try {
          if (memory) await this.client.updateMemory(memory.id, fields);
          else await this.client.createMemory(fields);
          close();
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  // ------------------------------------------------------------ learned skills
  async renderSkills(body, footer, tab) {
    body.append(el("p.muted", { text: t("Working scripts that CarlEgid saved from successful tasks: when a similar task comes up it reuses them instead of rewriting them.") }));
    const list = el("div");
    const folders = el("div.skill-folders");               // the owner's SKILL.md folders (skill_editor_folders.js)
    body.append(list, folders);
    // The skills editor (UNS-15) loads only when a skill is opened or, for the owner, with this tab's folder list
    const edit = (ref) => import("./skill_editor.js")
      .then(({ openSkillEditor }) => openSkillEditor(this.client, ref, { onSaved: () => refresh() }))
      .catch((error) => showToast(error.message, { error: true }));
    const refresh = async () => {
      const skills = await this.client.skills();
      if (!this.stillOn(tab)) return;
      clear(list);
      if (!skills.length) list.append(el("p.muted", { text: t("No skills yet: they are created automatically when a complex task succeeds.") }));
      for (const skill of skills) {
        const code = el("pre.permission-summary", { text: skill.code, hidden: true });
        list.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            el("span.memory-item-name", { text: skill.name }),
            el("span.muted", { text: t("used {count} times", { count: skill.use_count }) }),
            el("div.memory-item-actions", {}, [
              el("button.button.small", { text: t("Code"), onclick: () => { code.hidden = !code.hidden; } }),
              el("button.icon-button", { title: t("Edit"), "aria-label": t("Edit"),
                onclick: () => edit({ kind: "learned", id: skill.id }) }, [icon(ICONS.edit)]),
              el("button.icon-button", { title: t("Export as a SKILL.md folder (zip)"), onclick: async () => {
                try {
                  const blob = await this.client.exportSkillFolder(skill.id);
                  downloadBlob(blob, `${skill.name.replace(/_/g, "-")}.zip`);
                } catch (error) { showToast(error.message, { error: true }); }
              } }, [icon(ICONS.download)]),
              el("button.icon-button", { title: t("Delete"), onclick: async () => {
                try { await this.client.deleteSkill(skill.id); } catch (error) { showToast(error.message, { error: true }); return; }
                refresh();
              } }, [icon(ICONS.trash)]),
            ]),
          ]),
          el("div.memory-item-description", { text: skill.description }),
          el("div.memory-item-meta", { text: skill.file_path }),
          code,
        ]));
      }
    };
    await refresh();
    if (appState.get("config")?.access?.owner !== false && this.stillOn(tab)) {
      import("./skill_editor_folders.js")
        .then(({ renderSkillFolders }) => renderSkillFolders(this.client, folders, {
          conversationId: appState.get("currentConversationId") || null, stillOn: () => this.stillOn(tab) }))
        .catch((error) => showToast(error.message, { error: true }));
    }
  }

  // ------------------------------------------------------------ instructions
  async renderInstructions(body, footer, tab) {
    body.append(el("p.muted", { text: t("Rules that CarlEgid always follows, in every chat (the equivalent of CLAUDE.md). Saved in data/memory/INSTRUCTIONS.md.") }));
    const area = el("textarea", { style: "min-height:320px" });
    body.append(el("label.form-field", {}, [area]));
    const { text } = await this.client.instructions();
    if (!this.stillOn(tab)) return;
    area.value = text;
    footer.append(el("button.button.primary", {
      text: t("Save instructions"),
      onclick: async () => {
        try { await this.client.saveInstructions(area.value); showToast(t("Instructions saved")); } catch (error) { showToast(error.message, { error: true }); }
      },
    }));
  }

  // ------------------------------------------------------------ working memory
  async renderWorkingMemory(body, footer, tab) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId) {
      body.append(el("p.muted", { text: t("Open a chat to see its working memory.") }));
      return;
    }
    body.append(el("p.muted", { text: t("The notepad CarlEgid uses for the task in progress in this chat: plan, steps done, intermediate results. You can correct it.") }));
    const area = el("textarea", { style: "min-height:320px" });
    body.append(el("label.form-field", {}, [area]));
    const conversation = await this.client.conversation(conversationId);
    if (!this.stillOn(tab)) return;
    area.value = conversation.working_memory || "";
    footer.append(el("button.button.primary", {
      text: t("Save"),
      onclick: async () => {
        try { await this.client.saveWorkingMemory(conversationId, area.value); showToast(t("Working memory updated")); } catch (error) { showToast(error.message, { error: true }); }
      },
    }));
  }
}
