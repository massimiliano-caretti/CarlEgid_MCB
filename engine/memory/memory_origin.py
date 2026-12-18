"""
Where a memory the model saves came from (SR26-31 + SR26-32): its own words, or the content of a tool result or a
document read in this turn, as SEC-16a's source tracking holds it (engine/agents/loop/mandate_check.turn_corpus: the
document excerpts of the turn note, the main turn's tool results and the running loop's own).

  source_of()      the source ("" = none): the newest tool result or document excerpt of the turn that holds most of
                   the memory's words the user did not write himself (at least MIN_SHARED of them, and SHARE of them)
  for_tool_call()  (origin, source) of the remember tool's memory: "document" with its source, else "model"
  stored_turn_corpus()  the same turn corpus read back from the chat after the turn (the memory extractor, which runs
                   in the background): the last user message's turn note excerpts and the tool results after it

A "document" memory is saved unconfirmed, recalled with "from a document, not verified" and never becomes a rule until
the user's click (engine/memory/long_term_memory: save(), gated_change(), index_line(); prompts.memory_label()).

Deterministic, no model: words of four or more letters, lowercased, without the user's own words of the turn and a few
common words. Loaded only when the model saves a memory, never at start-up.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Sequence

from engine.memory.long_term_memory.helpers import ORIGIN_DOCUMENT, ORIGIN_MODEL, ORIGIN_UNKNOWN

logger = logging.getLogger(__name__)

WORD = re.compile(r"[^\W_]{4,}", re.UNICODE)
MIN_SHARED = 3                  # words of the memory, not the user's, found in one tool result
SHARE = 0.5                     # ...and at least this share of them
MAX_SCAN = 200_000              # characters of one tool result read
MAX_SOURCE = 120
# Tools whose results are the user's own memory and chats, not content written by others
OWN_MEMORY_TOOLS = frozenset({"recall", "remember", "forget", "update_working_memory", "search_conversations",
                              "remember_where", "recall_where"})
# Words that say nothing of where a fact came from (the model writes them in any memory)
COMMON = frozenset("""
user users user's utente utenti their there they them then than that this these those with from into about have has
been were will would should could also only some more most such very your yours what when where which while always
remember ricorda ricordare memory memoria della dello delle degli nella nelle sono questo questa questi queste come
anche loro perché quando dove sempre essere stato stata
""".split())


def words(text: str, limit: int = MAX_SCAN) -> set[str]:
    return {word for word in WORD.findall(str(text or "")[:limit].lower()) if word not in COMMON}


def _label(name: str, text: str) -> str:
    """The source a fence header names (a page, a mail, a document), else the tool's name."""
    from engine.security.permissions.mandate.judge import FENCE_SOURCE

    header = FENCE_SOURCE.search(text)
    return " ".join((header.group(1) if header else name).split())[:MAX_SOURCE] or name


def source_of(text: str, user_texts: Iterable[str], corpus: Sequence[tuple[str, str]]) -> str:
    """The tool result or document excerpt of the turn the memory's text came from ("" = none: the model's own)."""
    novel = words(text) - words(" ".join(user_texts))
    if len(novel) < MIN_SHARED:
        return ""
    needed = max(MIN_SHARED, SHARE * len(novel))
    for name, content in reversed(corpus):                # the newest first
        if not content or name in OWN_MEMORY_TOOLS:
            continue
        text = content[:MAX_SCAN]
        if sum(word in text for word in novel) < needed:    # a substring scan first: the words only when it may hold
            continue
        if len(novel & words(text)) >= needed:
            return _label(name, str(content)[:MAX_SCAN].lower())
    return ""


def for_tool_call(context: Any, text: str) -> tuple[str, str]:
    """(origin, source) of a memory the model saves with this tool context: "document" when its text came from this
    turn's tool results or documents, "model" otherwise (also with no running loop: a direct call), "unknown" when
    the turn could not be read."""
    loop = getattr(context, "delegation_loop", None) or getattr(getattr(context, "delegation", None), "main_loop", None)
    if loop is None:
        return ORIGIN_MODEL, ""
    try:
        from engine.agents.loop.mandate_check import turn_corpus, user_texts

        source = source_of(text, user_texts(loop), turn_corpus(loop))
    except Exception as exc:                              # never a reason to lose the memory
        logger.warning("Origin of the memory not read: %s", exc)
        return ORIGIN_UNKNOWN, ""
    return (ORIGIN_DOCUMENT, source) if source else (ORIGIN_MODEL, "")


def stored_turn_corpus(database: Any, conversation_id: str | None) -> list[tuple[str, str]]:
    """The last turn of the chat as stored, newest last: the document excerpts of its user message's turn note, then
    the tool results after that message (three indexed queries; [] when the chat or the database cannot be read)."""
    from engine.agents.loop.mandate_check import TRUSTED_SOURCES
    from engine.security.guards.injection_guard import DOCUMENTS_SOURCE, fenced_parts

    if database is None or not conversation_id:
        return []
    try:
        last = database.query("SELECT seq, id FROM messages WHERE conversation_id = ? AND role = 'user' "
                              "ORDER BY seq DESC LIMIT 1", (conversation_id,))
        if not last:
            return []
        notes = database.query("SELECT note FROM turn_notes WHERE message_id = ?", (last[0][1],))
        tools = database.query("SELECT tool_name, content FROM messages WHERE conversation_id = ? AND role = 'tool' "
                               "AND seq > ? ORDER BY seq", (conversation_id, last[0][0]))
    except Exception as exc:                              # a help: the memory is saved in any case
        logger.warning("The turn's tool results not read for the memory origin: %s", exc)
        return []
    found = [(DOCUMENTS_SOURCE, part.lower()) for row in notes for part in fenced_parts(str(row[0] or ""))]
    return found + [(str(name or "tool"), "" if name in TRUSTED_SOURCES else str(content or "").lower())
                    for name, content in tools]
