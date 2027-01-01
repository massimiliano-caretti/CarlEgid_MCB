"""
What the Agent Gate learns from use, per user, deterministically (engine/domains/framework/agent_gate.py).

Two kinds of mark, each (user, run, kind, agent, the normalised strong terms of a request), in CarlEgid's database
(table agent_gate_marks, created here, deleted with the account like the "not a code word" marks of the turn kind):

  miss            the user explicitly asks for an agent right after a turn that did not delegate (note_miss, called by
                  the gate when it reads an explicit request): the terms of the EARLIER request and the agent asked
                  for. A later request that shares enough of those terms gets the agent as a "learned" candidate,
                  never above tier B on its own: the user taught the offer, the model (or the user) still chooses;
  false positive  a thumbs-down on an answer of a turn CarlEgid delegated by itself (agent_gate.on_feedback): the
                  terms of that request and the agent. A later certain match of that agent on such terms is demoted
                  to tier B for this user. Undoing the rating removes the mark.

Strong terms: the words of at least MIN_TERM_LETTERS letters that are not stop words of the interface languages
(engine/memory/chat_topics.py), folded (lower-case, no accents), in order, each once, at most MAX_TERMS. A mark applies
when at least MATCH_SHARE of its terms (one at least) are among the request's terms. The model never sees any of it.
agent.gate_learning = false: nothing is read or written.
"""

from __future__ import annotations

import logging
import math

from engine.core.ids import utc_now_iso
from engine.core.service_views import ChatAgenda, ChatMemory

logger = logging.getLogger(__name__)

MISS, FALSE_POSITIVE = "miss", "false_positive"
KINDS = (MISS, FALSE_POSITIVE)
MIN_TERM_LETTERS = 4
MAX_TERMS = 12
MATCH_SHARE = 0.5                        # share of a mark's terms the request must contain
MIN_MARK_TERMS = 2                       # a request with fewer strong terms teaches nothing
MAX_MARKS = 200                          # most recent marks kept per user

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS agent_gate_marks (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        agent TEXT NOT NULL,
        terms TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id, kind, agent))""",
    "CREATE INDEX IF NOT EXISTS idx_agent_gate_marks_user ON agent_gate_marks(user_id, created_at)",
)


def strong_terms(text: str) -> list[str]:
    """The normalised strong terms of a request (folded content words, each once, in order, at most MAX_TERMS)."""
    from engine.memory.chat_topics import fold, is_stopword, words

    found: list[str] = []
    for word in words(text or ""):
        term = fold(word)
        if len(term) < MIN_TERM_LETTERS or is_stopword(word) or term in found:
            continue
        found.append(term)
        if len(found) >= MAX_TERMS:
            break
    return found


def applies(mark_terms: list[str], request_terms: list[str]) -> bool:
    """The mark's terms are present enough in the request (MATCH_SHARE of them, one at least)."""
    if not mark_terms:
        return False
    needed = max(1, math.ceil(len(mark_terms) * MATCH_SHARE))
    return len(set(mark_terms) & set(request_terms)) >= needed


class GateMarks:
    """Table agent_gate_marks (created here, additive: CREATE IF NOT EXISTS). user_id None = the guest ("")."""

    def __init__(self, database):
        self._db = database
        with self._db.transaction() as conn:
            for statement in SCHEMA:
                conn.execute(statement)

    def add(self, user_id: str | None, run_id: str, kind: str, agent: str, terms: list[str]) -> bool:
        """Stores (or replaces) a mark; False when it has too few terms to mean anything."""
        if kind not in KINDS or not agent or len(terms) < MIN_MARK_TERMS:
            return False
        user = user_id or ""
        with self._db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO agent_gate_marks (user_id, run_id, kind, agent, terms, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (user, run_id, kind, agent[:60], " ".join(terms)[:600], utc_now_iso()))
            conn.execute("DELETE FROM agent_gate_marks WHERE rowid IN (SELECT rowid FROM agent_gate_marks "
                         "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)", (user, MAX_MARKS))
        return True

    def remove(self, user_id: str | None, run_id: str, kind: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM agent_gate_marks WHERE user_id = ? AND run_id = ? AND kind = ?",
                         (user_id or "", run_id, kind))

    def marks(self, user_id: str | None) -> list[dict]:
        """The user's marks, the newest first: {kind, agent, terms (list)}."""
        rows = self._db.query("SELECT kind, agent, terms FROM agent_gate_marks WHERE user_id = ? "
                              "ORDER BY created_at DESC, rowid DESC LIMIT ?", (user_id or "", MAX_MARKS))
        return [{"kind": row["kind"], "agent": row["agent"], "terms": str(row["terms"]).split()} for row in rows]


def store_for(services: ChatMemory) -> GateMarks | None:
    """The store of the engine (created on first use, kept on the services); None without a database."""
    store = getattr(services, "agent_gate_marks", None)
    if store is None and getattr(services, "database", None) is not None:
        try:
            store = GateMarks(services.database)
        except Exception as exc:                     # a help: the gate never fails because of it
            logger.debug("Agent gate marks not available: %s", exc)
            return None
        try:
            services.agent_gate_marks = store
        except AttributeError:                       # read-only service views
            pass
    return store


def learned(services: ChatMemory, user_id: str | None, text: str) -> tuple[list[str], list[str]]:
    """(agents the user's misses add for this request, agents the user's false positives demote), each once."""
    store = store_for(services)
    if store is None:
        return [], []
    try:
        marks = store.marks(user_id)
    except Exception as exc:
        logger.debug("Agent gate marks not read: %s", exc)
        return [], []
    terms = strong_terms(text)
    misses, demoted = [], []
    for mark in marks:
        if not applies(mark["terms"], terms):
            continue
        target = misses if mark["kind"] == MISS else demoted
        if mark["agent"] not in target:
            target.append(mark["agent"])
    return misses, demoted


def mark(services: ChatMemory, user_id: str | None, run_id: str, kind: str, agent: str, text: str) -> bool:
    store = store_for(services)
    if store is None or not run_id:
        return False
    try:
        return store.add(user_id, run_id, kind, agent, strong_terms(text))
    except Exception as exc:
        logger.debug("Agent gate mark not stored: %s", exc)
        return False


def unmark(services: ChatMemory, user_id: str | None, run_id: str, kind: str) -> None:
    store = store_for(services)
    if store is None or not run_id:
        return
    try:
        store.remove(user_id, run_id, kind)
    except Exception as exc:
        logger.debug("Agent gate mark not removed: %s", exc)


def note_miss(services: ChatAgenda, user_id: str | None, conversation_id: str, agent: str, text: str,
              run_id: str | None) -> bool:
    """
    The user explicitly asks for `agent` now: when the chat's previous turn delegated to nobody and was itself not a
    request for an agent, its request taught a miss (its terms, this agent). True when a mark was stored.
    """
    from engine.agents.loop.harness_delegation import explicit_request

    task_store = getattr(services, "task_store", None)
    if task_store is None or not agent or not conversation_id:
        return False
    try:
        runs = [run for run in task_store.runs(conversation_id) if run.get("status") != "running"
                and run.get("id") != run_id]
        if not runs:
            return False
        previous = runs[-1]
        earlier = str(previous.get("request_text") or "")
        if not earlier.strip() or explicit_request(earlier) or " ".join(earlier.split()) == " ".join(text.split()):
            return False
        part = task_store.state(previous["id"]).get("delegation") or {}
        if part.get("delegations"):
            return False                              # it did delegate: nothing was missed
    except Exception as exc:
        logger.debug("Agent gate miss not read: %s", exc)
        return False
    return mark(services, user_id, run_id or previous["id"], MISS, agent, earlier)
