"""
Per-turn denial memory (setting agent.denial_memory, on by default).

Live 2026-12-01 (T54 client matrix, docs/research/2026-12-01-t54-client-matrix.md): a 4B model whose write_file was
DENIED in the permission dialog proposed the same write again through another tool in the same turn, and the user got
a second dialog for what they had just refused. The refusal text alone ("do not retry it") does not hold a small model.

When the user denies a permission dialog, what the denied call targets is remembered for the rest of the turn, per chat:

  - the files it would write, edit or delete: a write tool's target paths (write_scope.written_paths, resolved against
    the chat's code root like the path rules do) and the destinations of a read tool that writes
    (call_paths.call_write_targets); for a command or a script (run_shell, shell_session, run_python, python_session
    and the tools with call_impact) the writes and deletes of its impact (impact/, the same parser as the path rules);
  - the command (run_shell, shell_session) or the code (run_python, python_session), whitespace normalised;
  - the hosts an outward call reaches: the impact's hosts (not those of a package install: the install has its own
    refusal) and the browser's "site:" scope (Tool.permission_plan);
  - the call itself (tool and arguments): any tool repeated identically.

A later call of the same turn that shares one of them (writes or deletes the same path, deletes a folder holding it, runs
the identical command or code, reaches the same host, or repeats the call) is refused without running it and without a
dialog, whichever way it would have been approved: the refusal names the earlier denial, and the audit log records the
call as denied with "earlier denial in this turn" (engine/agents/loop/tools.py). Reading a denied file stays allowed.

The denials of the destructive guard's own dialog (engine/security/guards/destructive_guard.py: a delete, a deferred
dialog) are remembered too, with the paths the guard would have deleted.

An expired dialog (nobody answered in its 10 minutes) counts as a denial, worded "not answered"; a stopped chat does not
(its turn ends). The turn is the permission manager's (PermissionManager.begin_turn at every user message, the grants'
turn counter): a new message clears the memory, so the user can then say yes. Off: nothing is remembered or checked.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import weakref
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext

logger = logging.getLogger(__name__)

# The text argument holding the command (shell) or the code (Python) of the tools whose text is a target
COMMAND_ARGUMENTS = {"run_shell": ("shell", "command"), "shell_session": ("shell", "command"),
                     "run_python": ("python", "code"), "python_session": ("python", "code")}
MAX_CHATS = 256                                  # chats remembered at once (the oldest go first)
MAX_DENIALS = 64                                 # denials remembered per chat and turn
AUDIT_LABEL = "earlier denial in this turn"      # decided_by of the refused call in the audit log

# Model-facing (English). Live 2026-12-19: "go on with the rest of the work" after an unanswered dialog was read as
# "do it another way": the model rebuilt the refused 3D render by hand (shell, a 377 MB download). Every refusal text
# now says that the same result must not be reached another way.
OTHER_WAYS = "shell commands, downloads, installs, other tools"
DENIED_PERMISSION = ("the user DENIED the permission for this action. Do not retry it, and do not reach the same result "
                     f"another way ({OTHER_WAYS}): propose an alternative to the user.")
UNANSWERED_PERMISSION = ("the permission dialog for this action was NOT answered (the person may be away): nothing was "
                         "done. It is not a refusal, but the action needs the person's OK: do not repeat it now, and do "
                         f"not reach the same result another way ({OTHER_WAYS}). Do only the work that does not need it, "
                         "and in your final answer say what this action is for and ask the person to allow it.")
REFUSAL = ("refused without a dialog: the user denied {action} on {target} earlier in this turn; do not try it again, "
           f"and do not reach the same result another way ({OTHER_WAYS}): ask the user or propose an alternative.")
UNANSWERED = ("refused without a dialog: the permission dialog for {action} on {target} was not answered earlier in "
              "this turn (the person may be away); do not try it again, and do not reach the same result another way "
              f"({OTHER_WAYS}): do only the work that does not need it and, in your final answer, say what it is for "
              "and ask the person to allow it.")
SAME_CALL = "the same call"


@dataclass(frozen=True)
class CallTargets:
    """What a call acts on, as the denial memory compares it."""
    tool: str
    call_key: str                                # tool + canonical arguments
    writes: tuple[Path, ...] = ()
    deletes: tuple[Path, ...] = ()
    command: str = ""                            # "shell:<command>" / "python:<code>", whitespace normalised
    hosts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Denial:
    targets: CallTargets
    expired: bool = False                        # the dialog was not answered


class DenialMemory:
    """The denials of the current turn of each chat (bounded)."""

    def __init__(self) -> None:
        self._chats: OrderedDict[str, tuple[int, list[Denial]]] = OrderedDict()

    def record(self, conversation_id: str, turn: int, denial: Denial) -> None:
        stored = self._chats.get(conversation_id)
        denials = stored[1] if stored is not None and stored[0] == turn else []
        if len(denials) < MAX_DENIALS:
            denials.append(denial)
        self._chats[conversation_id] = (turn, denials)
        self._chats.move_to_end(conversation_id)
        while len(self._chats) > MAX_CHATS:
            self._chats.popitem(last=False)

    def denials(self, conversation_id: str, turn: int) -> list[Denial]:
        stored = self._chats.get(conversation_id)
        return list(stored[1]) if stored is not None and stored[0] == turn else []


# One memory per permission manager (a test's own manager starts empty); a double that cannot be weakly referenced
# has none (the feature is then off for it)
_MEMORIES: "weakref.WeakKeyDictionary[Any, DenialMemory]" = weakref.WeakKeyDictionary()


def memory_of(permissions: Any) -> DenialMemory | None:
    try:
        memory = _MEMORIES.get(permissions)
        if memory is None:
            memory = _MEMORIES[permissions] = DenialMemory()
        return memory
    except TypeError:
        return None


def _active(context: "ToolContext") -> tuple[DenialMemory, int] | None:
    """(the memory, the chat's current turn) when agent.denial_memory is on; None = off (today's behaviour)."""
    services: PermissionsSandbox = getattr(context, "services", None)
    agent = getattr(getattr(services, "settings", None), "agent", None)
    if getattr(agent, "denial_memory", False) is not True:
        return None
    permissions = getattr(services, "permissions", None)
    current_turn = getattr(getattr(permissions, "grants", None), "current_turn", None)
    memory = memory_of(permissions) if permissions is not None and callable(current_turn) else None
    if memory is None:
        return None
    return memory, int(current_turn(context.conversation_id) or 0)


# ---------------------------------------------------------------------------
# The targets of a call
# ---------------------------------------------------------------------------

NOT_TARGETS = (Path("/dev"), Path("/proc"))      # "2>/dev/null" names no file of the user's


def _real(paths: Iterable[Any]) -> tuple[Path, ...]:
    found: list[Path] = []
    for path in paths or ():
        try:
            real = Path(os.path.realpath(path))
        except (TypeError, ValueError, OSError):     # a NUL byte, not a path: nothing to compare
            continue
        if real not in found and not any(real == root or real.is_relative_to(root) for root in NOT_TARGETS):
            found.append(real)
    return tuple(found)


def call_key(tool_name: str, arguments: Any) -> str:
    try:
        return f"{tool_name}:{json.dumps(arguments, sort_keys=True, default=str)}"
    except (TypeError, ValueError):
        return f"{tool_name}:{arguments!r}"


def command_of(tool_name: str, arguments: Any) -> str:
    """The command or code of a shell / Python call, whitespace normalised ("" = none)."""
    kind, key = COMMAND_ARGUMENTS.get(tool_name, ("", ""))
    if not kind or not isinstance(arguments, dict):
        return ""
    if tool_name == "shell_session" and arguments.get("action") not in (None, "", "run", "start"):
        return ""
    text = " ".join(str(arguments.get(key) or "").split())
    return f"{kind}:{text}" if text else ""


def call_targets(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any = None, scope: str = "",
                 deletes: Iterable[Any] = ()) -> CallTargets:
    """
    The targets of a call (module docstring). `impact`: the one the path rules step computed (a command, a script, a
    tool with call_impact); `scope`: the permission plan's scope ("site:<host>" for the browser); `deletes`: paths a
    guard would delete (the destructive guard's assessment).
    """
    writes: list[Any] = []
    removed: list[Any] = list(deletes or ())
    hosts: list[str] = []
    try:
        if impact is not None:
            writes = list(getattr(impact, "writes", []))
            removed += list(getattr(impact, "deletes", []))
            if not getattr(impact, "packages", None):
                hosts = [str(host).lower() for host in getattr(impact, "hosts", []) or [] if str(host) not in ("", "*")]
        else:
            from engine.security.permissions.write_scope import written_paths
            from engine.tools.framework.call_paths import call_write_targets

            writes = [*written_paths(tool, arguments, context, None), *call_write_targets(tool, arguments, context)]
    except Exception as exc:                     # a malformed argument: the command and the call still count
        logger.debug("Targets of %s not determined for the denial memory: %s", tool.name, exc)
    if scope.startswith("site:") and scope[5:]:
        hosts.append(scope[5:].lower())
    return CallTargets(tool=tool.name, call_key=call_key(tool.name, arguments), writes=_real(writes),
                       deletes=_real(removed), command=command_of(tool.name, arguments),
                       hosts=tuple(dict.fromkeys(hosts)))


async def _with_impact(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any, scope: str,
                       deletes: Iterable[Any]) -> CallTargets:
    """call_targets, working out the impact (in a thread) of an impact-aware call whose impact was not given."""
    if impact is None:
        from engine.security.permissions.impact import IMPACT_TOOLS, impact_for_call

        if tool.name in IMPACT_TOOLS or callable(getattr(tool, "call_impact", None)):
            try:
                impact = await asyncio.to_thread(impact_for_call, tool.name, arguments, context)
            except Exception as exc:
                logger.debug("Impact of %s not determined for the denial memory: %s", tool.name, exc)
    return call_targets(tool, arguments, context, impact, scope, deletes)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def _shown_command(command: str) -> str:
    text = command.split(":", 1)[1] if ":" in command else command
    return f"'{text[:160]}{'...' if len(text) > 160 else ''}'"


def shared_target(denied: CallTargets, call: CallTargets) -> str:
    """The target the call shares with a denied one, as the refusal names it ("" = none)."""
    if call.command and call.command == denied.command:
        return _shown_command(call.command)
    denied_paths = (*denied.writes, *denied.deletes)
    for path in (*call.writes, *call.deletes):
        if path in denied_paths:
            return str(path)
    for folder in call.deletes:                  # deleting a folder deletes the denied file inside it
        for path in denied_paths:
            if path.is_relative_to(folder):
                return str(path)
    for host in call.hosts:
        if host in denied.hosts:
            return host
    return SAME_CALL if call.call_key == denied.call_key else ""


def conflict(denials: list[Denial], call: CallTargets) -> tuple[Denial, str] | None:
    """The latest denial the call runs into, with the shared target; None = none."""
    for denial in reversed(denials):
        target = shared_target(denial.targets, call)
        if target:
            return denial, target
    return None


def refusal_text(denial: Denial, target: str) -> str:
    return (UNANSWERED if denial.expired else REFUSAL).format(action=denial.targets.tool, target=target)


# ---------------------------------------------------------------------------
# Entry points: the agent loop's permission step and the destructive guard
# ---------------------------------------------------------------------------

async def refusal_for(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any = None,
                      scope: str = "") -> str:
    """
    The refusal of a call that runs into a denial of this turn ("" = go on). Nothing is computed when the chat has
    no denial in this turn (the usual case: one dictionary lookup).
    """
    active = _active(context)
    if active is None:
        return ""
    memory, turn = active
    denials = memory.denials(context.conversation_id, turn)
    if not denials:
        return ""
    try:
        found = conflict(denials, await _with_impact(tool, arguments, context, impact, scope, ()))
    except Exception as exc:                     # the memory must never break the permission step
        logger.warning("Denial memory not checked for %s: %s", tool.name, exc)
        return ""
    if found is None:
        return ""
    logger.info("Call of %s refused: it targets %s, denied earlier in this turn", tool.name, found[1])
    return refusal_text(*found)


async def remember(tool: "Tool", arguments: dict, context: "ToolContext", impact: Any = None, scope: str = "",
                   expired: bool = False, deletes: Iterable[Any] = ()) -> None:
    """Remembers a denied (or unanswered) call for the rest of the turn."""
    active = _active(context)
    if active is None:
        return
    memory, turn = active
    try:
        targets = await _with_impact(tool, arguments, context, impact, scope, deletes)
    except Exception as exc:
        logger.warning("Denial of %s not remembered: %s", tool.name, exc)
        return
    memory.record(context.conversation_id, turn, Denial(targets, expired=bool(expired)))
