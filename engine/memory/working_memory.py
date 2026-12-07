"""
Working memory.

It is the agent's "notepad" for the task in progress in a chat: goal, plan,
completed steps, intermediate results, paths of the files produced. The agent
updates it with the `update_working_memory` tool and the content is injected
again into the system prompt at every step, so in long tasks (many rounds of
tools) it does not lose the thread even when the intermediate messages leave
the context window.

It persists per chat: reopening a conversation the agent finds its state again.

A finished task's notepad is not carried on (active, found live 2026-10-23): a plan written on 10-18 ("introspection on
who I truly want to be ... monitor the temperature, 96 °C") was injected into every turn and every delegated agent
for five days: CarlEgid checked the temperature unasked, answered "who would you like me to be" to an unrelated
question, and the agents it called said their task was confused. The prompts and the agents read it only while it is in
use: updated within the last STALE_TURNS messages of the person (time is not the measure: a task taken up the next day
keeps its plan). The notepad itself stays (the interface, update_working_memory read it with get()).

A notepad is also left out of a turn whose request clearly changes topic (changes_topic; live 2026-10-23..25: "hai mai
cantato una canzone?" with a packing plan as "task in progress"). For that turn only: the next one about the task finds
it again. Never on the message right after the notepad was written, nor for a short or follow-up message: a real
multi-turn task keeps its goal.
"""

from __future__ import annotations

from engine.core.ids import utc_now_iso
from engine.storage.database import Database

MAX_WORKING_MEMORY_CHARS = 6000
STALE_TURNS = 3                      # the person's messages since the last update after which the task is over
TOPIC_MIN_WORDS = 3                  # fewer content words than this say nothing about the topic ("cercale", "vai")


def changes_topic(request: str, task_text: str) -> bool:
    """True when the request clearly is about something else: an explicit change of subject, or at least
    TOPIC_MIN_WORDS content words of which none is in the task's text. Rules only (a follow-up is never a change)."""
    from engine.agents.intent.detectors import is_follow_up
    from engine.agents.virtual_context.situation import content_words, stems
    from engine.agents.virtual_context.situation_words import SHIFTS_RE

    if is_follow_up(request):
        return False
    if SHIFTS_RE.search(request[:60]):
        return True
    asked = stems(content_words(request))
    return len(asked) >= TOPIC_MIN_WORDS and not asked & stems(content_words(task_text))


class WorkingMemory:
    def __init__(self, database: Database):
        self._db = database

    def get(self, conversation_id: str) -> str:
        rows = self._db.query("SELECT content FROM working_memory WHERE conversation_id = ?", (conversation_id,))
        return rows[0]["content"] if rows else ""

    def active(self, conversation_id: str, stale_turns: int = STALE_TURNS, request: str = "") -> str:
        """
        The notepad while its task is in use ("" once the person has sent more than stale_turns messages since).
        request: the message of this turn; a clear change of topic leaves the notepad out of this turn (changes_topic,
        compared with the notepad and with what the person asked when it was written: it may be in another language).
        """
        rows = self._db.query(
            """SELECT w.content, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = w.conversation_id
                                  AND m.role = 'user' AND m.hidden = 0 AND m.created_at >= w.updated_at) AS later,
                      (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = w.conversation_id
                       AND m.role = 'user' AND m.hidden = 0 AND m.created_at > w.updated_at) AS since,
                      (SELECT m.content FROM messages m WHERE m.conversation_id = w.conversation_id AND m.role = 'user'
                       AND m.hidden = 0 AND m.created_at <= w.updated_at ORDER BY m.created_at DESC LIMIT 1) AS asked
               FROM working_memory w WHERE w.conversation_id = ?""", (conversation_id,))
        if not rows or rows[0]["later"] > stale_turns:
            return ""
        content = rows[0]["content"]
        # Stored times have a resolution of a second: a message in the notepad's own second belongs to its turn
        if request and rows[0]["since"] >= 2 and changes_topic(request, f"{content}\n{rows[0]['asked'] or ''}"):
            return ""
        return content

    def set(self, conversation_id: str, content: str) -> str:
        """Replaces the content (truncated if too long). Returns the saved text."""
        from engine.coding.turn.task_ledger import split_ledger
        from engine.coding.turn.work_state import split_code_state

        # the model's part is cut, never the automatic code-state section kept at its end
        written, state = split_code_state(content.strip())
        written, ledger = split_ledger(written)
        if ledger:
            # agent.task_ledger: the ledger is bounded by its own caps and its must-keep entries are never cut
            room = max(0, MAX_WORKING_MEMORY_CHARS - len(state) - len(ledger) - 4)
            content = "\n\n".join(part for part in (written[:room].rstrip(), ledger, state) if part)
        else:
            room = max(0, MAX_WORKING_MEMORY_CHARS - len(state) - 2) if state else MAX_WORKING_MEMORY_CHARS
            content = f"{written[:room].rstrip()}\n\n{state}".strip() if state else written[:room]
            content = content[:MAX_WORKING_MEMORY_CHARS]
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO working_memory (conversation_id, content, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(conversation_id) DO UPDATE SET content = excluded.content, updated_at = excluded.updated_at""",
                (conversation_id, content, utc_now_iso()),
            )
        return content

    def clear(self, conversation_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM working_memory WHERE conversation_id = ?", (conversation_id,))
