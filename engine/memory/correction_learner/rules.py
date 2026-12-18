"""Learned rules as feedback memories: their text, origin, similar ones, saving."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from engine.core import stream_events

if TYPE_CHECKING:
    pass

from engine.memory.correction_learner.common import (
    LEARNED_MARK,
    MAX_RULE_CHARS,
    MERGE_SIMILARITY,
    ORIGIN_EXPLICIT,
    ORIGIN_PATTERN,
)


EVENT_TYPE = "memory_learned"


# --------------------------------------------------------------------------- #
# Saving / merging feedback memories
# --------------------------------------------------------------------------- #

@dataclass
class LearnedRule:
    memory: dict[str, Any]
    created: bool
    previous: dict[str, str] | None = None     # description/content before a merge (for Undo)

    def notice(self, conversation_id: str) -> stream_events.StreamEvent:
        return stream_events.StreamEvent(EVENT_TYPE, {
            "memory_id": self.memory["id"], "rule": self.memory["description"], "created": self.created,
            "previous": self.previous, "conversation_id": conversation_id,
        })


def rule_origin(content: str) -> str:
    """explicit (the user said it) | confirmed (a proposal the user accepted); older learned rules are explicit."""
    match = ORIGIN_PATTERN.search(content or "")
    return match.group(1) if match else ORIGIN_EXPLICIT


def feedback_content(rule: str, why: str = "", how: str = "", scope: str = "", origin: str = ORIGIN_EXPLICIT,
                     words: str = "") -> str:
    """The memory's text; words: the user's own wording when the rule is a more general one (never lost)."""
    lines = [rule.strip()]
    if words.strip() and " ".join(words.split()).lower() != " ".join(rule.split()).lower():
        lines.append(f'User\'s words: "{" ".join(words.split())}"')
    if why.strip():
        lines.append(f"Why: {why.strip()}")
    if how.strip():
        lines.append(f"How to apply: {how.strip()}")
    if scope:
        lines.append(f"Scope: {scope}")
    lines.append(f"({LEARNED_MARK} {date.today().isoformat()}; origin: {origin}.)")
    return "\n".join(lines)


async def find_similar_feedback(long_term, text: str, user_id: str | None, exclude: set[str] | None = None) -> dict | None:
    """The existing feedback memory that says the same thing (embedding similarity >= MERGE_SIMILARITY)."""
    try:
        results = await long_term.search(text, top_k=5, min_similarity=MERGE_SIMILARITY, user_id=user_id, mark_used=False)
    except TypeError:                                        # a search without mark_used (tests, old stores)
        results = await long_term.search(text, top_k=5, min_similarity=MERGE_SIMILARITY, user_id=user_id)
    for memory in results or []:
        if (memory.get("type") == "feedback" and float(memory.get("score") or 0) >= MERGE_SIMILARITY
                and memory.get("id") not in (exclude or set())):
            return memory
    return None


async def save_feedback(long_term, rule: str, content: str, user_id: str | None, conversation_id: str | None,
                        description: str | None = None, exclude: set[str] | None = None,
                        actor: str = "correction") -> LearnedRule:
    """Saves a feedback rule, merging it into the same rule already saved (by similarity or by name). actor: who
    made it, kept in the memory's history (history.ACTOR_CORRECTION, or ACTOR_PROPOSAL for a proposal saved)."""
    from engine.memory.long_term_memory import slugify

    description = (description or rule)[:MAX_RULE_CHARS]
    similar = await find_similar_feedback(long_term, f"{description}. {content}", user_id, exclude)
    if similar is None:
        similar = long_term.get_by_name(slugify(rule)[:50], user_id)
        if similar is not None and similar["id"] in (exclude or set()):
            similar = None
    if similar is not None:
        previous = {"description": similar["description"], "content": similar["content"], "type": similar["type"]}
        updated = await long_term.update_and_reembed(similar["id"], content=content, description=description,
                                                     type="feedback", actor=actor, action="merged")
        return LearnedRule(updated or similar, False, previous)
    memory = await long_term.save(content=content, description=description, memory_type="feedback",
                                  name=slugify(rule)[:50], source_conversation_id=conversation_id, user_id=user_id,
                                  actor=actor)
    return LearnedRule(memory, True)


def parse_rule(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None
