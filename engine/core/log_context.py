"""
Log correlation (AR-22): which turn, chat, scheduler job and sub-agent a log line belongs to, and no secret in it.

Four context variables, set where the work starts: the chat runner (turn_id, conversation_id: the turn task),
the scheduler's _spawn (job_id: the job task) and the agent loop of a sub-agent (agent: its label). asyncio copies
the context into every task created inside, so the lines of a turn's helpers carry its id too, and two turns
running together never mix (each turn is its own task with its own copy).

ContextFilter adds `record.context` ("[t=.. c=.. j=.. a=..] ", empty outside any work) for the "%(context)s" of
the log format; RedactionFilter masks the high-confidence secrets of the coding scanner (secret_scan.redact_secrets:
known-prefix keys, private keys, passwords in URLs, entropy-checked assignments) in the formatted message. Both
sit on the handler, so they also see the lines of every library logger. No exporter, no dependency.

The web server's own lines (one per request, with its whole address) do not pass by that handler: AddressFilter sits on
its loggers (mask_server_addresses) and masks the sign-in that the links and pictures of a page carry in their address.
"""

from __future__ import annotations

import contextvars
import logging
import re
import uuid
from contextlib import contextmanager
from typing import Iterator

FIELDS = (("turn_id", "t"), ("conversation_id", "c"), ("job_id", "j"), ("agent", "a"))
_VARS: dict[str, contextvars.ContextVar] = {name: contextvars.ContextVar(f"log_{name}", default="")
                                             for name, _ in FIELDS}
SHORT_ID = 8                          # characters of a turn id / chat id shown in a line
# The job id of a detached turn a person started to run on its own (a Reproduce run): "detached:<chat id>". Its turn
# task carries it, so "Stop everything of mine" finds it (engine/agents/runs/stop_everything.py)
DETACHED_JOB = "detached:"


def new_turn_id() -> str:
    return uuid.uuid4().hex[:SHORT_ID]


def bind(**fields: str | None) -> list:
    """Sets the given fields in the current context; returns the tokens for unbind()."""
    return [_VARS[name].set(str(value or "")) for name, value in fields.items()]


def unbind(tokens: list) -> None:
    for token in reversed(tokens):
        token.var.reset(token)


@contextmanager
def scope(**fields: str | None) -> Iterator[None]:
    """The fields for the duration of a block (the previous values come back afterwards)."""
    tokens = bind(**fields)
    try:
        yield
    finally:
        unbind(tokens)


async def bound(awaitable, **fields: str | None):
    """Awaits `awaitable` with the fields set: wraps the coroutine of a new task (asyncio.create_task(bound(...)))."""
    with scope(**fields):
        return await awaitable


def field_of(task, name: str) -> str:
    """A field as set in another task's context ("" when unset or not readable: Task.get_context is Python 3.12+).
    A task created inside a job carries the job's id (the turns of a scheduled job: Stop everything of mine)."""
    get_context = getattr(task, "get_context", None)
    return str(get_context().get(_VARS[name], "")) if get_context is not None else ""


def current() -> dict[str, str]:
    """The fields set now (only the non-empty ones)."""
    return {name: value for name in _VARS if (value := _VARS[name].get())}


def prefix() -> str:
    """"[t=.. c=.. j=.. a=..] " for the fields set now; "" when none is."""
    parts = []
    for name, short in FIELDS:
        value = _VARS[name].get()
        if value:
            parts.append(f"{short}={value[:SHORT_ID] if name != 'agent' else value}")
    return f"[{' '.join(parts)}] " if parts else ""


class ContextFilter(logging.Filter):
    """Adds `record.context` (the prefix of the current work) to every record; never drops one."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.context = prefix()
        return True


class RedactionFilter(logging.Filter):
    """Masks secrets in the message of every record (the arguments are merged into it first); never drops one."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:                                  # a broken format string: logging reports it itself
            return True
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        masked, count = _redact(message)
        text, traceback_count = _redact(record.exc_text or "")
        if count:
            record.msg, record.args = masked, None
        if traceback_count:
            record.exc_text = text
        return True


def _redact(text: str) -> tuple[str, int]:
    if not text:
        return text, 0
    from engine.coding.verification.security.secret_scan import redact_secrets
    masked, count = redact_secrets(text)
    address = mask_address(masked)
    return address, count + (address != masked)


# ---------------------------------------------------------------------------
# The sign-in in an address (?token=...: a link or a picture sends no headers)
# ---------------------------------------------------------------------------
_IN_ADDRESS = re.compile(r"([?&](?:(?:access_|refresh_)?token|local_proof|code)=)[^&\s\"'<>#]+", re.IGNORECASE)
SERVER_LOGGERS = ("uvicorn.access", "uvicorn.error")          # HTTP requests; WebSocket openings and errors


def mask_address(text: str) -> str:
    """`text` with the sign-in values of its addresses replaced by ***."""
    return _IN_ADDRESS.sub(r"\1***", text) if "=" in text else text


class AddressFilter(logging.Filter):
    """Masks the addresses among a record's arguments, which stay separate (uvicorn's format reads them one by one)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(mask_address(value) if isinstance(value, str) else value for value in record.args)
        if isinstance(record.msg, str):
            record.msg = mask_address(record.msg)
        return True


def mask_server_addresses() -> None:
    """The filter on the web server's loggers, once (after its configuration, which sets their handlers)."""
    for name in SERVER_LOGGERS:
        server = logging.getLogger(name)
        if not any(isinstance(item, AddressFilter) for item in server.filters):
            server.addFilter(AddressFilter())
