"""
Log lines written while a temporary chat runs keep their metadata, never its content.

The message template is the engine's own code; its arguments may carry what the person wrote or what a tool read, so
each one is kept only when it is a short single token (an id, a number, a model name, a status) and is otherwise
replaced by its length ("<redacted 812 chars>"); an exception keeps its type, not its text or traceback. The chat's
own id never reaches the log either: the line's work prefix (log_context: its turn and chat ids) becomes
"[temporary chat] " and an argument that is the id becomes "<temporary chat>", so nothing in the log names the chat
once it is gone. Outside a temporary chat nothing is touched (the filter returns at its first line).
"""

from __future__ import annotations

import logging
import re

from engine.core import temporary_scope as scope

OWN_REFUSALS = frozenset({"TemporaryChatRefused"})
PREFIX = "[temporary chat] "
CHAT = "<temporary chat>"
TOKEN = re.compile(r"[\w.:@+-]{1,40}")       # a single token: no space, no path separator


def _kept(value, chat: str = ""):
    if chat and isinstance(value, str) and chat[:8] in value:          # the id, whole or as log_context shortens it
        return CHAT
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, BaseException):
        return f"{type(value).__name__}(<redacted>)"
    text = str(value)
    return text if TOKEN.fullmatch(text) else f"<redacted {len(text)} chars>"


class TemporaryChatFilter(logging.Filter):
    """On the handler before the other filters; never drops a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        layout = scope.current()
        if layout is None:
            return True
        chat = str(getattr(layout, "conversation_id", "") or "")
        if getattr(record, "context", ""):
            record.context = PREFIX
        if isinstance(record.args, dict):
            record.args = {key: _kept(item, chat) for key, item in record.args.items()}
        elif record.args:
            record.args = tuple(_kept(item, chat) for item in record.args)
        if record.exc_info:
            kind = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
            # a refusal of the temporary chat's own guards: its text is CarlEgid's (a table name), never content
            own = kind in OWN_REFUSALS and str(record.exc_info[1] or "")
            record.exc_info, record.exc_text = None, f"{kind}: {own}" if own else f"{kind} (temporary chat: details not logged)"
        record.stack_info = None
        return True
