"""
Permission dialogs held while the user is away (SG-9, engine/agents/away/): the permission manager's side.

A chat in away mode never shows a dialog that would wait for nobody: at the point where PermissionManager.request()
would emit it (everything that settles a call without the user has run first: auto policies, rules, grants, full
access, chat grants, the guardian), the call is handed to the away desk, which queues it for the user's return, and
the request answers False with report "by" = HELD. Nothing is approved for the user and the action does not run.
A destructive confirmation is held the same way (and on the return it asks again, with its preview).

On the return the user decides on one card: an action he allows there is approved ONCE, for exactly that call (same
chat, tool and arguments), when the model makes it again (approve / take_approval), within APPROVAL_TTL_S; a
destructive action is never pre-approved (its explicit confirmation is asked again).

Zero cost when nobody is away: request() looks at `busy` (two empty containers) and nothing else.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from typing import Any

HELD = "away"                       # report "by" of a held call (the audit log, the loop's message)
BATCH = "away_batch"                # report "by" of a call the user approved on the return card
APPROVAL_TTL_S = 3600               # an approval on the card waits this long for the model's call
MAX_APPROVALS = 64
MAX_HELD_MARKS = 256
ARGUMENT_CHARS = 600                # a long argument value is shortened for the card (the decision is on the full call)


def call_hash(key: tuple[str, str, str]) -> str:
    """A short stable name of one exact call (chat, tool, arguments): what the card's approval refers to."""
    return hashlib.sha256("\x1f".join(key).encode("utf-8", "replace")).hexdigest()[:24]


def shown(arguments: Any) -> dict:
    """The arguments as the card shows them: every long string value shortened."""
    if not isinstance(arguments, dict):
        return {}
    return {str(name): (value[:ARGUMENT_CHARS] + "…" if isinstance(value, str) and len(value) > ARGUMENT_CHARS
                        else value if isinstance(value, (str, int, float, bool)) or value is None
                        else str(value)[:ARGUMENT_CHARS])
            for name, value in list(arguments.items())[:20]}


class AwayHold:
    """The chats whose user is away and the calls approved on a return card; `desk` queues what is held."""

    def __init__(self) -> None:
        self.chats: set[str] = set()
        self.desk: Any = None               # engine/agents/away/desk.AwayDesk (set when it is made)
        self._approved: OrderedDict[str, float] = OrderedDict()
        self._held: OrderedDict[str, None] = OrderedDict()   # calls held, read once by the loop (its message)

    @property
    def busy(self) -> bool:
        return bool(self.chats or self._approved)

    def of(self, conversation_id: str) -> bool:
        return bool(conversation_id) and conversation_id in self.chats

    def set(self, conversation_id: str, away: bool) -> None:
        if away:
            self.chats.add(conversation_id)
        else:
            self.chats.discard(conversation_id)

    # ------------------------------------------------------------------ #
    # Holding a dialog
    # ------------------------------------------------------------------ #

    def hold(self, key: tuple[str, str, str], item: dict, settled: dict | None = None) -> bool:
        """True when the call's chat is away and the desk queued it (settled["by"] = HELD): the call does not run."""
        conversation_id = key[0]
        if conversation_id not in self.chats or self.desk is None:
            return False
        name = call_hash(key)
        try:
            self.desk.hold_permission(conversation_id, {**item, "call": name})
        except Exception:                       # a queue that fails must never let the call through
            pass
        self._held[name] = None
        while len(self._held) > MAX_HELD_MARKS:
            self._held.popitem(last=False)
        if settled is not None:
            settled["by"] = HELD
        return True

    def took_held(self, key: tuple[str, str, str]) -> bool:
        """True (once) when this call was held: the loop tells the model it waits for the user, not that he refused."""
        if not self._held:
            return False
        return self._held.pop(call_hash(key), False) is None

    # ------------------------------------------------------------------ #
    # The return card's approvals
    # ------------------------------------------------------------------ #

    def approve(self, name: str) -> None:
        """The user allowed this held call on the return card: approved once when the model makes it again."""
        self._approved[name] = time.monotonic() + APPROVAL_TTL_S
        self._approved.move_to_end(name)
        while len(self._approved) > MAX_APPROVALS:
            self._approved.popitem(last=False)

    def take_approval(self, key: tuple[str, str, str]) -> bool:
        if not self._approved:
            return False
        expires = self._approved.pop(call_hash(key), None)
        return expires is not None and expires >= time.monotonic()


def held_item(tool_name: str, arguments: dict, summary: str, warning: str = "", extra: dict | None = None,
              destructive: bool = False) -> dict:
    """What the card shows of a held call (never the secrets: `arguments` are the dialog's redacted ones)."""
    item = {"kind": "destructive" if destructive else "permission", "tool": tool_name, "summary": str(summary or ""),
            "warning": str(warning or ""), "arguments": shown(arguments)}
    installs = (extra or {}).get("package_install")
    if installs:
        item["installs"] = installs
    return item
