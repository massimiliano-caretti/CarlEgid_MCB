"""
A change asked, no file changed: the turn must not end in a "done" with an empty diff.

Bench 2026-12-12 / PC-7: answers like "Done. Added half(x) to calc.py" or "Changed invoicing/totals.py: ..." came
back with an empty diff. Nothing caught it:

  - the final gate (final_gate.py) returned at once when the edit tools had changed no file (`modified_files` empty);
  - the claim check judged "fixed" / "complete" with zero edits as verified as soon as a test ran
    (TurnEvidence.verified_after_last_change: nothing edited = nothing to verify), and it had no claim kind for
    "I changed / added X" at all.

Here, deterministic and without a model:

  change_requested(loop)   the request asks for a change: the Intent Contract's action is modify / create and not
                           read-only (the deterministic detectors when there is no contract); never in plan mode or a
                           read-only turn
  project_changed(loop)    True when the edit tools changed a file, or the commands of the turn changed the project
                           (their snapshot, command_snapshot.py, against the tree now; caches and build folders
                           left out); None when it cannot be told (no snapshot), which never blocks anything
  finding(loop)            the final gate's line when both say so (once per turn: the model then makes the change,
                           or says plainly why nothing changed)
  annotate(evidence, loop) the claim check's two facts: a claim that the work is done or a file was changed, with
                           nothing changed, is contradicted (claims.judge)
"""

from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger(__name__)

FINDING = "the request asks for a change, but no file of the project was changed in this turn"
NOTED_ATTRIBUTE = "_no_change_noted"


def change_requested(loop: Any) -> bool:
    """The turn's request asks to change or create something in the project (never raises)."""
    try:
        context = loop._ctx
        if getattr(context, "plan_mode", False) or getattr(context, "read_only_request", False) \
                or getattr(context, "project_root", None) is None:
            return False
        from engine.agents.intent.detectors import CREATE, MODIFY, action_of
        intent = getattr(loop, "intent", None)
        if intent is not None:
            return getattr(intent, "action", "") in (MODIFY, CREATE) and not getattr(intent, "read_only", False)
        from engine.coding.verification.request_checks import request_of
        text = request_of(loop)
        return bool(text) and action_of(text, coding=True) in (MODIFY, CREATE)
    except Exception as exc:                      # a help: never a reason to stop the turn
        logger.debug("Change request not read: %s", exc)
        return False


def project_changed(loop: Any) -> bool | None:
    """Did the turn change the project? None = it cannot be told (a command ran and its snapshot is not there)."""
    if getattr(loop, "modified_files", None):
        return True
    from engine.coding.verification.final_gate import _changed, turn_changes
    try:
        root = getattr(loop._ctx, "project_root", None)
        if root is not None and _changed(Path(root), turn_changes(loop)):
            return True
    except Exception as exc:
        logger.debug("Turn changes not read: %s", exc)
        return None
    if not getattr(loop, "_commands_snapshot_tried", False):
        return False                              # no command ran: only the edit tools could change a file
    return commands_changed(loop)


def commands_changed(loop: Any) -> bool | None:
    """The commands of the turn changed a project file (their snapshot against the tree now); None = unknown."""
    try:
        from engine.coding.workspace.command_snapshot import differences
        from engine.coding.workspace.paths import IGNORED_DIRS
        store = getattr(loop._services, "checkpoints", None)
        conversation = loop._ctx.conversation_id
        if store is None or not hasattr(store, "snapshots"):
            return None
        token = store.turn_token(conversation) if hasattr(store, "turn_token") else ""
        mine = [item for item in store.snapshots(conversation)
                if token and (item.get("token") == token or str(item.get("ref", "")).endswith(f"-{token}"))]
        if not mine:
            return None
        rows = differences(mine[0])
    except Exception as exc:
        logger.debug("Command snapshot not compared: %s", exc)
        return None
    noise = set(IGNORED_DIRS)
    return any(not (set(PurePosixPath(path).parts) & noise) and not path.endswith((".pyc", ".pyo"))
               for _status, path in rows)


def finding(loop: Any) -> str:
    """The final gate's line ("" when a change was made, none was asked, or it cannot be told)."""
    if not change_requested(loop):
        return ""
    return FINDING if project_changed(loop) is False else ""


def first_time(loop: Any) -> bool:
    """True the first time the finding is sent in this turn (the note is given once; later it is only reported)."""
    if getattr(loop, NOTED_ATTRIBUTE, False):
        return False
    try:
        setattr(loop, NOTED_ATTRIBUTE, True)
    except AttributeError:
        pass
    return True


def annotate(evidence: Any, loop: Any) -> None:
    """The claim check's facts: change_requested and project_changed (None = unknown). Never raises."""
    try:
        evidence.change_requested = change_requested(loop)
        evidence.project_changed = project_changed(loop)
    except Exception as exc:
        logger.debug("No-change facts not set: %s", exc)
