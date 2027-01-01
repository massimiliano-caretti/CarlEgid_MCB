"""
Thumbs up / down on the kind of a turn (conversation or coding), as labelled examples of the user.

In a chat bound to a code folder each turn is classified (engine/coding/turn/conversation_detection.py) and the turn view
shows its kind with two optional thumbs. A vote is never asked for; when the user gives one it becomes a labelled
example (the message text and the kind it SHOULD have had: thumbs up = the kind shown, thumbs down = the other one),
stored per user in CarlEgid's database (table turn_kind_examples) and used by the classifier for later messages of
the same user:

  - only on UNSURE messages (no deterministic signal decided): a vote never overturns a decision made by clear signals
    (code words, file names, everyday-topic words, the previous turn's kind...); the one exception: a thumbs down on
    a coding turn decided by ONE ambiguous software word alone ("non funziona", "test", "funzione"...) marks that
    word "not a code word" for the user (table turn_kind_not_code_words), and the classifier ignores it afterwards;
  - nearest-example check: a later message that is the same request (case, spaces and punctuation aside) takes the
    voted kind; otherwise the user's examples join the two example sets of the embedding tie-break;
  - a vote can be undone (the example is removed) or changed (the latest vote of a turn wins).

The model never sees votes or examples: they only weigh on the classification, and the prompts of a turn are the same
as without them for the same kind. agent.turn_kind_votes = false: no thumbs, the stored examples are not used.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ChatMemory

logger = logging.getLogger(__name__)

SETTING = "turn_kind_votes"
UP, DOWN = "up", "down"
VOTABLE = ("coding", "conversation")
MAX_PER_USER = 300                      # most recent examples kept per user
MAX_TEXT_CHARS = 1000

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS turn_kind_examples (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        text TEXT NOT NULL,
        shown_kind TEXT NOT NULL,
        vote TEXT NOT NULL,
        kind TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id))""",
    "CREATE INDEX IF NOT EXISTS idx_turn_kind_examples_user ON turn_kind_examples(user_id, created_at)",
    # "Not a code word": the ambiguous software words of a coding turn the user voted down (tied to the vote's run)
    """CREATE TABLE IF NOT EXISTS turn_kind_not_code_words (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        word TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id, word))""",
)
MAX_NOT_CODE_WORDS = 200                # most recent "not a code word" marks kept per user


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), SETTING, True))


def labelled_kind(shown_kind: str, vote: str) -> str:
    """The kind the message should have had: the one shown (thumbs up) or the other one (thumbs down)."""
    if vote == UP:
        return shown_kind
    return "conversation" if shown_kind == "coding" else "coding"


def normalized(text: str) -> str:
    """The request without case, punctuation and extra spaces (the nearest-example check compares these)."""
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


class TurnKindVotes:
    """Table turn_kind_examples (created here, additive: CREATE IF NOT EXISTS). user_id None = the guest ("")."""

    def __init__(self, database):
        self._db = database
        with self._db.transaction() as conn:
            for statement in SCHEMA:
                conn.execute(statement)

    def vote(self, user_id: str | None, conversation_id: str, run_id: str, text: str, shown_kind: str,
             vote: str | None, ambiguous_words: list[str] | tuple = ()) -> str | None:
        """
        Stores (or replaces) the vote of a turn; vote None removes it. Returns the vote now stored. ambiguous_words:
        the ambiguous software words that alone decided a coding turn; a thumbs down marks them "not a code word".
        """
        user = user_id or ""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM turn_kind_examples WHERE user_id = ? AND run_id = ?", (user, run_id))
            conn.execute("DELETE FROM turn_kind_not_code_words WHERE user_id = ? AND run_id = ?", (user, run_id))
            if vote is None:
                return None
            if vote not in (UP, DOWN) or shown_kind not in VOTABLE:
                raise ValueError("invalid vote")
            if vote == DOWN and shown_kind == "coding":
                now = utc_now_iso()
                for word in sorted({str(w).strip().lower() for w in ambiguous_words if str(w).strip()})[:8]:
                    conn.execute("INSERT OR REPLACE INTO turn_kind_not_code_words (user_id, run_id, word, created_at) "
                                 "VALUES (?, ?, ?, ?)", (user, run_id, word[:60], now))
                conn.execute("DELETE FROM turn_kind_not_code_words WHERE rowid IN (SELECT rowid FROM "
                             "turn_kind_not_code_words WHERE user_id = ? ORDER BY created_at DESC, rowid DESC "
                             "LIMIT -1 OFFSET ?)", (user, MAX_NOT_CODE_WORDS))
            conn.execute(
                """INSERT INTO turn_kind_examples (user_id, run_id, conversation_id, text, shown_kind, vote, kind,
                                                   created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (user, run_id, conversation_id, (text or "")[:MAX_TEXT_CHARS], shown_kind, vote,
                 labelled_kind(shown_kind, vote), utc_now_iso()))
            conn.execute("DELETE FROM turn_kind_examples WHERE rowid IN (SELECT rowid FROM turn_kind_examples "
                         "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                         (user, MAX_PER_USER))
        return vote

    def votes_for(self, user_id: str | None, conversation_id: str) -> dict[str, str]:
        """{run id: vote} of the user's votes in a chat."""
        rows = self._db.query("SELECT run_id, vote FROM turn_kind_examples WHERE user_id = ? AND conversation_id = ?",
                              (user_id or "", conversation_id))
        return {row["run_id"]: row["vote"] for row in rows}

    def examples(self, user_id: str | None) -> list[tuple[str, str]]:
        """(text, kind) of the user's examples, the newest first."""
        rows = self._db.query("SELECT text, kind FROM turn_kind_examples WHERE user_id = ? "
                              "ORDER BY created_at DESC, rowid DESC LIMIT ?", (user_id or "", MAX_PER_USER))
        return [(row["text"], row["kind"]) for row in rows if row["text"].strip()]

    def not_code_words(self, user_id: str | None) -> frozenset:
        """The ambiguous software words the user marked "not a code word" (lower-cased)."""
        rows = self._db.query("SELECT DISTINCT word FROM turn_kind_not_code_words WHERE user_id = ?", (user_id or "",))
        return frozenset(row["word"] for row in rows)


def store_for(services: ChatMemory) -> TurnKindVotes | None:
    """The store of the engine (created on first use, kept on the services); None without a database."""
    store = getattr(services, "turn_kind_votes", None)
    if store is None and getattr(services, "database", None) is not None:
        try:
            store = TurnKindVotes(services.database)
        except Exception as exc:                     # a help: the classification never fails because of it
            logger.debug("Turn kind votes not available: %s", exc)
            return None
        try:
            services.turn_kind_votes = store
        except AttributeError:                       # read-only service views
            pass
    return store


def user_examples(services: ChatMemory, user_id: str | None) -> list[tuple[str, str]]:
    """The user's labelled examples ([] with the setting off or without a store)."""
    if not enabled(getattr(services, "settings", None)):
        return []
    store = store_for(services)
    if store is None:
        return []
    try:
        return store.examples(user_id)
    except Exception as exc:
        logger.debug("Turn kind examples not read: %s", exc)
        return []


def user_not_code_words(services: ChatMemory, user_id: str | None) -> frozenset:
    """The user's "not a code word" marks (empty with the setting off or without a store)."""
    if not enabled(getattr(services, "settings", None)):
        return frozenset()
    store = store_for(services)
    reader = getattr(store, "not_code_words", None)
    if reader is None:
        return frozenset()
    try:
        return frozenset(reader(user_id))
    except Exception as exc:
        logger.debug("Not-a-code-word marks not read: %s", exc)
        return frozenset()
