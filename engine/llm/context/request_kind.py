"""
What the requests of the running turn mostly write (INF-6), told by the agents to the model backends.

    EDIT   a code-edit turn: the answer copies large parts of what the context holds (files read, a previous program)
    CODE   a turn that writes a new program: new code, little of it in the prompt
    QUOTE  a turn that rewrites, corrects, translates, summarises or quotes a text the message gives
    CHAT   anything else: new free text

Set in the turn's task (engine/agents/chat/turn_phases/prepare.py), inherited by its child tasks and threads; for a
/v1 request with tools, CODE (tell_api_request); None otherwise outside a turn (titles, memory extraction,
background jobs, a /v1 request without tools). A backend only reads it: today llama-server, whose
prompt-lookup n-gram speculation pays only when the answer repeats the prompt and whose drafters stay on only for the
kinds where they were measured faster (engine/llm/backends/llamacpp/speculation_kind.py, engine/llm/speeds/
drafter_gain.py).
"""

from __future__ import annotations

import contextvars

EDIT, CODE, QUOTE, CHAT = "edit", "code", "quote", "chat"
KINDS = (EDIT, CODE, QUOTE, CHAT)

_KIND: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_kind", default=None)


def set_kind(kind: str | None) -> None:
    """The kind of the running turn's requests (None = not known; an unknown name counts as CHAT)."""
    _KIND.set(kind if kind in KINDS or kind is None else CHAT)


def current() -> str | None:
    return _KIND.get()


def tell_api_request(tools: object) -> None:
    """A request of the compat API (/v1, engine/api/compat) outside a turn: CODE when it carries tools (the coding
    harnesses: OpenCode, Hermes, pi, Codex through /v1/responses), else not known (the drafter rule then decides on
    the mean of the kinds measured). A kind already set (a turn's) is kept."""
    if tools and current() is None:
        set_kind(CODE)
