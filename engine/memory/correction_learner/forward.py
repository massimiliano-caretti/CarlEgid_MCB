"""
A lasting rule set while sub-agents of the chat are at work reaches them too (the owner, 2026-12-18): the rule saved
before the answer (early.py), after the turn (learner.py) or confirmed from a proposal card (routes/knowledge/
proposals.py) is posted to the inbox of every run of that chat working for the same user (engine/agents/delegation/
inbox.py forward_rule), read at its next step. The "Learned" notice then carries `forwarded` (how many) and the
interface adds one line ("Rule forwarded to 1 working agent").

The inbox module is looked up in sys.modules: before the engine's first sub-agent run no run can be at work, and a chat
with no run at work costs one dict lookup.
"""

from __future__ import annotations

import sys

from engine.core import stream_events
from engine.memory.correction_learner.common import logger

INBOX = "engine.agents.delegation.inbox"


def forward(conversation_id: str | None, user_id: str | None, rule: str) -> int:
    """How many runs at work received the rule (0: none at work, or it failed: never raises)."""
    inbox = sys.modules.get(INBOX)
    if inbox is None or not conversation_id or not str(rule or "").strip():
        return 0
    try:
        return int(inbox.forward_rule(conversation_id, user_id, str(rule)))
    except Exception as exc:                                    # a help: the rule is saved in any case
        logger.warning("Rule not forwarded to the agents at work: %s", exc)
        return 0


def with_count(event: stream_events.StreamEvent, count: int) -> stream_events.StreamEvent:
    """The "Learned" notice, with how many agents at work got the rule (nothing added when none did)."""
    if count:
        event.data["forwarded"] = count
    return event
