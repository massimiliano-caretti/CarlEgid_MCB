"""
What the requests of the running turn mostly write (INF-6), told by the agents to the model backends.

    EDIT   a code-edit turn: the answer copies large parts of what the context holds (files read, a previous program)
    QUOTE  a turn that rewrites, corrects, translates, summarises or quotes a text the message gives
    CHAT   anything else: new free text

Set in the turn's task (engine/agents/chat/turn_phases/prepare.py), inherited by its child tasks and threads; None
outside a turn (titles, memory extraction, background jobs). A backend only reads it: today llama-server, whose
prompt-lookup n-gram speculation pays only when the answer repeats the prompt
(engine/llm/backends/llamacpp/speculation_kind.py).
"""

from __future__ import annotations

import contextvars

EDIT, QUOTE, CHAT = "edit", "quote", "chat"
KINDS = (EDIT, QUOTE, CHAT)

_KIND: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_kind", default=None)


def set_kind(kind: str | None) -> None:
    """The kind of the running turn's requests (None = not known; an unknown name counts as CHAT)."""
    _KIND.set(kind if kind in KINDS or kind is None else CHAT)


def current() -> str | None:
    return _KIND.get()
