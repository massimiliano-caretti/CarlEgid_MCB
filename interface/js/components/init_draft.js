/**
 * "/init": a draft CarlEgid.md of the chat's open code project (engine/coding/knowledge/init_draft.py).
 * "/init-chat": the same for CarlEgid.chat.md, the general notes CarlEgid reads in every turn of a chat on the project
 * (everyday questions too): the project in words, tone and language, who you are.
 *
 * The engine reads the project (commands, layout, conventions, critical modules) and returns a proposal with its
 * diff; the dialog shows it as a proposal card: "Write it" writes the file, "Dismiss" forgets it. An existing file is
 * never replaced: the draft only adds the sections it lacks, and when it lacks none nothing is proposed.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { renderProposalCard } from "./proposal_card.js";

/** @param {"carlegid"|"chat"} file */
export async function openInitDraft(client, file = "carlegid") {
  const chat = file === "chat";
  const conversationId = appState.get("currentConversationId");
  const { body } = openDialog({ title: chat ? t("Draft CarlEgid.chat.md") : t("Draft CarlEgid.md"), wide: true });
  body.append(el("p.muted", { text: t("Reading the project...") }));
  try {
    const model = appState.get("preferences").model;          // the model chosen in the selector (null = default)
    const { proposal, exists } = await client.proposeInit(conversationId, model && model !== "auto" ? model : "", file);
    if (!proposal) {
      body.replaceChildren(el("p.muted", { text: chat
        ? t("CarlEgid.chat.md already has every section /init would write: nothing to add.")
        : t("CarlEgid.md already has every section /init would write: nothing to add.") }));
      return;
    }
    const intro = chat
      ? (exists
        ? t("CarlEgid.chat.md exists: only the sections it lacks are added, your text stays as it is. Check the diff before writing.")
        : t("A first CarlEgid.chat.md: the general notes CarlEgid reads in every turn of a chat on this project, everyday questions too. Fill in the tone and who you are after writing; the coding rules stay in CarlEgid.md."))
      : (exists
        ? t("CarlEgid.md exists: only the sections it lacks are added, your text stays as it is. Check the diff before writing.")
        : t("A first CarlEgid.md for this project: check it and correct it after writing. CarlEgid reads it at the start of every chat on the project."));
    body.replaceChildren(
      el("p.muted", { text: intro }),
      renderProposalCard({ proposal_id: proposal.id, proposal_kind: "knowledge", text: proposal.text, diff: proposal.diff,
        target_label: proposal.target_label }, client),
    );
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.message }));
  }
}
