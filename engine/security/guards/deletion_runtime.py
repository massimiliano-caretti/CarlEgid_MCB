"""
The deletion snapshot (deletion_net.py) around the runs of the agent's code.

Two entry points:

  open_net(tool, arguments, context, plan)   the agent's tools (run_python, run_shell, the persistent terminal and
                                             Python session, run_tests...): right before the run. The snapshot covers
                                             the open project, the chat's working folder, the approved writable paths
                                             (and the run's folder when the run is not isolated). When it cannot be
                                             taken within the limits, the user is asked first (explicit destructive
                                             confirmation: "deletions in these folders could not be protected"); a
                                             refusal, or a context that cannot ask, does not run the command.
  run_sandboxed() (sandbox.py)               every other run of a plan built by plan_for() with writable user trees
                                             (tests, verification commands, project hooks, minimize, traces) gets the
                                             same snapshot automatically, best effort (no dialog: a snapshot that
                                             cannot be taken is logged).

NetHandle.settle() runs after the command: what disappeared without approval is put back, approved deletes go to the
trash, the user is told (status line + a "deletion_guard" card) and the returned note goes into the tool result for
the model. Nothing at all is added when nothing was lost: the prompt stays byte-identical. Every run goes inside
`async with net_guard(net):`, which settles the snapshot also when the run fails or the user stops the turn.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator

from engine.core import stream_events
from engine.core.i18n import mark, msg
from engine.core.ids import new_id
from engine.security.guards import deletion_net
from engine.security.guards.user_files import carlegid_owned, note_created, own_folders, safety_settings
from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)

CARD_KIND = "deletion_guard"
STATUS_RESTORED = mark("CarlEgid restored {count} files the command deleted without your consent")
STATUS_TRASHED = mark("{count} approved deletes kept in the Trash (recoverable)")


@dataclass
class NetHandle:
    context: Any
    snapshot: deletion_net.Snapshot
    approved: deletion_net.Approved = field(default_factory=deletion_net.Approved)
    source: str = ""
    outcome: deletion_net.Outcome | None = None
    git_command: bool = False        # the command runs git: what git moves (branch switch, stash) stays in its history
    settled: bool = False            # settle() ran (or is running): later calls return its note, never settle twice
    note: str = ""

    async def settle(self) -> str:
        """Repairs after the run; returns the note for the model ("" = nothing happened). Idempotent."""
        if self.settled:
            return self.note
        self.settled = True
        self.note = await self._settle()
        return self.note

    async def _settle(self) -> str:
        context = self.context
        services: PermissionsSandbox = context.services
        conversation_id = context.conversation_id
        workspace = _workspace(context)

        def owned(path: Path) -> bool:
            return carlegid_owned(path, services=services, workspace=workspace, conversation_id=conversation_id)

        def keep(original: Path, staged: Path) -> bool:
            from engine.storage.trash import Trash
            return Trash.for_services(services).keep(original, reason="approved delete", conversation_id=conversation_id,
                                                      source=self.source, from_copy=staged) is not None

        def created(paths: list[Path]) -> None:
            note_created(services, conversation_id, paths)

        try:
            outcome = await asyncio.to_thread(deletion_net.settle, self.snapshot, approved=self.approved, owned=owned,
                                              keep_in_trash=keep, note_new=created,
                                              in_history=in_git_history if self.git_command else None)
        except Exception as exc:                                  # never break the tool on the safety net itself
            logger.warning("Deletion snapshot not settled: %s", exc)
            deletion_net.discard(self.snapshot)
            return ""
        self.outcome = outcome
        if not outcome.anything:
            return ""
        await _tell_user(context, outcome, self.source)
        return outcome.note()

    def card(self) -> dict[str, Any] | None:
        return card_for(self.outcome, self.source) if self.outcome is not None and self.outcome.anything else None


def runs_git(command: Any) -> bool:
    """True when a shell line (or argv) runs git somewhere (wrappers, nested shells and pipelines included)."""
    from engine.security.shell.shell_parse import parse_shell
    from engine.security.shell.shell_unwrap import unwrap

    try:
        if isinstance(command, (list, tuple)):
            from engine.security.shell.shell_parse import SimpleCommand
            simples = [SimpleCommand([str(a) for a in command])]
        else:
            simples = parse_shell(str(command or ""))
        return any(invocation.name == "git" for simple in simples for invocation in unwrap(simple))
    except Exception:
        return False


def in_git_history(files: list[tuple[str, str]]) -> set[str]:
    """
    The originals whose exact content the git repository holding them still has as an object (a tracked file a
    branch switch removed, a file a stash took): `git hash-object` of the snapshot copy, then `git cat-file
    --batch-check`. Everything else is not in git and stays restorable.
    """
    import subprocess

    from engine.sandbox.git_safety import git_argv

    found: set[str] = set()
    by_repo: dict[str, list[tuple[str, str]]] = {}
    for original, copy in files:
        folder = Path(original).parent
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            top = subprocess.run(git_argv(folder, "rev-parse", "--show-toplevel"), capture_output=True, text=True,
                                 timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            top = ""
        if top:
            by_repo.setdefault(top, []).append((original, copy))
    for top, items in by_repo.items():
        try:
            hashed = subprocess.run(git_argv(top, "hash-object", "--stdin-paths"), input="\n".join(c for _, c in items),
                                    capture_output=True, text=True, timeout=60).stdout.split()
            if len(hashed) != len(items):
                continue
            checked = subprocess.run(git_argv(top, "cat-file", "--batch-check"), input="\n".join(hashed),
                                     capture_output=True, text=True, timeout=60).stdout.splitlines()
        except (OSError, subprocess.SubprocessError):
            continue
        for (original, _), line in zip(items, checked):
            if not line.endswith(" missing"):
                found.add(original)
    return found


def card_for(outcome: deletion_net.Outcome, source: str) -> dict[str, Any]:
    return {"id": new_id(), "kind": CARD_KIND, "name": "deletion_guard", "source": source[:200],
            "restored": outcome.restored[:50], "restored_count": len(outcome.restored),
            "trashed": outcome.trashed[:50], "emptied_lost": outcome.emptied_lost[:50], "failed": outcome.failed[:50]}


async def _tell_user(context: Any, outcome: deletion_net.Outcome, source: str) -> None:
    try:
        if outcome.restored:
            await context.emit(stream_events.status(msg(STATUS_RESTORED, count=len(outcome.restored))))
        elif outcome.trashed:
            await context.emit(stream_events.status(msg(STATUS_TRASHED, count=len(outcome.trashed))))
    except Exception as exc:
        logger.debug("Deletion guard status not sent: %s", exc)


def _workspace(context: Any) -> Path | None:
    try:
        return context.workspace
    except Exception:
        return None


def roots_for(context: Any, plan: Any = None, extra: list[Path | str] | tuple = ()) -> list[Path]:
    """
    The user's trees a run may write: the chat's working folder and the plan's writable paths (the project included
    when the plan binds it); a run that is not isolated (no plan, profile off, limits only, host) may write the open
    project whatever the plan says.
    """
    roots: list[Path | str | None] = [_workspace(context), *extra]
    if plan is None or not getattr(plan, "isolated", False):
        roots.insert(0, getattr(context, "project_root", None))
        roots.extend(getattr(context, "extra_roots", None) or ())    # /add-dir folders: as the open project
    if plan is not None:
        roots.extend(getattr(plan, "writable", []) or [])
    home = Path(os.path.realpath(Path.home()))
    result = []
    for root in roots:
        if not root:
            continue
        path = Path(os.path.realpath(str(root)))
        if path == home or path == Path(path.anchor):
            continue                                              # HOME itself is never one tree (hidden in the sandbox)
        result.append(path)
    return result


def _take(context: Any, roots: list[Path]) -> deletion_net.Snapshot:
    safety = safety_settings(context.services)
    return deletion_net.take_snapshot(
        roots, deletion_net.store_roots_for(context.services), max_files=int(safety.deletion_snapshot_max_files),
        max_bytes=int(safety.deletion_snapshot_max_bytes), max_seconds=float(safety.deletion_snapshot_max_seconds),
        skip=list(safety.deletion_snapshot_skip or []), excluded=own_folders(context.services, _workspace(context)),
        skip_ignored_build=bool(safety.deletion_snapshot_skip_ignored_build))


def enabled(context: Any) -> bool:
    safety = safety_settings(getattr(context, "services", None))
    return bool(getattr(safety, "deletion_guard", True) and getattr(safety, "deletion_snapshot", True))


async def open_net(tool: "Tool", arguments: dict, context: "ToolContext", plan: Any = None, *,
                   extra_roots: list[Path | str] | tuple = (),
                   approved: deletion_net.Approved | None = None) -> tuple[NetHandle | None, "ToolResult | None"]:
    """
    Snapshot before an agent tool's run: (handle, None) = protected; (None, None) = nothing to protect, the net is off,
    or the user confirmed running unprotected; (None, refusal) = do not run. The plan (when given) is marked so
    run_sandboxed does not take a second snapshot.
    """
    from engine.security.guards.destructive_guard import confirm_assessment, take_confirmed
    from engine.security.guards.destructive_model import SEVERITY_FULL, T_UNPROTECTED, Assessment, Finding

    if approved is None:
        approved = take_confirmed(context, tool.name, arguments) or deletion_net.Approved()
    if plan is not None:
        plan.net_approved = approved
    if not enabled(context):
        if plan is not None:
            plan.net_done = True
        return None, None
    extra = list(extra_roots)
    if plan is not None and not getattr(plan, "isolated", True) and getattr(plan, "net_cwd", None):
        extra.append(plan.net_cwd)                                # not isolated: the run's own folder too
    roots = roots_for(context, plan, extra)
    if plan is not None:
        plan.net_done = True
    try:
        snapshot = await asyncio.to_thread(_take, context, roots)
    except Exception as exc:
        snapshot = deletion_net.Snapshot("", Path("."), [], complete=False, reason=str(exc)[:200])
    if snapshot.complete:
        if not snapshot.roots:
            return None, None
        command = arguments.get("command") if isinstance(arguments, dict) else None
        return NetHandle(context, snapshot, approved, source=f"{tool.name}",
                         git_command=bool(command) and runs_git(command)), None
    if approved.everything:
        return None, None                                         # the user already confirmed any delete of this call
    normal = deletion_net._normal_roots(roots)
    accepted_key = (context.conversation_id, _turn(context), tuple(str(r) for r in normal))
    if accepted_key in _unprotected_accepted:
        logger.info("Deletion snapshot not possible (%s): running unprotected, as the user accepted in this turn",
                    snapshot.reason)
        return None, None
    folders = ", ".join(str(r) for r in normal[:4])
    title = msg(T_UNPROTECTED, reason=snapshot.reason, folders=folders)
    assessment = Assessment([Finding("unprotected", tool.name, title, SEVERITY_FULL, [folders])])
    refusal = await confirm_assessment(tool, arguments, context, assessment)
    if refusal is not None:
        return None, refusal
    # Accepted for these trees for the rest of the turn (one dialog per turn, not one per command); never an approval
    # of any delete: the static confirmations still apply to every call
    _accept_unprotected(accepted_key)
    return None, None


def _accept_unprotected(key: tuple[str, str, tuple[str, ...]]) -> None:
    _unprotected_accepted[key] = None
    while len(_unprotected_accepted) > UNPROTECTED_KEPT:
        _unprotected_accepted.pop(next(iter(_unprotected_accepted)))    # the oldest first (review 2026-10-29)


# (conversation, turn token, trees) the user accepted running without the snapshot (open_net)
# (insertion-ordered: a set's pop() could evict the acceptance just given)
_unprotected_accepted: dict[tuple[str, str, tuple[str, ...]], None] = {}
UNPROTECTED_KEPT = 200


TURN_ATTRIBUTE = "_deletion_net_turn"


def _turn(context: Any) -> str:
    """
    Token of the current turn, scoping an "accept running unprotected" to it. Without a checkpoint token (checkpoints
    off, or no turn opened in this process) the context object of the turn gets its own random token: the acceptance
    must never last the whole chat (an empty token is the same in every turn).
    """
    checkpoints = getattr(context.services, "checkpoints", None)
    try:
        token = str(checkpoints.turn_token(context.conversation_id)) if checkpoints is not None else ""
    except Exception:
        token = ""
    if token:
        return token
    token = getattr(context, TURN_ATTRIBUTE, "")
    if not token:
        token = f"context-{new_id()}"
        try:
            setattr(context, TURN_ATTRIBUTE, token)
        except (AttributeError, TypeError):           # an object that takes no attribute: scoped to this call only
            pass
    return token


def open_internal(context: Any, plan: Any) -> NetHandle | None:
    """Best-effort snapshot for a run that has no dialog of its own (called from run_sandboxed, in a thread)."""
    if not enabled(context):
        return None
    roots = roots_for(context, plan)
    try:
        snapshot = _take(context, roots)
    except Exception as exc:
        logger.warning("Deletion snapshot not taken for an internal run: %s", exc)
        return None
    if not snapshot.complete:
        logger.warning("Deletion snapshot not taken for an internal run (%s): deletions are not protected",
                       snapshot.reason)
        return None
    if not snapshot.roots:
        return None
    return NetHandle(context, snapshot, deletion_net.Approved(), source=getattr(plan, "purpose", "run"))


REFUSED_INTERNAL = (
    "REFUSED by CarlEgid's deletion guard: this command would delete, empty or move away the user's files ({what}) and "
    "it runs without a confirmation dialog (a verification / hook / helper command). Run it with run_shell, which asks "
    "the user explicitly, or change the command.")


def internal_refusal(context: Any, command: list[str] | str, cwd: Path) -> str:
    """
    Static check of a run that has no dialog of its own (run_sandboxed for tests, verification commands, project
    hooks, minimize...): a command the destructive guard would confirm cannot run there; "" = it may run.
    """
    if not getattr(safety_settings(context.services), "deletion_guard", True):
        return ""
    from engine.security.guards.destructive_eval import assess_candidates
    from engine.security.guards.destructive_guard import env_for
    from engine.security.guards.destructive_rules import _argv_candidates, shell_candidates

    try:
        candidates = shell_candidates(command) if isinstance(command, str) else _argv_candidates([str(a) for a in command])
        if not candidates:
            return ""
        assessment = assess_candidates(candidates, env_for(context, cwd))
    except Exception as exc:                                      # fail closed: what cannot be analysed does not run
        logger.warning("Deletion guard: internal command not analysed, refused: %s", exc)
        return REFUSED_INTERNAL.format(what="the command could not be analysed")
    return REFUSED_INTERNAL.format(what=assessment.describe()) if assessment.requires_confirmation else ""


@asynccontextmanager
async def net_guard(handle: NetHandle | None) -> AsyncIterator[NetHandle | None]:
    """
    The run of a protected command: `async with net_guard(net):` around it settles the snapshot however the block
    ends. Success: settled on leaving unless the block already did (net.settle() / settle_into() inside it give the
    note to the result; settle() is idempotent). Error or cancellation (the user stopped the turn): settled all the
    same, shielded from a second cancellation, so what the command deleted without consent is put back and the
    snapshot never stays registered; a failure of the net itself is logged and never hides the original error.
    """
    try:
        yield handle
    except BaseException:
        if handle is not None:
            try:
                await asyncio.shield(handle.settle())
            except asyncio.CancelledError:
                pass                                      # cancelled again: the shielded settle goes on by itself
            except Exception as exc:
                logger.warning("Deletion snapshot not settled after an interrupted run: %s", exc)
        raise
    if handle is not None:
        await handle.settle()


async def settle_into(handle: NetHandle | None, result: "ToolResult") -> "ToolResult":
    """Settles the snapshot and adds its note and card to a tool result (unchanged when nothing was lost)."""
    if handle is None:
        return result
    note = await handle.settle()
    if note:
        result.output = f"{result.output}\n{note}"
        card = handle.card()
        if card is not None:
            result.cards = [*(result.cards or []), card]
    return result
