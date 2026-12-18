"""
PC-8.13: one delivery state for the three clients (the web interface, VS Code, the terminal), the same for a coding
turn and for a project's integrated patch, so that a session resumed in another client shows the same state and the
same evidence. Pure reading of a view the engine already serves:

  of_turn(view)      the Run view of a turn (proof.served_view: its proof checked again against the files now)
  of_project(view)   a project's view (agents/projects/views.py: checks.recheck is its "proof")

The shape ("delivery" in both JSONs):
  kind             "turn" | "project"
  id               the run id or the project id; conversation_id: the chat whose restore points hold the undo
  status           turn: "applied" (a turn edits the folder itself); project: none | ready | conflict | applied |
                   discarded (integration.py)
  state            current | stale | unknown: do the checks still hold for the files as they are now
  delivered_state  the state at delivery (a turn; "" for a project)
  why              why they no longer hold (the engine's words; "" when they hold)
  changed          the files that differ from what the checks ran on (a project; a turn knows only its tree)
  rerun            the checks to run again (stale only): commands and red -> green tests (proof.rerun_of), or the
                   project's runs (checks.rerun_of)
  files            [{path, status}]: what the delivery changes (open them, see their diff)
  hunks            True when the patch can be applied hunk by hunk (a ready project patch)
  partial          {hunks, of, files}: only part of the patch was applied ({} otherwise)
  recheck          {kind: "environment" | "project_checks" | "", id}: how to run the checks again (the environment
                   record of the turn's green, environment_rerun.py; the integration checks of a project's patch
                   still to apply: an applied one is checked again only after its undo)
  undo             {checkpoint}: the restore point that undoes the whole delivery (None: nothing to undo)
  outcome          EV-1 (a turn's requested properties, agent.deliverable_checks): complete | partial | unverified,
                   "" when none was checked; a partial result is never shown complete
  properties       [{id, kind, text, status, reason, reason_key, reason_params, file}]: each requested property with
                   passed / failed / unverified / inapplicable and its evidence (the delivery report's goal)
"""

from __future__ import annotations

from typing import Any

from engine.coding.verification.proof import STALE, UNKNOWN

MAX_FILES = 80
MAX_PROPERTIES = 12


def _file_status(row: dict) -> str:
    return "added" if row.get("new") else "deleted" if row.get("deleted") else str(row.get("status") or "modified")


def _base(kind: str, ident: Any, conversation_id: Any) -> dict[str, Any]:
    return {"kind": kind, "id": str(ident or ""), "conversation_id": str(conversation_id or ""), "status": "",
            "state": UNKNOWN, "delivered_state": "", "why": "", "changed": [], "rerun": [], "files": [],
            "hunks": False, "partial": {}, "recheck": {"kind": "", "id": ""}, "undo": {"checkpoint": None},
            "outcome": "", "properties": []}


def _properties(report: dict) -> tuple[str, list[dict]]:
    """The requested properties of the report's goal (EV-1) and the outcome; a failed one always makes it partial."""
    goal = report.get("goal") if isinstance(report.get("goal"), dict) else {}
    rows = [dict(row) for row in goal.get("properties") or [] if isinstance(row, dict)][:MAX_PROPERTIES]
    outcome = str(goal.get("outcome") or "")
    if any(row.get("status") == "failed" for row in rows):
        outcome = "partial"
    return (outcome if rows else ""), rows


def of_turn(view: dict) -> dict[str, Any]:
    """The delivery state of a coding turn from its served Run view."""
    run = view.get("run") or {}
    report = view.get("report") if isinstance(view.get("report"), dict) else {}
    proof = view.get("proof") or report.get("proof") or {}
    found = _base("turn", run.get("id"), view.get("conversation_id") or run.get("conversation_id"))
    state = str(proof.get("state") or UNKNOWN)
    environment = proof.get("environment") if isinstance(proof.get("environment"), dict) else {}
    checkpoint = (report.get("undo") or {}).get("checkpoint") if report.get("files") else None   # files changed
    outcome, properties = _properties(report)
    found.update({
        "outcome": outcome, "properties": properties,
        "status": "applied", "state": state, "delivered_state": str(proof.get("delivered_state") or ""),
        "why": "the files changed after the checks ran" if state == STALE else "",
        "rerun": list(proof.get("rerun") or []) if state == STALE else [],
        "files": [{"path": str(row.get("path") or ""), "status": _file_status(row)}
                  for row in (report.get("files") or [])[:MAX_FILES] if row.get("path")],
        "recheck": {"kind": "environment", "id": str(environment["id"])} if environment.get("id") else
        {"kind": "", "id": ""},
        "undo": {"checkpoint": checkpoint if isinstance(checkpoint, int) and checkpoint > 0 else None}})
    return found


def of_project(view: dict) -> dict[str, Any]:
    """The delivery state of a project's integrated patch from its view."""
    patch = view.get("integration") or {}
    held = view.get("proof") or {}
    status = str(patch.get("status") or "none")
    found = _base("project", view.get("id"), view.get("conversation_id"))
    state = str(held.get("state") or UNKNOWN)
    checkpoint = patch.get("checkpoint") if status == "applied" else None
    found.update({
        "status": status, "state": state, "why": str(held.get("why") or ""),
        "changed": list(held.get("changed") or []), "rerun": list(held.get("rerun") or []) if state == STALE else [],
        "files": [{"path": str(row.get("path") or ""), "status": str(row.get("status") or "modified")}
                  for row in (patch.get("files") or [])[:MAX_FILES] if row.get("path")],
        "hunks": status == "ready", "partial": dict(patch.get("partial") or {}),
        "recheck": {"kind": "project_checks", "id": found["id"]} if status == "ready" else
        {"kind": "", "id": ""},
        "undo": {"checkpoint": checkpoint if isinstance(checkpoint, int) and checkpoint > 0 else None}})
    return found


__all__ = ["of_project", "of_turn"]
