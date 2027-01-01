"""
The checks of a project's integrated patch (PC-8 A1): before the combined change is offered as a verified solution,
the project's tests run on EXACTLY that combination, applied in a scratch worktree of the project (the Arena record's
slot INTEGRATED), by the machinery a tester task and the coding team use (run_tests through
arena_runner.run_worktree_tests: the framework the project has, or its configured verification command).

  verify(services, project, tests, ...)   runs the checks and keeps them in project.integration["checks"]; the
                                          integrated attempt of the Arena record gets the counts too (tests_ran,
                                          tests_passed...; record.baseline_tests = the base's run), so the record
                                          stays what the Arena reads
  verdict(after, before)                  the state from the runs, nothing else

The runs, in one scratch tree:
  combined     base + the integrated patch, the whole suite
  green, red   each reproduction a done task recorded (its `reproduction` artefact: reproduced, regression_test) is
               run on the combined change (it must pass) and on the base holding only that test (it must fail):
               measured red -> green, the only "reproduced and fixed" (outcome.py). One that still fails on the
               combined change makes it failed whatever the suite says (the suite may not collect it, or count it
               as pre-existing); one that never ends leaves it unverified
  base         the base alone, the whole suite: when the combined run has failures (to tell the pre-existing ones
               apart), or always with agent.project_patch_baseline (a test failing before and passing after is then
               a measured reproduction too; it doubles the time of the checks)

States of checks["state"]:
  running     the checks run now
  verified    at least one test passed on the combined change, none failed, nothing timed out
  partial     failures, every one of them failing on the base too (pre-existing): the patch broke nothing they see
  failed      a failure the base does not have (or that cannot be told apart: names unknown, the base not run)
  unverified  nothing proven: no tests recognised, zero tests run, a timeout, the checks off, stopped, an error,
              or the patch changed after them (then "stale": the earlier runs are kept to show what to run again)
The parts must also fit together (fit.py, no run): a call, an import or an argument of the changed files, or of the files
that import them, that no longer matches what the project defines takes "verified" / "partial" away (checks["broken"]).
Only "verified" is offered as verified: any other patch is applied only when the user says so explicitly
(integration.apply(unverified=True)).

The checks are bound to the files they ran on (checks["files"], coding/verification/proof.py bind): recheck(project)
tells, when the project is read, whether they still hold: stale after a rebase or a task run again (another patch),
a base pinned again, or an applied file edited in the folder since (by hand, or only part of the patch kept), with
the checks to run again; or a file the change USES or is used by (checks["uses"]: what the changed files import, their
importers, the project's manifests) that is no longer the one the checks ran with, e.g. a contract the user changed
while the patch waited: a patch is not applied as verified then, and its checks run again on the folder as it is now
(on_folder) instead of on the project's base. Once applied, later work on those files says nothing of this patch.
recheck_commit(project, commit) does the same against a commit (the one of a pull request).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.agents.projects.handoff import RoleResult
from engine.coding.verification import proof
from engine.agents.projects.model import DONE, Project, Task
from engine.coding.workspace.worktrees import FileChange, text_hash
from engine.core.ids import utc_now_iso

if TYPE_CHECKING:
    from engine.agents.projects.store import ProjectStore
    from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

RUNNING, VERIFIED, PARTIAL, FAILED, UNVERIFIED = "running", "verified", "partial", "failed", "unverified"
STATES = (RUNNING, VERIFIED, PARTIAL, FAILED, UNVERIFIED)
COMBINED, GREEN, RED, BASE = "combined change", "reproduction on the combined change", "reproduction on the base", \
    "base"
EACH = "reproductions"
FIT = "fit"
MAX_NAMES = 20
MAX_REPRODUCTIONS = 8
MAX_USES = 400                             # files kept in checks["uses"]
MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "package.json", "package-lock.json",
             "pnpm-lock.yaml", "yarn.lock", "tsconfig.json", "go.mod", "go.sum", "Cargo.toml", "Cargo.lock", "pom.xml",
             "build.gradle*", "uv.lock", "poetry.lock")
OUTPUT_CHARS = 600
# Tests in a tree: (the scratch worktree, a target: "" = the whole suite) -> {passed, failed, errors, timed_out,
# uncounted, failing_names, command, output} as run_worktree_tests answers, or None (no tests recognised)
Tests = Callable[[Any, str], Awaitable["dict | None"]]


def patch_id(changes: list[FileChange]) -> str:
    """The identity of a combined patch (the checks hold for this one only): every path with the version it starts
    from and the exact content it ends with (never the diff, which is cut and hides line endings and empty files)."""
    rows = [[change.path, change.before_hash, None if change.after is None else text_hash(change.after)]
            for change in sorted(changes, key=lambda item: item.path)]
    return "2:" + hashlib.sha1(json.dumps(rows).encode()).hexdigest()[:20] if rows else ""


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "project_patch_checks", True))


def _bad(run: dict | None) -> int:
    return int((run or {}).get("failed") or 0) + int((run or {}).get("errors") or 0)


def _names(run: dict | None) -> set[str] | None:
    names = (run or {}).get("failing_names")
    return {str(name) for name in names} if isinstance(names, list) else None


def _passing(run: dict | None) -> bool:
    return bool(run) and not run.get("timed_out") and int(run.get("passed") or 0) > 0 and not _bad(run)


def verdict(after: dict | None, before: dict | None) -> tuple[str, str, list[str], list[str]]:
    """(state, why, new failures, pre-existing failures) of the combined run `after` and the base's `before`."""
    if after is None:
        return UNVERIFIED, "no tests recognised in the project", [], []
    if after.get("timed_out"):
        return UNVERIFIED, "the checks timed out: nothing is proven", [], []
    bad = _bad(after)
    if not bad:
        if int(after.get("passed") or 0) > 0:
            return VERIFIED, f"{after['passed']} passed on the combined change", [], []
        if after.get("uncounted"):
            return UNVERIFIED, "the test command succeeded without saying how many tests ran", [], []
        return UNVERIFIED, "no test ran", [], []
    now, then = _names(after), _names(before)
    if before is None or before.get("timed_out"):
        return FAILED, f"{bad} failing on the combined change; the base could not be checked", sorted(now or [])[
            :MAX_NAMES], []
    if now is None or then is None or not now:
        return FAILED, f"{bad} failing on the combined change, {_bad(before)} on the base (which ones is unknown)", \
            [], []
    new, old = sorted(now - then), sorted(now & then)
    if new:
        return FAILED, f"{len(new)} new failure(s) on the combined change", new[:MAX_NAMES], old[:MAX_NAMES]
    return PARTIAL, f"{len(old)} failure(s), all failing on the base too", [], old[:MAX_NAMES]


def _row(what: str, run: dict | None, target: str = "") -> dict:
    run = run or {}
    return {"what": what, "target": target, "command": str(run.get("command") or "")[:300],
            "ran": bool(run), "passed": int(run.get("passed") or 0), "failed": int(run.get("failed") or 0),
            "errors": int(run.get("errors") or 0), "timed_out": bool(run.get("timed_out")),
            "uncounted": bool(run.get("uncounted")), "failing": sorted(_names(run) or [])[:MAX_NAMES],
            "output": str(run.get("output") or "")[-OUTPUT_CHARS:]}


def reproductions_of(tasks: list[Task]) -> list[dict]:
    """The reproductions the done tasks recorded (bug reproducer role), the last first, each test once: [{"test",
    "task"}]."""
    found: dict[str, dict] = {}
    for task in sorted(tasks, key=lambda item: item.seq, reverse=True):
        if task.status != DONE or not task.result:
            continue
        art = RoleResult.from_dict(task.result).artifact_json("reproduction") or {}
        test = str(art.get("regression_test") or "").strip()
        if art.get("reproduced") is True and test and ".." not in Path(test.split("::")[0]).parts:
            found.setdefault(test, {"test": test, "task": task.id})
    return list(found.values())[:MAX_REPRODUCTIONS]


async def _run(tests: Tests, worktree: Any, target: str) -> dict | None:
    from engine.agents.specialists.arena_runner import drop_bytecode

    await asyncio.to_thread(drop_bytecode, worktree.path)
    return await tests(worktree, target)


def _uses(root: Path, paths: list[str]) -> dict[str, str]:
    """{path: sha1} of the unchanged files the changed ones depend on or that depend on them (the import graph of
    Python and JS/TS, verification/impact.py; the same folder's files in another language) and of the project's
    manifests, as the checks found them. A dynamic use is not seen: this says when to doubt, not when to trust."""
    from engine.coding.verification import impact

    changed, found = set(paths), set()
    _, python, javascript = impact._graphs(root, paths, True, True)
    for target, importers in [*python.items(), *javascript.items()]:
        if target in changed:
            found |= importers
        elif importers & changed:
            found.add(target)
    for path in paths:
        suffix = Path(path).suffix
        if suffix and suffix not in impact.PY_SUFFIXES | impact.JS_SUFFIXES:
            found |= {item.relative_to(root).as_posix() for item in (root / path).parent.glob("*" + suffix)}
    for pattern in MANIFESTS:
        found |= {item.name for item in root.glob(pattern)}
    read = proof.folder_reader(root)
    kept = {path: read(path) for path in sorted(found - changed)[:MAX_USES]}
    return {path: hashlib.sha1(data).hexdigest() for path, data in kept.items() if data is not None}


async def _runs(tests: Tests, worktree: Any, changes: list, reproductions: list[dict], baseline: bool) -> dict:
    """The runs of the module docstring, in one tree: {combined, base, "reproductions": [(test, green, red)], "fit":
    what does not match in the combined change and did in the base}."""
    from engine.agents.projects import fit
    from engine.agents.specialists.arena_runner import write_changes

    root, paths = worktree.path, [change.path for change in changes]
    files = await asyncio.to_thread(fit.candidates, root, paths)
    before = await asyncio.to_thread(fit.problems, root, files, paths)
    await asyncio.to_thread(write_changes, root, changes)
    after = await asyncio.to_thread(fit.problems, root, files, paths)
    found: dict[str, Any] = {FIT: fit.new_problems(before, after), COMBINED: await _run(tests, worktree, "")}
    names = [item["test"] for item in reproductions]
    if names:
        greens = [await _run(tests, worktree, test) for test in names]
        files = {test.split("::")[0] for test in names}
        others = [change for change in changes if change.path not in files]
        await asyncio.to_thread(write_changes, worktree.path, others, before=True)
        reds = [await _run(tests, worktree, test) for test in names]
        found[EACH] = list(zip(names, greens, reds))
    if baseline or _bad(found[COMBINED]):
        await asyncio.to_thread(write_changes, worktree.path, changes, before=True)
        found[BASE] = await _run(tests, worktree, "")
    return found


def _proven(found: dict) -> dict | None:
    """The measured red -> green of a recorded reproduction, or of the base's failures the patch fixed: by each test's
    identity (same_test.py), so a test failing before and skipped, removed, deselected or renamed after never counts.
    {"how", "red", "green", "fates"[, "fixed"]}; None when nothing failed before."""
    from engine.coding.verification import same_test

    if found.get(EACH):
        red_all, green_all, together = True, True, {}
        for test, green, red in found[EACH]:
            reproduced = bool(red) and not red.get("timed_out") and _bad(red) > 0
            fates = same_test.fates(same_test.failing_ids(red) if reproduced else [], green, before=red,
                                    selection=[test])
            if reproduced and same_test.failing_ids(red) is None:
                fates[same_test.UNKNOWN] = ["(the base run did not name its failing test)"]
            red_all = red_all and reproduced
            green_all = green_all and _passing(green) and same_test.proven(fates)
            for fate, names in fates.items():
                together[fate] = [*together.get(fate, []), *names]
        return {"how": "reproduction", "red": red_all, "green": green_all, "fates": same_test.compact(together)}
    before, after = found.get(BASE), found.get(COMBINED)
    failing = same_test.failing_ids(before) if _bad(before) else None
    if not failing:
        return None
    fates = same_test.fates(failing, after, before=before)
    if not any(names for fate, names in fates.items() if fate != same_test.STILL_FAILING):
        return None                                       # every base failure still fails: nothing to say here
    return {"how": "base", "red": True, "green": _passing(after) and same_test.proven(fates),
            "fixed": fates[same_test.FIXED][:MAX_NAMES], "fates": same_test.compact(fates)}


def _with_fit(state: str, why: str, found: dict) -> tuple[str, str]:
    """The verdict corrected by the parts that do not fit together (nothing ran them: not "failed")."""
    from engine.agents.projects import fit

    if not found.get(FIT):
        return state, why
    said = fit.why(found[FIT])
    return (state, f"{why}; {said}") if state == FAILED else (UNVERIFIED, f"{said} ({why})")


def _with_reproductions(state: str, why: str, found: dict) -> tuple[str, str]:
    """The verdict of the suite corrected by the recorded reproductions run on the combined change."""
    still = [test for test, green, _ in found.get(EACH) or [] if _bad(green)]
    if still:
        return FAILED, f"the recorded reproduction still fails on the combined change: {', '.join(still[:4])}" + (
            f"; {why}" if state == FAILED else "")
    endless = [test for test, green, _ in found.get(EACH) or [] if (green or {}).get("timed_out")]
    if endless and state in (VERIFIED, PARTIAL):
        return UNVERIFIED, f"the recorded reproduction timed out on the combined change: {', '.join(endless[:4])}"
    return state, why


async def verify(services: "PermissionsSandbox", project: Project, tasks: list[Task], tests: Tests,
                 context: Any = None, *, baseline: bool = False, start: dict | None = None) -> dict:
    """The checks of the integrated patch now (see the module docstring); project.integration["checks"] set and
    returned. start: how the scratch tree is made (WorktreeManager.create's keywords: the project's base)."""
    from engine.agents.projects import integration
    from engine.agents.specialists.arena_runner import worktree_manager

    record = integration.record_of(services, project)
    attempt = record.attempt(integration.INTEGRATED) if record is not None else None
    if attempt is None or project.integration.get("status") != integration.READY or not project.folder:
        return dict(project.integration.get("checks") or {})
    changes = attempt.file_changes()
    reproductions = reproductions_of(tasks)
    manager = worktree_manager(services)
    manager.activate(record.id)
    worktree = await manager.create(Path(project.folder), record.id, integration.INTEGRATED, context=context,
                                    **(start or {}))
    try:
        uses = await asyncio.to_thread(_uses, worktree.path, [change.path for change in changes])
        found = await _runs(tests, worktree, changes, reproductions, baseline)
    finally:
        await manager.remove(worktree)
    state, why, new, old = verdict(found[COMBINED], found.get(BASE))
    state, why = _with_fit(*_with_reproductions(state, why, found), found)
    proven = _proven(found)
    rows = [(COMBINED, "", found[COMBINED])]
    rows += [(what, test, run) for test, green, red in found.get(EACH) or [] for what, run in ((GREEN, green),
                                                                                              (RED, red))]
    rows += [(BASE, "", found[BASE])] if BASE in found else []
    checks = {"state": state, "why": why, "patch": patch_id(changes), "at": utc_now_iso(),
              "base": str((start or {}).get("start") or ""), "new_failures": new, "pre_existing": old,
              "runs": [_row(what, run, target) for what, target, run in rows],
              "proven": proven, "broken": found[FIT][:MAX_NAMES], "reproduction": reproductions[0] if reproductions else None, "uses": uses,
              "files": proof.bind({change.path: change.after for change in changes})}
    combined = found[COMBINED] or {}
    attempt.tests_ran = bool(found[COMBINED])
    attempt.tests_passed, attempt.tests_failed = int(combined.get("passed") or 0), int(combined.get("failed") or 0)
    attempt.tests_errors, attempt.tests_uncounted = int(combined.get("errors") or 0), bool(combined.get("uncounted"))
    attempt.failing_names = combined.get("failing_names") if isinstance(combined.get("failing_names"), list) else None
    if BASE in found:
        record.baseline_tests = {key: value for key, value in (found[BASE] or {}).items() if key != "output"}
    integration.store_of(services).save(record)
    project.integration = {**project.integration, "checks": checks}
    return checks


def set_state(project: Project, state: str, why: str) -> dict:
    """The checks' state without a run (running, stopped, off, an error): the earlier runs are kept."""
    checks = {**(project.integration.get("checks") or {}), "state": state, "why": why, "at": utc_now_iso()}
    project.integration = {**project.integration, "checks": checks}
    return checks


def state_of(project: Project) -> str:
    """The checks' state of the project's patch (UNVERIFIED when none ran)."""
    state = str((project.integration.get("checks") or {}).get("state") or "")
    return state if state in STATES else UNVERIFIED


def rerun_of(checks: dict) -> list[str]:
    """The checks to run again: each run that ran, with its command."""
    return [row["what"] + (f" ({row['command']})" if row.get("command") else "")
            for row in checks.get("runs") or [] if row.get("ran")]


def recheck(project: Project) -> dict:
    """{"state": current | stale | unknown, "why", "changed", "rerun"}: whether the checks still hold for what the
    project has now (see the module docstring). Reads the applied files of the folder: call it off the event loop."""
    from engine.agents.projects import base

    found = dict(project.integration.get("checks") or {})
    if not found.get("runs"):
        return {"state": proof.UNKNOWN, "why": "no checks ran", "changed": [], "rerun": []}
    stale, why, changed = False, "", []
    if found.get("stale"):
        stale, why = True, "the combined patch changed after its checks (a rebase, a task run again, your edits merged into it)"
    elif found.get("base") and base.commit_of(project) and found["base"] != base.commit_of(project):
        stale, why = True, "the project's base changed after its checks"
    elif project.integration.get("status") == "applied" and found.get("files") and project.folder:
        now = proof.files_state(found["files"], proof.folder_reader(project.folder))
        if now["state"] == proof.STALE:
            stale, changed = True, now["changed"]
            why = ("files changed in the folder after the checks ran on them (an edit by hand, part of the patch "
                   "undone, a later change)")
    if not stale and project.integration.get("status") == "ready" and found.get("uses") and project.folder:
        now = proof.files_state(found["uses"], proof.folder_reader(project.folder))
        if now["state"] == proof.STALE:
            stale, changed = True, now["changed"]
            why = ("files the change uses, or that use it, changed in the folder after its checks: "
                   + ", ".join(changed[:6]))
    return {"state": proof.STALE if stale else proof.CURRENT, "why": why, "changed": changed,
            "rerun": rerun_of(found) if stale else []}


def on_folder(project: Project) -> bool:
    """The next checks must run on the folder as it is now, not on the project's fixed base: what the patch uses
    changed there since, or the user's edits were merged into it."""
    found = project.integration.get("checks") or {}
    return bool(project.integration.get("merged")) or bool(found.get("uses") and project.folder) and proof.files_state(
        found["uses"], proof.folder_reader(project.folder))["state"] == proof.STALE


def recheck_commit(project: Project, commit: str) -> dict:
    """recheck against a commit of the project's folder (the commit of a pull request): {"state", "changed",
    "rerun"}; unknown without checks bound to files."""
    found = dict(project.integration.get("checks") or {})
    now = proof.files_state(found.get("files"), proof.commit_reader(project.folder, commit)) if project.folder else \
        {"state": proof.UNKNOWN, "changed": []}
    return {**now, "rerun": rerun_of(found) if now["state"] == proof.STALE else []}


def summary(checks: dict) -> str:
    """One line for the decisions log."""
    return f"integrated patch {checks.get('state', UNVERIFIED)}: {checks.get('why', '')}".strip(": ")


def _runs_line(checks: dict) -> str:
    return "; ".join(f"{row['what']}: {row['passed']} passed, {row['failed'] + row['errors']} failing"
                     + (", timed out" if row.get("timed_out") else "")
                     for row in checks.get("runs") or [] if row.get("ran"))


async def run_and_log(store: "ProjectStore", project: Project, tasks: list[Task],
                      verify: Callable[[Project, list[Task]], Awaitable[dict]]) -> dict:
    """verify (the workers' verify_patch, or a test's) with the project saved as "running" first, a stop or an error
    kept as unverified, and the result in the decisions log. The checks."""
    set_state(project, RUNNING, "the project's tests run on the combined change")
    store.save_project(project)
    try:
        await verify(project, tasks)
    except asyncio.CancelledError:
        set_state(project, UNVERIFIED, "stopped before the checks ended")
        store.save_project(project)
        raise
    except Exception as exc:                    # the patch stays, unverified: its checks can run again
        logger.warning("Project %s: the integration checks failed: %s", project.id, exc)
        set_state(project, UNVERIFIED, " ".join(f"the checks could not run: {exc}".split())[:300])
    if state_of(project) == RUNNING:
        set_state(project, UNVERIFIED, "the checks did not run")
    found = dict(project.integration.get("checks") or {})
    store.save_project(project)
    store.log(project.id, "coordinator", "checks", summary(found), why=_runs_line(found))
    from engine.agents.projects import outcome

    outcome.log(store, project, tasks)
    return found


__all__ = ["BASE", "COMBINED", "FAILED", "GREEN", "PARTIAL", "RED", "RUNNING", "STATES", "Tests", "UNVERIFIED",
           "VERIFIED", "enabled", "on_folder", "set_state", "patch_id", "reproductions_of", "run_and_log", "state_of",
           "summary",
           "verdict", "verify"]
