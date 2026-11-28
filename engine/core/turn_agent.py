"""
The agent settings of the turn running now, as the turn's strategies changed them (moved down from
engine.agents.strategy.strategy_overrides in G:001.0076, C4: the model catalogue reads them too).

    agent_of(settings, default)   the current turn's overridden agent view when `settings` (or its agent section) is
                                  what the turn started from, else getattr(settings, "agent", default)

The turn's strategies (engine/agents/strategy/strategy_overrides.py) set TURN for the turn's task; its value has
`applied`, `settings` and `agent`.
"""

from __future__ import annotations

import contextvars
from typing import Any

TURN: contextvars.ContextVar[Any] = contextvars.ContextVar("carlegid_turn_strategies", default=None)


def agent_of(settings: Any, default: Any = None) -> Any:
    state = TURN.get()
    if state is not None and state.applied:
        turn_agent = getattr(state.settings, "agent", None)
        if settings is state.settings or (turn_agent is not None and settings is turn_agent):
            return state.agent
    return getattr(settings, "agent", default)


__all__ = ["TURN", "agent_of"]
