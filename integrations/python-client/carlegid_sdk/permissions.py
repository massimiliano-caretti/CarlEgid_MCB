"""
The script's side of CarlEgid's permission dialogs.

    can_use_tool(tool, input, context) -> "allow" | "deny" | "ask" | Allow(always=...) | Deny(reason) | Ask()
                                          (a plain function or a coroutine function)

  allow   answered "allow_once" (Allow(always=True): "allow_always", this chat) through POST /api/permissions/{id}
  deny    answered "deny"
  ask     not answered: the dialog stays in CarlEgid's interface for the owner (the plan's "otherwise=ask_me")

Hard limits the SDK never passes (docs/SDK_PLAN.md section 4): a DESTRUCTIVE request (deleting or overwriting the
owner's files) is never approved by a script, an "allow" for it is turned into "ask"; the engine itself keeps the
protected paths, the sandbox, the network gate and the dialogs that always ask. The permission route answers only
for the chat's own account (owner only: a network account's token gets no computer access anyway).
Without a callback the fallback decides: "ask" (default) or "deny" (unattended runs). A callback that raises denies
the request at once (the engine is never left waiting) and the error goes on to the script.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Union

ALLOW_ONCE, ALLOW_ALWAYS, DENY = "allow_once", "allow_always", "deny"
ASK = ""                                                   # no answer: the owner decides in the interface
FALLBACKS = ("ask", "deny")


# --------------------------------------------------------------------------- #
# Results a callback may return
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Allow:
    always: bool = False                                   # allow_always: the rest of this chat


@dataclass(frozen=True)
class Deny:
    reason: str = ""


@dataclass(frozen=True)
class Ask:
    pass


@dataclass
class ToolPermissionContext:
    request_id: str
    conversation_id: str | None
    summary: str = ""
    warning: str = ""
    destructive: bool = False
    folder: str = ""
    raw: dict = field(default_factory=dict, repr=False)


PermissionResult = Union[str, Allow, Deny, Ask, None]
CanUseTool = Callable[[str, dict, ToolPermissionContext], Union[PermissionResult, Awaitable[PermissionResult]]]


# --------------------------------------------------------------------------- #
# From a callback's answer to the engine's decision
# --------------------------------------------------------------------------- #

def decision_of(result: PermissionResult, destructive: bool) -> str:
    """allow_once | allow_always | deny | "" (left to the owner). Anything not understood is a denial."""
    if isinstance(result, Allow) or result in ("allow", ALLOW_ONCE, ALLOW_ALWAYS):
        if destructive:
            return ASK                                     # never a script's approval of a destructive action
        always = (isinstance(result, Allow) and result.always) or result == ALLOW_ALWAYS
        return ALLOW_ALWAYS if always else ALLOW_ONCE
    if isinstance(result, Ask) or result == "ask":
        return ASK
    return DENY


def context_of(event: dict, conversation_id: str | None) -> ToolPermissionContext:
    return ToolPermissionContext(request_id=str(event.get("request_id") or ""), conversation_id=conversation_id,
                                 summary=str(event.get("summary") or ""), warning=str(event.get("warning") or ""),
                                 destructive=bool(event.get("destructive")), folder=str(event.get("folder") or ""),
                                 raw=event)


async def decide(callback: CanUseTool | None, fallback: str, event: dict, conversation_id: str | None) -> str:
    """The decision for one permission_request event (the callback awaited when it is a coroutine)."""
    destructive = bool(event.get("destructive"))
    if callback is None:
        return ASK if fallback == "ask" else DENY
    arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
    answer: Any = callback(str(event.get("tool") or ""), arguments, context_of(event, conversation_id))
    if inspect.isawaitable(answer):
        answer = await answer
    return decision_of(answer, destructive)
