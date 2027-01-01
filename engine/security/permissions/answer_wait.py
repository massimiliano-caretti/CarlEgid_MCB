"""
How long a permission dialog waits for its answer.

A dialog waits PERMISSION_TIMEOUT_S (10 minutes). When nobody answers one, the person is away, and the next dialogs of
the same chat used to wait as long each: three unanswered dialogs kept one answer still for half an hour. After a dialog
expired, the next ones of that chat wait AWAY_WAIT_S, until a sign of the person: an answer to a dialog, a message
written while the agent works (seen()), or a new turn (PermissionManager.begin_turn).

Only the wait changes: a dialog without an answer is still a refusal of that call, told to the model as unanswered, and
nothing is ever approved for the person. A pause made to wait for a person (WAITS_IN_FULL) keeps its whole time.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict

logger = logging.getLogger("engine.security.permissions")

AWAY_WAIT_S = 120.0                  # enough for who is reading the chat and did not notice the first dialog
MAX_CHATS = 512
WAITS_IN_FULL = frozenset({"graph_interrupt"})      # a graph's pause for a person (engine/agents/recipes/graph_interrupt.py)


class AnswerWait:
    """The chats whose latest dialog nobody answered."""

    def __init__(self) -> None:
        self._silent: OrderedDict[str, None] = OrderedDict()

    def seconds(self, conversation_id: str, tool_name: str, full: float) -> float:
        if conversation_id in self._silent and tool_name not in WAITS_IN_FULL:
            return min(full, AWAY_WAIT_S)
        return full

    def seen(self, conversation_id: str) -> None:
        """The person gave a sign in this chat: the next dialog waits its whole time again."""
        self._silent.pop(conversation_id, None)

    async def answer(self, future: asyncio.Future, conversation_id: str, tool_name: str, full: float) -> str | None:
        """The decision of a dialog, or None when nobody answered in time."""
        limit = self.seconds(conversation_id, tool_name, full)
        try:
            decision = await asyncio.wait_for(future, timeout=limit)
        except asyncio.TimeoutError:
            self._silent[conversation_id] = None
            self._silent.move_to_end(conversation_id)
            while len(self._silent) > MAX_CHATS:
                self._silent.popitem(last=False)
            logger.info("Permission request expired after %.0f s: %s", limit, tool_name)
            return None
        self.seen(conversation_id)
        return decision
