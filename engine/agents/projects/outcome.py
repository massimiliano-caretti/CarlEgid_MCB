"""
The outcome of a project, faithful to the evidence recorded (PC-8 A3): what the board, the terminal, the editors and
ACP say a finished project achieved. It is computed from what was measured (the integration checks of checks.py, the
tasks' states and results), never from what a role claimed, so it cannot drift from the record.

The scale, best first:
  reproduced_fixed       the checks verified the combined change AND a measured red -> green: a recorded reproduction
                         test failing on the base and passing on the combination, or base failures the patch fixed
                         (agent.project_patch_baseline), each the SAME test by its id, really run (a test skipped,
                         removed, deselected or renamed after is never fixed: same_test.py, CRIT-5). The only outcome
                         that says the problem was solved
  plausible_fix          the checks verified the combined change (tests ran, passed, none failed, nothing timed out),
                         but nothing reproduced the problem first: it may well be fixed, it is not proven
  pre_existing_failures  the only failures are ones the base has too: the patch broke nothing the tests see
  checks_missing         nothing proven: no tests, zero tests run, a timeout, the checks off, stopped or stale
  partial                some tasks did not finish: the patch holds only the finished ones' changes
  failed                 a test fails on the combination that passes without it, or the tasks' changes conflict

The rules: a timeout, zero tests or a reviewer's approval alone are never more than checks_missing; a project whose
tasks did not all finish is at most partial. "" = nothing to judge yet (no patch: still running, or no code change).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.agents.projects import checks
from engine.agents.projects.handoff import OPEN, RoleResult
from engine.agents.projects.model import DONE, Project, Task
from engine.agents.projects.roles import FALLBACK, REVIEWER

if TYPE_CHECKING:
    from engine.agents.projects.store import ProjectStore

REPRODUCED_FIXED, PLAUSIBLE_FIX, PRE_EXISTING = "reproduced_fixed", "plausible_fix", "pre_existing_failures"
CHECKS_MISSING, PARTIAL, FAILED = "checks_missing", "partial", "failed"
LEVELS = (REPRODUCED_FIXED, PLAUSIBLE_FIX, PRE_EXISTING, CHECKS_MISSING, PARTIAL, FAILED)     # best first
LABELS = {REPRODUCED_FIXED: "reproduced and fixed", PLAUSIBLE_FIX: "plausible fix",
          PRE_EXISTING: "pre-existing test failures", CHECKS_MISSING: "checks missing", PARTIAL: "partial",
          FAILED: "failed"}
PATCHED = ("ready", "applied")


def _worse(first: str, second: str) -> str:
    return first if LEVELS.index(first) >= LEVELS.index(second) else second


def _reviewed(tasks: list[Task], patch: str) -> str:
    """What a done reviewer task that found the change fine says of THIS patch (an opinion: never evidence by itself);
    its result keeps the version it read ("reviewed", workers.py; none from a previous version)."""
    said = ""
    for task in tasks:
        if task.status == DONE and task.result and (task.role == REVIEWER or FALLBACK.get(task.role) == REVIEWER):
            if RoleResult.from_dict(task.result).status == "done":
                if str(task.result.get("reviewed") or patch) == patch:
                    return "a reviewer approved the change (an opinion, not a measurement)"
                said = "a reviewer approved another version of the change (work was added or redone after the review)"
    return said


def _from_checks(found: dict) -> tuple[str, str]:
    state = str(found.get("state") or checks.UNVERIFIED)
    why = str(found.get("why") or "")
    if found.get("stale"):
        return CHECKS_MISSING, "the patch changed after its checks: run them again"
    if state == checks.FAILED:
        return FAILED, why or "a test fails on the combined change that passes without it"
    if state == checks.PARTIAL:
        return PRE_EXISTING, why or "the only failures are ones the base has too"
    if state != checks.VERIFIED:
        if state == checks.RUNNING:
            return CHECKS_MISSING, "the checks are running now"
        return CHECKS_MISSING, why or "the integration checks did not run"
    proven = found.get("proven") or {}
    if proven.get("red") and proven.get("green"):
        how = ("the recorded reproduction failed on the base and passes on the combined change"
               if proven.get("how") == "reproduction" else
               f"{len(proven.get('fixed') or [])} test(s) failing on the base pass on the combined change")
        return REPRODUCED_FIXED, f"{why}; {how}" if why else how
    if proven.get("red"):                       # failing before, but not the same test seen passing after
        from engine.coding.verification.same_test import summary
        lost = summary(proven.get("fates")) or "the test failing before did not pass after"
        return PLAUSIBLE_FIX, f"{why}; not proven fixed, the test failing before was not seen passing after: {lost}"
    if proven.get("how") == "reproduction" and not proven.get("red"):
        return PLAUSIBLE_FIX, f"{why}; the reproduction test did not fail on the base: the problem was not reproduced"
    return PLAUSIBLE_FIX, f"{why}; nothing reproduced the problem first (no test failing before the change)"


def of(project: Project, tasks: list[Task], held: dict | None = None) -> dict[str, Any]:
    """{"level", "label", "why", "evidence": [str]} of the project now; level "" = nothing to judge yet. held:
    checks.recheck, when the caller read the folder: checks that no longer hold for its files prove nothing of it."""
    patch = project.integration or {}
    status = str(patch.get("status") or "none")
    work = [task for task in tasks if task.role != "planner"]
    unfinished = [task for task in work if task.status != DONE]
    evidence: list[str] = []
    if status == "conflict":
        level, why = FAILED, "the tasks' changes conflict: they were not combined"
    elif status not in PATCHED:
        return {"level": "", "label": "", "why": "", "evidence": []}
    else:
        level, why = _from_checks(dict(patch.get("checks") or {}))
        for row in (patch.get("checks") or {}).get("runs") or []:
            if row.get("ran"):
                evidence.append(f"{row['what']}: {row['passed']} passed, {row['failed'] + row['errors']} failing"
                                + (", timed out" if row.get("timed_out") else ""))
        partial = patch.get("partial") or {}
        if status == "applied" and partial:
            level, why = _worse(level, CHECKS_MISSING), (f"only {partial.get('hunks')} of {partial.get('of')} hunks are "
                                                        "in the folder and no check ran on them alone; the whole "
                                                        f"patch: {why}")
        elif held and held.get("state") == "stale" and level in (REPRODUCED_FIXED, PLAUSIBLE_FIX, PRE_EXISTING):
            level, why = CHECKS_MISSING, f"{held.get('why') or 'the files changed after the checks'}: run them again"
    if unfinished:
        level = _worse(level, PARTIAL)
        why = (f"{len(work) - len(unfinished)} of {len(work)} task(s) done "
               f"({', '.join(f'{task.id} {task.status}' for task in unfinished[:6])}); " + why)
    left = [name for names in (patch.get("left_out") or {}).values() for name in names]
    if left:
        evidence.append("changed by a task but not in the patch (binary or too large): " + ", ".join(left[:6])
                        + (f" (+{len(left) - 6})" if len(left) > 6 else ""))
    unanswered = [f"{task.id} {number} ({text[:60]})" for task in work if task.status == DONE and task.result
                  for number, text, state, _ in RoleResult.from_dict(task.result).criteria_of(task.success)
                  if state == OPEN]
    if unanswered:
        evidence.append("criteria nobody confirmed: " + ", ".join(unanswered[:4])
                        + (f" (+{len(unanswered) - 4})" if len(unanswered) > 4 else ""))
    reviewed = _reviewed(tasks, str(patch.get("patch") or ""))
    if reviewed:
        evidence.append(reviewed)
    if patch.get("applied_unverified"):
        evidence.append("applied without verification, on your explicit word")
    return {"level": level, "label": LABELS[level], "why": why, "evidence": evidence[:8]}


def line(found: dict) -> str:
    """One line: "PLAUSIBLE FIX — why" ("" when nothing to judge)."""
    return f"{found['label'].upper()} — {found['why']}" if found.get("level") else ""


def log(store: "ProjectStore", project: Project, tasks: list[Task]) -> dict:
    """The outcome now in the decisions log (kind "outcome"), returned."""
    found = of(project, tasks)
    if found["level"]:
        store.log(project.id, "coordinator", "outcome", f"outcome: {found['label']}", why=found["why"])
    return found


__all__ = ["CHECKS_MISSING", "FAILED", "LABELS", "LEVELS", "PARTIAL", "PLAUSIBLE_FIX", "PRE_EXISTING",
           "REPRODUCED_FIXED", "line", "log", "of"]
