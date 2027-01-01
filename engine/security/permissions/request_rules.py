"""
Permission rules carried by one chat request (`carlegid --allowed-tools / --disallowed-tools / --permission-mode
accept_edits`, POST /api/chat "permission_rules"): one more rule layer of the chat, source "this request".

They are rules of the T14 rule engine (permission_rules.py) like every other source, so they can only:
  - restrict: a deny refuses the call (a whole-tool deny takes the tool out of the turn), an ask asks every time;
  - allow within the existing policy: an allow skips only a plain dialog, never what always asks (outward actions,
    package installs, the destructive guard's explicit confirmation, D64 / D65 hardware dialogs, D67 dynamic
    programs, sensitive files, an impact category or a path rule that asks, the sandbox: rule_check.py), and a
    deny or ask of any other source still wins (deny > ask > allow). A network user's allow rules are dropped
    (rule_sources.rules_for_conversation).

Kept per chat from the start of the request's turn until the chat's next turn replaces them, so the work the turn
leaves running (delegated agents, background jobs of the same chat) keeps the same restrictions. Process memory
only: a request that wants them again sends them again (the CLI does, with every message).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from engine.security.permissions.permission_rules import EFFECTS, Rule, parse_entries, validate_entries

SOURCE_REQUEST = "this request"
MAX_CHATS = 4096                       # chats remembered (the oldest forgotten first)

_lock = threading.Lock()
_rules: OrderedDict[str, list[Rule]] = OrderedDict()


def validated(raw: Any) -> dict[str, list[str]] | None:
    """The request's {allow, deny, ask} block as stored (None when empty); PermissionRuleError when not understood."""
    if raw in (None, {}, ""):
        return None
    if not isinstance(raw, dict) or set(raw) - set(EFFECTS):
        from engine.security.permissions.permission_rules import PermissionRuleError
        raise PermissionRuleError("permission_rules must be an object with allow / deny / ask lists")
    block = validate_entries(raw)
    return block if any(block.values()) else None


def begin(conversation_id: str | None, raw: Any) -> None:
    """The rules of the turn that starts now in this chat (none: the chat's earlier request rules are dropped)."""
    if not conversation_id:
        return
    rules = parse_entries(raw, SOURCE_REQUEST) if raw else []
    with _lock:
        _rules.pop(conversation_id, None)
        if rules:
            _rules[conversation_id] = rules
            while len(_rules) > MAX_CHATS:
                _rules.popitem(last=False)


def rules_of(conversation_id: str | None) -> list[Rule]:
    """The request rules in force in this chat ([] = none)."""
    if not conversation_id:
        return []
    with _lock:
        return list(_rules.get(conversation_id, ()))


def reset() -> None:
    with _lock:
        _rules.clear()
