"""
The integrated patch of a project: every writing task's changes, combined, applied to the user's project ONLY when
the user decides it (POST .../apply), with a restore point; or discarded.

The changes are kept in the Arena store (engine/coding/strategies/arena.py, data/arenas/<id>.json), one record per
project (kind "team"): attempt <seq> holds the changes of task <seq>, measured in its worktree against what the task
started from (its earlier tasks' changes already written there). prepare() combines the done tasks' attempts in plan
order (a task always after the ones it waits for) into attempt INTEGRATED: per file, the content the project had
before and the last task's content. It refuses (status "conflict", nothing combined) a file changed outside the files
its task owns, and a file changed by two tasks that did not see each other's work (neither waits for the other): such
a pair is kept in integration["clashes"] ({"path", "earlier", "later"}), which "Rebase and retry" (actions.rebase)
reads. So is a change built on an EARLIER VERSION of another task's work (that task was rebased or run again since):
each change must start from exactly what the one before it left, or the older work would overwrite the newer.
A worker and the reviewer get their earlier tasks' changes by the same composition (given_to), so what they see is
what is integrated; two of them that clash block the task that waits for both. apply() is the Arena's (all the files or
none, arena_write.py): a file the user changed in the meantime refuses the whole patch, a restore point is
made first (undo_changes / the chat's restore points). When the user edited files of a waiting patch, apply() first
merges those edits into it (_follow, a 3-way merge that never guesses: the same lines changed twice refuse it), writes
nothing, and asks for its checks again, on the folder as it is now.

Hunk by hunk (PC-8.13): hunks() lists each file's hunks (editor_review/hunks.py, the ids the review of a turn uses);
apply(hunks={path: [ids]}) writes only those, through attempt PARTIAL and the same Arena apply (same conflict check,
same restore point). Only part of the patch is not what its checks ran on: it is applied only as an unverified patch
(the user's explicit word) and its proof turns stale (checks.recheck: the files differ), with the checks to run
again. undo() puts the folder back from the restore point, and the patch is ready again (all the attempts' changes
are kept for that).

"ready" means a diff is available. Whether it is verified is integration["checks"] (checks.py: the project's tests run
on exactly this combination): only a "verified" patch is applied on the user's plain confirmation; any other one only
with unverified=True, the user's explicit word that they apply a patch nothing proved. integration["patch"] is the
combined patch's identity: prepared again into a different patch, its earlier checks no longer hold ("stale").

Retention: the record lives as long as its project. The Arena's two-week clean-up skips the records a project names
(kept_records) and a deleted chat leaves them; forget() removes the record when the project goes (delete, the
account's deletion).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.projects import base, checks, plan
from engine.agents.projects.model import DONE, Project, Task
from engine.coding.verification import proof
from engine.coding.workspace.worktrees import FileChange, commit_text, file_hash, read_text, text_hash

if TYPE_CHECKING:
    from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

INTEGRATED = 1000                       # the attempt number of the combined patch
PARTIAL = 1001                          # the hunks the user chose of it (apply(hunks=...))
NONE, READY, CONFLICT, APPLIED, DISCARDED = "none", "ready", "conflict", "applied", "discarded"
CLASH = "conflict: "                    # the blocker of a task whose earlier tasks' changes clash
MAX_SHOWN = 40


def _store(services: "PermissionsSandbox"):
    from engine.coding.strategies.arena import arena_store

    return arena_store(services)


store_of = _store


def record_of(services: "PermissionsSandbox", project: Project, create: bool = False):
    """The project's Arena record (made on first use when create, its id kept in project.integration)."""
    from engine.coding.strategies.arena import STATUS_READY

    store = _store(services)
    arena_id = str(project.integration.get("arena_id") or "")
    record = store.get(arena_id) if arena_id else None
    if record is None and create and project.folder:
        record = store.create(project.conversation_id, Path(project.folder), project.title, kind="team",
                              agent="project")
        record.status = STATUS_READY
        store.save(record)
        project.integration = {**project.integration, "arena_id": record.id, "status": NONE}
    return record


def save_changes(services: "PermissionsSandbox", project: Project, task: Task, changes: list[FileChange],
                 skipped: list[str] | None = None) -> list[str]:
    """Keeps the task's changes as attempt <seq> of the project's record; the changed paths."""
    from engine.coding.strategies.arena import AttemptResult

    record = record_of(services, project, create=bool(changes))
    if record is None:
        return []
    record.attempts = [attempt for attempt in record.attempts if attempt.number != task.seq]
    if changes:
        attempt = AttemptResult(task.seq, hint=task.id, status="done", report=task.title)
        attempt.set_changes(changes, list(skipped or []))
        record.attempts.append(attempt)
    _store(services).save(record)
    return [change.path for change in changes]


def task_changes(services: "PermissionsSandbox", project: Project, task: Task) -> list[FileChange]:
    record = record_of(services, project)
    attempt = record.attempt(task.seq) if record is not None else None
    return attempt.file_changes() if attempt is not None else []


def in_order(tasks: list[Task], ancestors: dict[str, list[str]]) -> list[Task]:
    """The tasks in plan order, each after every task it waits for (a dependency on a later seq is honoured)."""
    left = sorted(tasks, key=lambda item: item.seq)
    ids = {task.id for task in left}
    placed: list[Task] = []
    seen: set[str] = set()
    while left:
        ready = next((task for task in left
                      if all(need in seen or need not in ids for need in ancestors.get(task.id, []))), left[0])
        placed.append(ready)
        seen.add(ready.id)
        left.remove(ready)
    return placed


def combine(services: "PermissionsSandbox", project: Project, tasks: list[Task], ancestors: dict[str, list[str]],
            clashes: list[dict[str, str]] | None = None) -> tuple[list[FileChange], list[str]]:
    """(the combined changes of the given tasks in plan order, the conflicts); clashes, when given, gets each file two
    tasks changed without seeing each other's work, or the later on an earlier version of the other's, as {"path",
    "earlier", "later"}."""
    from engine.agents.specialists.team_mode import TeamPart

    combined: dict[str, FileChange] = {}
    touched_by: dict[str, str] = {}
    conflicts: list[str] = []
    for task in in_order(tasks, ancestors):
        owner = TeamPart(task.id, "", list(task.files))
        for change in task_changes(services, project, task):
            if task.files and not owner.owns(change.path):
                conflicts.append(f"{task.id}: {change.path} is outside its files")
            earlier = touched_by.get(change.path)
            if earlier is not None and earlier not in ancestors.get(task.id, []) \
                    and task.id not in ancestors.get(earlier, []):
                conflicts.append(f"{change.path}: changed by {earlier} and {task.id}, which did not see each "
                                 "other's work")
                if clashes is not None:
                    clashes.append({"path": change.path, "earlier": earlier, "later": task.id})
            elif (old := _outdated(project, task, change, combined.get(change.path), earlier, ancestors)):
                conflicts.append(f"{change.path}: {task.id} worked on an earlier version of it than the one "
                                 f"{old} left")
                if clashes is not None:
                    clashes.append({"path": change.path, "earlier": old, "later": task.id})
            first = combined.get(change.path)
            combined[change.path] = (change if first is None else
                                     FileChange(change.path, first.before, change.after, first.before_hash))
            touched_by[change.path] = task.id
    changes = [change for change in combined.values() if change.before != change.after]
    return sorted(changes, key=lambda change: change.path), conflicts


def _outdated(project: Project, task: Task, change: FileChange, left: FileChange | None, by: str | None,
              ancestors: dict[str, list[str]]) -> str:
    """The earlier task whose present work this change was not built on ("" = it was): the change does not start from
    what that task left, or it starts from an earlier task's file that no task gives any more."""
    if left is not None:
        start = change.before_hash or text_hash(change.before)
        return str(by) if by in ancestors.get(task.id, []) and start != text_hash(left.after) else ""
    commit = base.commit_of(project)
    if not commit or not ancestors.get(task.id) or change.before is None:
        return ""
    origin = commit_text(Path(project.folder), commit, change.path)
    same = origin is not None and origin.replace("\r\n", "\n") == change.before.replace("\r\n", "\n")
    return "" if same else ancestors[task.id][-1]


def given_to(services: "PermissionsSandbox", project: Project, earlier: list[Task]
             ) -> tuple[list[FileChange], list[dict[str, str]]]:
    """What a task starts from: (the changes of the tasks it waits for, composed exactly as prepare() composes the
    patch, the clashes among them). earlier: every task it waits for, directly or not."""
    clashes: list[dict[str, str]] = []
    changes, _ = combine(services, project, [task for task in earlier if task.status == DONE],
                         {task.id: plan.ancestors(earlier, task.id) for task in earlier}, clashes)
    return changes, clashes


def clash_line(clashes: list[dict[str, str]]) -> str:
    return "the tasks it waits for clash on " + "; ".join(
        f"{item['path']} ({item['earlier']} and {item['later']})" for item in clashes[:6]) + ": rebase the later one"


def _adopt(services: "PermissionsSandbox", project: Project, record: Any) -> None:
    """The patch was written but the engine stopped before the project said so: the record knows."""
    from engine.coding.strategies.arena import STATUS_APPLIED

    if record is None or record.status != STATUS_APPLIED or project.integration.get("status") != READY:
        return
    attempt = record.attempt(record.applied_attempt or 0)
    paths = [str(row.get("path")) for row in (attempt.files if attempt else [])]
    partial = {}
    if record.applied_attempt == PARTIAL:
        whole = record.attempt(INTEGRATED)
        partial = {"hunks": sum(len(_hunks_of(change)) for change in attempt.file_changes()), "files": paths,
                   "of": sum(len(_hunks_of(change)) for change in (whole.file_changes() if whole else []))}
    project.integration = {**project.integration, "status": APPLIED, "checkpoint": record.checkpoint_id,
                           "written": paths[:MAX_SHOWN], "partial": partial,
                           "applied_unverified": bool(partial) or checks.state_of(project) != checks.VERIFIED}


def prepare(services: "PermissionsSandbox", project: Project, tasks: list[Task], ancestors: dict[str, list[str]]
            ) -> dict:
    """The integrated patch of the done tasks, ready for the user's decision; project.integration updated."""
    from engine.coding.strategies.arena import STATUS_APPLIED, STATUS_READY, AttemptResult

    record = record_of(services, project)
    _adopt(services, project, record)
    state = dict(project.integration)
    if state.get("status") == APPLIED:
        return state
    done = [task for task in tasks if task.status == DONE]
    if record is None:
        project.integration = {**state, "status": NONE, "files": [], "conflicts": []}
        return project.integration
    clashes: list[dict[str, str]] = []
    changes, conflicts = combine(services, project, done, ancestors, clashes)
    if (changes and not conflicts and state.get("status") == READY and state.get("merged")
            and state.get("source") == checks.patch_id(changes)):
        return state                       # the same work, already merged with the user's own edits (_follow)
    record.attempts = [attempt for attempt in record.attempts if attempt.number != INTEGRATED]
    if changes and not conflicts:
        attempt = AttemptResult(INTEGRATED, hint="integrated", status="done", report=project.title)
        attempt.set_changes(changes, [])
        record.attempts.append(attempt)
        diff_lines, identity = attempt.diff_lines, checks.patch_id(changes)
    else:
        diff_lines, identity = 0, ""
    if record.status != STATUS_APPLIED:
        record.status = STATUS_READY
    _store(services).save(record)
    status = CONFLICT if conflicts else (READY if changes else NONE)
    project.integration = {**state, "status": status, "arena_id": record.id, "conflicts": conflicts[:MAX_SHOWN],
                           "clashes": clashes[:MAX_SHOWN],
                           "files": [{"path": change.path, "status": change.status} for change in changes][:MAX_SHOWN],
                           "file_count": len(changes), "diff_lines": diff_lines,
                           "tasks": [task.id for task in done], "patch": identity, "merged": [], "source": "",
                           "checks": _checks_for(state.get("checks"), identity, changes)}
    return project.integration


def _checks_for(earlier: Any, identity: str, changes: list[FileChange]) -> dict:
    """The checks that still hold for the patch `identity`: the same patch keeps them (one a previous version
    identified by its diff: when every file is the one they ran on), another one makes them stale (unverified, their
    runs kept to show what to run again), no patch has none."""
    earlier = dict(earlier) if isinstance(earlier, dict) else {}
    if not identity or not earlier:
        return {}
    if earlier.get("patch") == identity:
        return earlier
    if ":" not in str(earlier.get("patch") or "") and earlier.get("files") == proof.bind(
            {change.path: change.after for change in changes}):
        return {**earlier, "patch": identity}
    return {**earlier, "state": checks.UNVERIFIED, "stale": True,
            "why": "the combined patch changed after its checks: run them again"}


def diff(services: "PermissionsSandbox", project: Project) -> str:
    record = record_of(services, project)
    attempt = record.attempt(INTEGRATED) if record is not None else None
    return attempt.diff if attempt is not None else ""


def hunks(services: "PermissionsSandbox", project: Project) -> list[dict]:
    """[{path, status, hunks: [{id, old_start, old_lines, new_start, new_lines, removed, added}]}] of the patch."""
    record = record_of(services, project)
    attempt = record.attempt(INTEGRATED) if record is not None else None
    return [{"path": change.path, "status": change.status, "hunks": _hunks_of(change)}
            for change in (attempt.file_changes() if attempt is not None else [])]


def _hunks_of(change: FileChange) -> list[dict]:
    """compute_hunks, and one hunk for an empty file added or deleted (no line: it would be lost in silence)."""
    from engine.integrations.editor_review.hunks import compute_hunks, hunk_id

    found = compute_hunks(change.before, change.after)
    if found or change.before == change.after:
        return found
    return [{"id": hunk_id(0, [change.path], [change.status]), "old_start": 1, "old_lines": 0, "new_start": 1,
             "new_lines": 0, "removed": [], "added": []}]


def _follow(services: "PermissionsSandbox", project: Project, record: Any, attempt: Any) -> str:
    """The user's edits, made while the patch waited, merged into it ("" = none was made): why nothing can be written
    yet. The patch then starts from the files as they are now; edits of the same lines leave it as it was."""
    from engine.coding.run_merge.text_merge import merge_text

    root = Path(project.folder)
    changes, moved, clash = [], [], []
    for change in attempt.file_changes():
        path = root / change.path
        if (file_hash(path) if path.is_file() else "") == change.before_hash:
            changes.append(change)
            continue
        now = read_text(path)
        merged = merge_text(change.before, now, change.after, root if (root / ".git").exists() else None) \
            if None not in (change.before, now, change.after) else None
        if merged is None and now == change.after and (now is not None or not path.exists()):
            moved.append(change.path)                    # the user made the same change
        elif merged is None or not merged.clean:
            clash.append(change.path)
        else:
            moved.append(change.path)
            if merged.text != now:
                changes.append(FileChange(change.path, now, merged.text, text_hash(now)))
    if clash:
        return (f"you changed the same lines as the patch (or a file it adds or deletes): {', '.join(clash[:8])}. "
                "Nothing was applied: undo your edit there, or run the task again on it")
    if not moved:
        return ""
    attempt.set_changes(changes, attempt.skipped_files)
    _store(services).save(record)
    identity = checks.patch_id(changes)
    project.integration = {**project.integration, "status": READY if changes else NONE, "merged": moved[:MAX_SHOWN],
                           "source": project.integration.get("source") or project.integration.get("patch", ""),
                           "patch": identity, "diff_lines": attempt.diff_lines, "file_count": len(changes),
                           "files": [{"path": change.path, "status": change.status} for change in changes][:MAX_SHOWN],
                           "checks": _checks_for(project.integration.get("checks"), identity, changes)}
    return (f"you changed {', '.join(moved[:8])} while the patch waited: your edits are kept, merged into it, and "
            "nothing was written yet: run its checks again, then apply it")


def _chosen(changes: list[FileChange], hunk_ids: dict[str, list[str]]) -> tuple[list[FileChange], int, int]:
    """(the changes holding only the chosen hunks, hunks chosen, hunks in all); ArenaError for an unknown hunk."""
    from engine.coding.strategies.arena import ArenaError
    from engine.integrations.editor_review.hunks import keep_hunks

    known = {change.path: change for change in changes}
    unknown = [path for path in hunk_ids if path not in known]
    if unknown:
        raise ArenaError(f"not in the patch: {', '.join(unknown[:8])}")
    picked, chosen_count, total = [], 0, 0
    for change in changes:
        ids = {hunk["id"] for hunk in _hunks_of(change)}
        chosen = set(hunk_ids.get(change.path) or []) & ids
        stray = set(hunk_ids.get(change.path) or []) - ids
        if stray:
            raise ArenaError(f"{change.path}: no hunk {', '.join(sorted(stray)[:4])} (the patch changed: reload it)")
        total, chosen_count = total + len(ids), chosen_count + len(chosen)
        after = (change.after if chosen == ids else
                 keep_hunks(change.before, change.after, chosen) if chosen else change.before)
        if chosen and after != change.before:
            picked.append(FileChange(change.path, change.before, after, change.before_hash))
    return picked, chosen_count, total


def apply(services: "PermissionsSandbox", project: Project, unverified: bool = False,
          hunk_ids: dict[str, list[str]] | None = None) -> list[str]:
    """Writes the integrated patch into the project, or only the chosen hunks (ArenaError: nothing written, e.g. a
    file changed meanwhile, a patch the checks did not verify, or part of one, without unverified=True)."""
    from engine.coding.strategies.arena import ArenaError, AttemptResult

    record = record_of(services, project)
    _adopt(services, project, record)
    if project.integration.get("status") != READY:
        raise ArenaError("the project has no integrated patch ready to apply")
    verified, held = checks.state_of(project) == checks.VERIFIED, checks.recheck(project)
    verified = verified and held["state"] != proof.STALE
    integrated = record.attempt(INTEGRATED) if record is not None else None
    if record is None or integrated is None:
        raise ArenaError("the project's changes are no longer kept")
    _store(services).recover(services, record)
    moved = _follow(services, project, record, integrated)
    if moved:
        raise ArenaError(moved)
    number, partial = INTEGRATED, {}
    if hunk_ids is not None:
        changes, chosen, total = _chosen(integrated.file_changes(), hunk_ids)
        if not changes:
            raise ArenaError("no hunk chosen: nothing to apply")
        if chosen < total:
            verified, partial = False, {"hunks": chosen, "of": total, "files": [change.path for change in changes]}
            if not unverified:
                raise ArenaError(f"only {chosen} of the {total} hunks: the checks ran on the whole patch, so apply "
                                 "this part only as an unverified patch, with your explicit word")
            record.attempts = [attempt for attempt in record.attempts if attempt.number != PARTIAL]
            attempt = AttemptResult(PARTIAL, hint="chosen hunks", status="done", report=project.title)
            attempt.set_changes(changes, [])
            record.attempts.append(attempt)
            number = PARTIAL
    if not verified and not unverified:
        why = held["why"] or (project.integration.get("checks") or {}).get("why") or "its checks did not run"
        raise ArenaError(f"the integrated patch is not verified ({why}): apply it only as an unverified patch, "
                         "with your explicit word")
    written = _store(services).apply(services, record, number, keep=True)    # an undo makes the patch ready again
    project.integration = {**project.integration, "status": APPLIED, "checkpoint": record.checkpoint_id,
                           "written": written[:MAX_SHOWN], "applied_unverified": not verified, "partial": partial}
    return written


def undo(services: "PermissionsSandbox", project: Project) -> list[str]:
    """The applied patch taken back from its restore point (the files restored); the patch is ready again."""
    from engine.coding.strategies.arena import STATUS_READY, ArenaError

    _adopt(services, project, record_of(services, project))
    checkpoint = project.integration.get("checkpoint")
    if project.integration.get("status") != APPLIED or not checkpoint:
        raise ArenaError("the project has no applied patch with a restore point to undo")
    points = services.checkpoints.list(project.conversation_id) if services.checkpoints is not None else []
    if checkpoint not in {point["id"] for point in points}:
        raise ArenaError(f"the restore point {checkpoint} of the applied patch no longer exists")
    restored = services.checkpoints.restore(project.conversation_id, int(checkpoint))
    services.file_reads.forget(project.conversation_id, restored)
    record = record_of(services, project)
    if record is not None:
        record.status, record.applied_attempt, record.checkpoint_id = STATUS_READY, None, None
        _store(services).save(record)
    state = {key: value for key, value in project.integration.items()
             if key not in ("checkpoint", "written", "applied_unverified", "partial")}
    project.integration = {**state, "status": READY if record is not None else NONE, "undone": restored[:MAX_SHOWN]}
    return restored


def discard(services: "PermissionsSandbox", project: Project) -> None:
    record = record_of(services, project)
    if record is not None and project.integration.get("status") != APPLIED:
        _store(services).discard(record)
    if project.integration.get("status") != APPLIED:
        project.integration = {**project.integration, "status": DISCARDED}


def forget(services: "PermissionsSandbox", project: Project) -> None:
    """The project's record removed (the project is deleted): its patch goes with it."""
    arena_id = str(project.integration.get("arena_id") or "")
    if arena_id:
        _store(services).delete(arena_id)


def kept_records(database: Any) -> set[str]:
    """The Arena records the projects hold (kept as long as their project exists); empty when none can be read."""
    try:
        rows = database.query("SELECT integration_json FROM agent_projects WHERE integration_json LIKE ?",
                              ('%"arena_id"%',))
    except Exception as exc:                     # a database without the table (before migration 37): nothing held
        logger.debug("Project records not read: %s", exc)
        return set()
    kept = set()
    for row in rows:
        try:
            arena_id = json.loads(row["integration_json"] or "{}").get("arena_id")
        except (TypeError, ValueError, AttributeError):
            continue
        if arena_id:
            kept.add(str(arena_id))
    return kept
