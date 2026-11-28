"""
Learning from the user's feedback (👍/👎).

Periodically analyses the rated answers (with the user message that preceded
them and the optional comment) and derives a few concrete rules of
behaviour. The rules are written in an automatic block of the user's
permanent instructions, delimited by markers: the user sees it and can
edit or delete it; the rest of the instructions is not touched.
"""

from __future__ import annotations

import json
import logging
import re

from engine.core.service_views import ChatContext


logger = logging.getLogger(__name__)

BLOCK_START = "<!-- CarlEgid: rules learned from feedback (updated automatically) -->"
# Marker written before the conversion to English: still present in existing instructions, replaced at the next update
LEGACY_BLOCK_STARTS = ("<!-- CarlEgid: regole apprese dal feedback (aggiornate automaticamente) -->",)
BLOCK_END = "<!-- /CarlEgid -->"
MAX_FEEDBACK_ITEMS = 40
MIN_FEEDBACK_ITEMS = 3

LEARNER_PROMPT = """You are the learning module of an assistant. Below are answers the user has rated
(👍 = they liked it, 👎 = they did not like it, with an optional comment). Derive from 1 to 5 concrete and
generalisable RULES on how the assistant must behave with this user (style, length, format, mistakes to avoid).
No rules about topics specific to a single chat. Write the rules in the user's language (the language of the
questions and comments below), one sentence per rule.

{items}

Answer ONLY with JSON: {{"rules": ["rule 1", "rule 2"]}}"""


def replace_block(instructions: str, rules: list[str]) -> str:
    """Replaces (or adds) the block of learned rules in the instructions."""
    block = BLOCK_START + "\n## Rules learned from your feedback\n" + "\n".join(f"- {r}" for r in rules) + "\n" + BLOCK_END
    starts = "|".join(re.escape(start) for start in (BLOCK_START, *LEGACY_BLOCK_STARTS))
    pattern = re.compile(f"(?:{starts})" + r".*?" + re.escape(BLOCK_END), re.DOTALL)
    if pattern.search(instructions):
        return pattern.sub(lambda _: block, instructions)     # the rules verbatim (a "\" is not a group reference)
    return instructions.rstrip() + "\n\n" + block + "\n"


def strip_learned_block(instructions: str) -> str:
    """The instructions without the block of learned rules (evaluation turns with frozen memory)."""
    starts = "|".join(re.escape(start) for start in (BLOCK_START, *LEGACY_BLOCK_STARTS))
    pattern = re.compile(f"(?:{starts})" + r".*?" + re.escape(BLOCK_END), re.DOTALL)
    return pattern.sub("", instructions or "").strip()


def fit_with_learned_block(instructions: str, limit: int, *, warn: bool = True) -> str:
    """
    The instructions cut to `limit` characters without cutting the block of learned rules (its markers stay):
    the user's text around it is truncated instead, with a logged warning. Under the limit: unchanged.
    """
    if len(instructions) <= limit:
        return instructions
    starts = "|".join(re.escape(start) for start in (BLOCK_START, *LEGACY_BLOCK_STARTS))
    match = re.search(f"(?:{starts})" + r".*?" + re.escape(BLOCK_END), instructions, re.DOTALL)
    if not match or len(match.group(0)) > limit:
        return instructions[:limit]
    room = limit - len(match.group(0))
    before = instructions[:match.start()][:room]
    after = instructions[match.end():][:room - len(before)]
    if warn:
        logger.warning("Permanent instructions over %d characters: the user's text was truncated to keep the "
                       "learned rules", limit)
    return before + match.group(0) + after


class FeedbackLearner:
    def __init__(self, services: ChatContext, model: str):
        self._services = services
        self._model = model

    def _feedback_items(self, user_id: str | None) -> list[str]:
        """The user's rated answers of every chat space (storage.chat_spaces), the latest of each space first."""
        from engine.storage.space_routing import gather

        found = gather(self._services.database, lambda: self._feedback_here(user_id))
        return found[0] if len(found) == 1 else [item for part in found for item in part][:MAX_FEEDBACK_ITEMS]

    def _feedback_here(self, user_id: str | None) -> list[str]:
        rows = self._services.database.query(
            """SELECT m.content, m.feedback, m.feedback_comment, m.conversation_id, m.seq
               FROM messages m JOIN conversations c ON c.id = m.conversation_id
               WHERE m.feedback IS NOT NULL AND c.user_id IS ? ORDER BY m.seq DESC LIMIT ?""",
            (user_id, MAX_FEEDBACK_ITEMS),
        )
        items = []
        for row in rows:
            question = self._services.database.query(
                "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' AND seq < ? ORDER BY seq DESC LIMIT 1",
                (row["conversation_id"], row["seq"]),
            )
            symbol = "👍" if row["feedback"] == "up" else "👎"
            comment = f"\nComment: {row['feedback_comment']}" if row["feedback_comment"] else ""
            items.append(f"{symbol} Question: {(question[0]['content'] if question else '')[:300]}\n"
                         f"Answer: {(row['content'] or '')[:500]}{comment}")
        return items

    async def learn_for(self, user_id: str | None) -> list[str]:
        items = self._feedback_items(user_id)
        if len(items) < MIN_FEEDBACK_ITEMS:
            return []
        reply = await self._services.ollama.chat(
            self._model, [{"role": "user", "content": LEARNER_PROMPT.format(items="\n\n".join(items))}],
            think=False, options={"temperature": 0.2},
        )
        match = re.search(r"\{.*\}", reply.get("content") or "", re.DOTALL)
        try:
            rules = [str(r).strip() for r in json.loads(match.group(0)).get("rules", []) if str(r).strip()][:5] if match else []
        except json.JSONDecodeError:
            rules = []
        if not rules:
            return []
        if user_id:
            current = self._services.users.get_instructions(user_id)
            self._services.users.set_instructions(user_id, replace_block(current, rules))
        else:
            current = self._services.user_instructions.read()
            self._services.user_instructions.write(replace_block(current, rules))
        logger.info("Rules learned from feedback updated (%s): %d", user_id or "guest", len(rules))
        return rules

    async def learn_all(self) -> None:
        """System job: updates the rules for the guest and for every user with feedback."""
        from engine.storage.space_routing import gather

        database = self._services.database
        user_ids = list(dict.fromkeys(row["user_id"] for rows in gather(database, lambda: database.query(   # every space
            "SELECT DISTINCT c.user_id FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE "
            "m.feedback IS NOT NULL")) for row in rows))
        for user_id in user_ids:
            try:
                await self.learn_for(user_id)
            except Exception as exc:
                logger.warning("Learning from feedback failed (%s): %s", user_id, exc)
