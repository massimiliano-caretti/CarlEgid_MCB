"""
"Documents only" mode: a per-chat switch of the toolbar.

When it is on, the answer must come from the user's documents only: every fact cited with [n], an explicit
"not found in your documents" when they do not hold the answer, and the model's own inferences labelled as such.
Like the hints mode (engine/agents/modes/hints.py) the instruction travels in the turn note, never in the stable system
prompt (prompt-cache contract): the full note when the switch is turned on, a reminder while it stays on, a line
when it is turned off. The state is remembered with the chat (conversations.documents_only).

At the end of the turn (engine/knowledge/grounding.py) the check is enforced: the grounding check always runs in
this mode, an answer with no excerpt at all is flagged as not based on the documents, and the answer's own
statement that something was not found counts as correct.
"""

from __future__ import annotations

import re

DOCUMENTS_ONLY_NOTE = (
    "## \"Documents only\" mode: ON\n"
    "Answer ONLY with what the user's documents say: search them (search_documents) or use the excerpts given, "
    "and cite every fact with its [n]. If the documents do not contain the answer, say so explicitly ('not found in "
    "your documents') instead of answering from general knowledge. Keep the facts of the documents and your own "
    "reasoning apart: facts carry a citation, anything you infer starts with 'Inference:'."
)
DOCUMENTS_ONLY_REMINDER = ("\"Documents only\" mode is still ON: facts only from the documents, each with its [n]; "
                           "'not found in your documents' otherwise; your inferences start with 'Inference:'.")
DOCUMENTS_ONLY_OFF_NOTE = "\"Documents only\" mode is now OFF: you may answer from general knowledge again."
NOT_FOUND = re.compile(
    r"\b(not (found|mentioned|present|in (the|your) documents)|no (information|mention|record)|do(es)? not (say|mention|contain)|"
    r"couldn't find|could not find|cannot find|can't find|non (ho trovato|trovo|è indicat\w*|risulta|compare|è presente)|"
    r"nessuna informazione|non (ci sono|c'è) (informazioni|traccia)|pas trouvé|aucune information|no (se )?encuentra|"
    r"nicht gefunden|não (foi )?encontr\w*)\b", re.IGNORECASE)


def documents_only_turn_note(previous: bool, enabled: bool) -> str:
    """Text added to the turn note for this turn ("" = nothing to add)."""
    if enabled:
        return DOCUMENTS_ONLY_REMINDER if previous else DOCUMENTS_ONLY_NOTE
    return DOCUMENTS_ONLY_OFF_NOTE if previous else ""


def update_documents_only(conversations, conversation: dict, enabled: bool) -> str:
    """Remembers the switch with the chat and returns the note of this turn (full instruction only on a change)."""
    previous = bool(conversation.get("documents_only"))
    if previous != bool(enabled) and conversations is not None:
        conversations.update_conversation(conversation["id"], documents_only=bool(enabled))
    return documents_only_turn_note(previous, bool(enabled))


def says_not_found(answer: str) -> bool:
    """The answer states that the documents do not hold what was asked (the right answer in this mode)."""
    return bool(NOT_FOUND.search(answer or ""))
