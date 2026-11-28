"""
Lessons learned from coding errors.

When in a turn a tool fails (tests, script, command) and later on the same tool
succeeds after some changes, the pair "error -> fix" is a lesson. The fast model
summarises it in one or two sentences, which are saved with the "signature" of
the error (type + normalised message: without numbers, paths, values). When the
same error shows up again, the lesson is added right away to the result of the
tool: the agent does not start from scratch.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

logger = logging.getLogger(__name__)

# "ERROR" is the prefix of failed tool results; "ERRORE" is the legacy prefix (still found in old conversations)
# (a long message is cut at 200 characters: it still has a signature)
ERROR_LINE = re.compile(r"^\s*(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Warning)|error|Error|ERROR|ERRORE)[:\s]"
                        r"(.{0,200})[^\n]*$", re.MULTILINE)
PATH_LIKE = re.compile(r"(?:\b[A-Za-z]:)?(?:[/\\][\w.\-]+)+")      # POSIX and Windows paths
MAX_LESSONS_SHOWN = 2

SUMMARY_PROMPT = """A coding assistant ran into this error and then fixed it.

ERROR:
{error}

CHANGES THAT FIXED IT:
{fix}

Write ONE reusable lesson (at most 2 sentences, in English): when this error appears, what the cause was and
how to fix it. Generalise (no specific file names unless they are needed). Only the lesson, no preamble."""


def error_signature(text: str) -> str | None:
    """Normalised signature of the last error in the text (None when no error is recognised)."""
    matches = ERROR_LINE.findall(text or "")
    if not matches:
        return None
    kind, message = matches[-1]
    message = re.sub(r"(['\"]).*?\1", "'…'", message)               # quoted values
    message = PATH_LIKE.sub("PATH", message)                          # paths
    message = re.sub(r"\b0x[0-9a-f]+\b|\b\d+(\.\d+)?\b", "N", message)  # numbers and addresses
    return f"{kind.split('.')[-1]}: {message.strip()[:120]}"


@dataclass
class PendingError:
    tool: str
    signature: str
    text: str
    fixes: list[str] = field(default_factory=list)       # changes made after the error


class LessonStore:
    def __init__(self, database: Database):
        self._db = database

    def find(self, signature: str, user_id: str | None) -> list[str]:
        rows = self._db.query(
            "SELECT id, lesson FROM code_lessons WHERE signature = ? AND user_id IS ? ORDER BY uses DESC, created_at DESC LIMIT ?",
            (signature, user_id, MAX_LESSONS_SHOWN))
        if rows:
            with self._db.transaction() as conn:
                conn.executemany("UPDATE code_lessons SET uses = uses + 1 WHERE id = ?", [(r["id"],) for r in rows])
        return [r["lesson"] for r in rows]

    def known(self, signature: str, user_id: str | None) -> bool:
        """True when a lesson for the signature exists (a lookup only: the uses of the lessons are not counted)."""
        return bool(self._db.query("SELECT 1 FROM code_lessons WHERE signature = ? AND user_id IS ? LIMIT 1",
                                   (signature, user_id)))

    def count(self, user_id: str | None) -> int:
        return int(self._db.query("SELECT COUNT(*) FROM code_lessons WHERE user_id IS ?", (user_id,))[0][0])

    def save(self, signature: str, lesson: str, user_id: str | None) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO code_lessons (id, user_id, signature, lesson, uses, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                         (new_id(), user_id, signature, lesson.strip()[:600], utc_now_iso()))

    async def learn(self, ollama, model: str, solved: list[PendingError], user_id: str | None) -> None:
        """Summarises and saves the lessons of the problems solved in the turn (in the background)."""
        for item in solved[:3]:
            if await asyncio.to_thread(self.known, item.signature, user_id):
                continue                                    # lesson already known
            prompt = SUMMARY_PROMPT.format(error=item.text[-1500:], fix="\n".join(item.fixes)[-2500:])
            try:
                reply = await ollama.chat(model, [{"role": "user", "content": prompt}], think=False, options={"temperature": 0.2})
                lesson = (reply.get("content") or "").strip()
            except Exception as exc:
                logger.warning("Lesson not saved: %s", exc)
                continue
            if lesson:
                await asyncio.to_thread(self.save, item.signature, lesson, user_id)
                logger.info("New lesson for '%s'", item.signature)


def lessons_note(lessons: list[str]) -> str:
    return "\n\n[Lesson from a similar error already solved in the past]\n" + "\n".join(f"- {l}" for l in lessons)
