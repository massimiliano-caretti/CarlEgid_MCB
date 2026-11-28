"""
Shared labels of the self (TODO_PERSONALITY R8.2, the owner's GR2): short labels, at most 40 characters, of something
the owner and CarlEgid share -- a name they gave to something, a running joke, a moment both remember, something it
already knows of them. The self PROPOSES (engine/assistant/personality/shared_words.py reads the owner's message of a
personal turn), the OWNER confirms through the proposals flow of engine/memory/proposals.py (the memory panel's card:
Keep / Edit / Dismiss); only a confirmed label enters the self's state (shared_memory.py syncs it at the next personal
turn), the one exception to "no conversation text" in the self, by the owner's decision. The owner can archive a
label (never deleted): an archived label is never used again. Never for network users: proposals are made only in the
owner's personal turns, and confirming one is refused to a restricted account.

Also here: the reader of CarlEgid's CONFIRMED long-term memories by the conversation they come from (memories.confirmed
= 1, P24: said or confirmed by the user), as REFERENCES (id, type, conversation), never their text; and the topics of a
chat (chat_topics) for the self's context, as hashes only.

    kind "shared_label"   text = the label; label_kind = name | joke | moment | known; conversation_id = where it was
                          heard; confirm -> status confirmed (the text may be edited, cut to 40 characters);
                          archive -> status "archived" (the self stops using it at its next personal turn)
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.core.i18n import msg
from engine.memory.proposals import CONFIRMED, PENDING, proposal_store
from engine.core.service_views import ConversationStorage, MemoryKnowledge


logger = logging.getLogger(__name__)

KIND_SHARED_LABEL = "shared_label"
ARCHIVED = "archived"
MAX_PENDING = 5                        # never a flood of cards: at most this many labels waiting for the owner
PER_TURN = 1                           # ...and at most one new proposal per turn
MAX_MEMORIES = 64
MAX_CONVERSATIONS = 64
TOPICS_PER_CHAT = 3


class SharedLabelError(Exception):
    pass


def is_shared_label(proposal: dict[str, Any] | None) -> bool:
    return bool(proposal) and proposal.get("kind") == KIND_SHARED_LABEL


def _folded(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def propose(services: MemoryKnowledge, user_id: str | None, conversation_id: str | None, candidates: list[dict],
            known=()) -> list[dict]:
    """
    The self's candidates (shared_words.read) as pending proposals: none already proposed, confirmed, dismissed or
    archived with the same words (the owner's no is kept), none already in the self's state (`known` = their
    shared_words.digest), at most PER_TURN per turn and MAX_PENDING waiting.
    """
    from engine.assistant.language import shared_words

    if not candidates:
        return []
    store = proposal_store(services)
    every = store.list(user_id, None, KIND_SHARED_LABEL)
    taken = {_folded(item.get("text")) for item in every}
    pending = sum(1 for item in every if item.get("status") == PENDING)
    created: list[dict] = []
    for item in candidates:
        words = shared_words.label(item.get("label"))
        if len(created) >= PER_TURN or pending + len(created) >= MAX_PENDING:
            break
        if not shared_words.allowed(words) or _folded(words) in taken or shared_words.digest(words) in set(known):
            continue
        kind = item.get("kind") if item.get("kind") in shared_words.KINDS else "name"
        created.append(store.create(KIND_SHARED_LABEL, user_id, conversation_id, words, label_kind=kind))
        taken.add(_folded(words))
    return created


def confirm(services: MemoryKnowledge, proposal_id: str, user_id: str | None, text: str | None = None) -> dict:
    """The owner keeps the label (optionally edited, cut to 40 characters): the proposal becomes confirmed."""
    from engine.assistant.language import shared_words

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or not is_shared_label(proposal):
        raise SharedLabelError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise SharedLabelError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    words = shared_words.label(text if text is not None and text.strip() else proposal.get("text"))
    if not words:
        raise SharedLabelError(msg("The text is empty"))
    confirmed = store.resolve(proposal_id, CONFIRMED, text=words)
    if confirmed is None:                                    # a double click / another tab: only one confirmation
        raise SharedLabelError(msg("This proposal is no longer pending ({status})", status="confirmed"))
    return confirmed


def archive(services: MemoryKnowledge, proposal_id: str, user_id: str | None) -> dict | None:
    """The owner archives a label (pending or confirmed): never used again; None when it is not theirs."""
    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or not is_shared_label(proposal):
        return None
    return store.resolve(proposal_id, ARCHIVED, only_pending=False)


def synced(services: MemoryKnowledge, user_id: str | None) -> list[dict]:
    """
    The owner's label proposals as the self reads them at a personal turn: {id, status, kind, conversation} and the
    words ONLY of a confirmed one (a pending, dismissed or expired proposal never brings its text into the self).
    """
    found = []
    for item in proposal_store(services).list(user_id, None, KIND_SHARED_LABEL):
        if item.get("status") not in (CONFIRMED, ARCHIVED):
            continue
        row = {"id": item["id"], "status": item["status"], "kind": item.get("label_kind") or "name",
               "conversation": item.get("conversation_id")}
        if item["status"] == CONFIRMED:
            row["label"] = item.get("text") or ""
        found.append(row)
    return found


def confirmed_memories(services: ConversationStorage, conversations) -> list[dict]:
    """
    The owner's CONFIRMED long-term memories that came from these conversations, as references {id, type,
    conversation}: never their name, description or content. An inferred memory (confirmed = 0) is not one.
    """
    database = getattr(services, "database", None)
    ids = [str(item) for item in dict.fromkeys(conversations or []) if item][:MAX_CONVERSATIONS]
    if database is None or not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    sql = (f"SELECT id, type, source_conversation_id FROM memories WHERE confirmed = 1 AND source_conversation_id IN "
           f"({marks}) AND (user_id IS NULL OR user_id IN (SELECT id FROM users WHERE role = 'admin')) "
           f"ORDER BY created_at LIMIT {MAX_MEMORIES}")
    try:
        rows = database.query(sql, tuple(ids))
    except Exception as exc:                          # an old database, a lock: the links wait for the next turn
        logger.info("Shared memory: confirmed memories not read: %s", exc)
        return []
    return [{"id": str(row[0]), "type": str(row[1] or ""), "conversation": str(row[2])} for row in rows]


def topics(services: ConversationStorage, conversation_id: str | None) -> list[str]:
    """The chat's topics (chat_topics.py), the first few, for the self's context (hashed by the caller)."""
    database = getattr(services, "database", None)
    if database is None or not conversation_id:
        return []
    try:
        rows = database.query("SELECT topics FROM chat_topics WHERE conversation_id = ?", (conversation_id,))
        found = json.loads(rows[0][0]) if rows else []
    except Exception as exc:
        logger.info("Shared memory: chat topics not read: %s", exc)
        return []
    return [str(item) for item in found if isinstance(item, str)][:TOPICS_PER_CHAT] if isinstance(found, list) else []
