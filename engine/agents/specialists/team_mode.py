"""
Minimal role-based team mode for large multi-file work (team_task tool, opt-in per task).

One GPU: the roles run ONE AFTER THE OTHER, each in its own fresh context, reusing the Arena machinery
(isolated worktrees: coding/worktrees.py; records with apply/discard and restore points: coding/arena.py;
the specialist loop: agents/specialist_runner.py; the independent reviewer: agents/review/reviewer.py):

  1. explorer      read-only exploration of the project: relevant files, how they connect, a short step plan
  2. implementer   one per part, each in its own isolated worktree. With several parts every implementer OWNS a
                   file set (paths, folders "src/api/" or globs "src/*.py"): declared sets that overlap are refused
                   before anything runs; after the work, a file changed outside its owner's set or by two
                   implementers is a conflict: NOTHING is merged and the message says which files and parts
  3. tester        in an integration worktree holding all the implementers' changes: writes / extends the tests
                   and runs them; then the verification runs the project's tests there
  4. reviewer      independent review of the whole diff (it did not write the code); findings are re-checked
                   deterministically (finding_check.py)
  5. merge         the main agent writes the diff into the project (restore point, conflicts with files the user
                   changed meanwhile refused) ONLY when the verification passed and the reviewer has no confirmed
                   high finding. Otherwise the result stays on the team card: the user can still apply or discard it.

Progress goes to the activity line ("Running team_task… implementer: api (3/6)") and the team card (kind "team").
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.runs import activity
from engine.coding.strategies.arena import STATUS_APPLIED, STATUS_FAILED, STATUS_READY, ArenaError, ArenaRecord, AttemptResult, arena_store
from engine.core.atomic_write import atomic_write
from engine.coding.workspace.worktrees import FileChange, Worktree
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.tools.framework.base import ToolContext
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.agents.review.findings import Finding

logger = logging.getLogger(__name__)

TEAM_KIND = "team"
CARD_KIND = "team"
ACTIVITY_PHASE = "tool:team_task"
DEFAULT_MAX_PARTS = 3
DEFAULT_REVIEW_STEPS = 8
MAX_CONTEXT_CHARS = 5000
MAX_TESTER_DIFF_CHARS = 6000

IMPLEMENTER_TASK = """You are the IMPLEMENTER in a team of agents working on this goal:
{goal}
{part}
## Context and plan from the explorer (verify it in the code before relying on it)
{context}
{ownership}
Implement the change completely and carefully. A tester will write the tests after you and an independent reviewer
will check the diff: you may run the existing tests, keep the change focused, do not leave debug code."""

OWNERSHIP_NOTE = """
## File ownership
You OWN only these files / folders: {files}
Change ONLY files inside them: other implementers own the rest of the project, and an edit outside your set makes
the whole team result unmergeable. If the goal needs a change elsewhere, say so in your report instead."""

TESTER_TASK = """You are the TESTER in a team of agents. The implementers made these changes for the goal:
{goal}

Changed files: {files}
```diff
{diff}
```
Write or extend the tests for the new behaviour, following the project's existing test style: the normal case, the
edge cases, and a negative case (invalid input / what must not happen). Then run the tests (run_tests). If a test
reveals a real bug in the implementation, fix it with the smallest change and say so in your report. Never weaken or
delete existing tests."""

EXPLORER_QUESTION = """Prepare the implementation of this task for a team of agents (implementer, tester, reviewer):
{goal}
{parts}
Find the files that must change, how they connect (callers, data flow), the existing tests that cover them and the
project's conventions; end with a short numbered step plan."""


class TeamError(ValueError):
    """Error to show to the user / the model (created with msg())."""


# --------------------------------------------------------------------------- #
# Parts and file ownership
# --------------------------------------------------------------------------- #

def _normal(path: str) -> str:
    path = str(path or "").strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


@dataclass
class TeamPart:
    name: str
    description: str = ""
    files: list[str] = field(default_factory=list)        # owned paths, folders ("src/api/") or globs ("src/*.py")

    def owns(self, path: str) -> bool:
        path = _normal(path)
        for pattern in self.files:
            pattern = _normal(pattern)
            if not pattern:
                continue
            if pattern.endswith("/**"):
                pattern = pattern[:-2]
            if pattern.endswith("/"):
                if path.startswith(pattern):
                    return True
            elif any(char in pattern for char in "*?["):
                if fnmatch.fnmatchcase(path, pattern):
                    return True
            elif path == pattern or path.startswith(pattern.rstrip("/") + "/"):
                return True
        return False


def parse_parts(raw: Any, max_parts: int = DEFAULT_MAX_PARTS) -> list[TeamPart]:
    """Parts given by the model: [{"name", "description", "files": [...]}, ...] (TeamError when invalid)."""
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise TeamError(msg("parts must be a list of objects with name, description and files"))
    parts: list[TeamPart] = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise TeamError(msg("parts must be a list of objects with name, description and files"))
        files = item.get("files") or []
        files = [files] if isinstance(files, str) else [str(f) for f in files if str(f).strip()]
        name = re.sub(r"[^\w.-]+", "-", str(item.get("name") or f"part{index}").strip())[:40] or f"part{index}"
        if not files:
            raise TeamError(msg("Part \"{part}\" has no files: every part must list the files or folders it owns",
                                part=name))
        parts.append(TeamPart(name, str(item.get("description") or "").strip()[:2000], files))
    if len(parts) > max_parts:
        raise TeamError(msg("Too many parts ({count}): at most {limit}", count=len(parts), limit=max_parts))
    if len({part.name for part in parts}) != len(parts):
        raise TeamError(msg("Two parts have the same name"))
    return parts


def declared_overlaps(parts: list[TeamPart]) -> list[str]:
    """Owned sets that overlap ("a / b: src/x.py"): two implementers could edit the same files."""
    problems = []
    for index, first in enumerate(parts):
        for second in parts[index + 1:]:
            shared = sorted({_normal(p) for p in first.files if second.owns(_normal(p).rstrip("*/") or p)}
                            | {_normal(p) for p in second.files if first.owns(_normal(p).rstrip("*/") or p)})
            if shared:
                problems.append(f"{first.name} / {second.name}: {', '.join(shared[:4])}")
    return problems


def ownership_conflicts(changes_by_part: dict[str, list[str]], parts: list[TeamPart]) -> tuple[list[str], list[str]]:
    """(files changed outside their owner's set as "part: path", files changed by more than one part)."""
    by_name = {part.name: part for part in parts}
    outside = [f"{name}: {path}" for name, paths in changes_by_part.items() for path in paths
               if name in by_name and not by_name[name].owns(path)]
    seen: dict[str, str] = {}
    overlapping: list[str] = []
    for name, paths in changes_by_part.items():
        for path in paths:
            if path in seen and seen[path] != name:
                overlapping.append(f"{path} ({seen[path]}, {name})")
            seen.setdefault(path, name)
    return outside, overlapping


# --------------------------------------------------------------------------- #
# State shown on the card
# --------------------------------------------------------------------------- #

@dataclass
class RoleState:
    role: str                      # explorer | implementer | tester | verification | reviewer | merge
    label: str
    status: str = "pending"        # pending | running | done | failed | skipped
    summary: str = ""
    seconds: float = 0.0


@dataclass
class TeamOutcome:
    goal: str
    parts: list[TeamPart] = field(default_factory=list)
    roles: list[RoleState] = field(default_factory=list)
    record: ArenaRecord | None = None
    merged: bool = False
    message: str = ""
    verification: dict | None = None
    findings: list[dict] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    plan: str = ""

    def card(self) -> dict[str, Any]:
        return {"id": new_id(), "kind": CARD_KIND, "name": "team", "goal": self.goal[:500],
                "arena_id": self.record.id if self.record else "", "merged": self.merged, "message": self.message,
                "roles": [asdict(role) for role in self.roles],
                "parts": [{"name": p.name, "files": p.files[:12]} for p in self.parts],
                "verification": self.verification, "findings": self.findings[:12], "conflicts": self.conflicts[:12],
                "changed": self.changed[:40]}

    def summary(self) -> str:
        lines = [f"Team task: {self.goal[:300]}"]
        for role in self.roles:
            lines.append(f"- {role.label}: {role.status}" + (f" - {role.summary[:300]}" if role.summary else ""))
        if self.changed:
            lines.append("Changed files: " + ", ".join(self.changed[:20]))
        if self.verification:
            v = self.verification
            lines.append(f"Verification: {v.get('passed', 0)} passed, {v.get('failed', 0)} failed, {v.get('errors', 0)} errors")
        for finding in self.findings[:6]:
            lines.append(f"Review [{finding.get('severity')}] {finding.get('message')} ({finding.get('evidence')})"
                         + (" - not confirmed" if finding.get("verification") == "unverified" else ""))
        if self.conflicts:
            lines.append("Conflicts: " + "; ".join(self.conflicts[:8]))
        lines.append(("MERGED into the project (restore point; undo_changes reverts it). " if self.merged
                      else "NOT merged: ") + self.message)
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Roles (default implementations; tests replace them)
# --------------------------------------------------------------------------- #

def _isolated_context(context: ToolContext, worktree: Worktree) -> ToolContext:
    from engine.agents.specialists.arena_runner import IsolatedServices

    sub = ToolContext(conversation_id=context.conversation_id, model_name=context.model_name,
                      services=IsolatedServices(context.services),  # type: ignore[arg-type]
                      emit=context.emit, computer_access=context.computer_access, agent_label=context.agent_label,
                      user_id=context.user_id, restricted=context.restricted, project_root=worktree.path)
    sub.effort = getattr(context, "effort", "normal")
    return sub


class TeamRoles:
    """How each role runs (the default ones use the specialist loop on the resident model)."""

    async def explore(self, context: ToolContext, goal: str, parts: list[TeamPart]) -> str:
        from engine.agents.specialists.specialist_runner import run_explorer

        described = "\n".join(f"- part {p.name} (owns {', '.join(p.files)}): {p.description}" for p in parts)
        result = await run_explorer(EXPLORER_QUESTION.format(goal=goal, parts=f"Parts:\n{described}" if parts else ""),
                                    context, thoroughness="medium")
        return result.conclusion

    async def _specialist(self, context: ToolContext, task: str, worktree: Worktree, label: str) -> str:
        from engine.agents.specialists import specialist_runner
        from engine.agents.specialists.arena_runner import ISOLATED_EXCLUDED_TOOLS, IsolatedServices, isolated_task

        services: SettingsView = context.services
        settings = services.settings.agent
        isolation = specialist_runner.IsolatedRun(
            project_root=worktree.path, services=IsolatedServices(context.services), label=label,
            excluded_tools=ISOLATED_EXCLUDED_TOOLS | {"team_task"}, kind="team",
            max_steps=int(getattr(settings, "arena_max_steps", 0) or 0) or None)
        timeout = float(getattr(settings, "arena_attempt_timeout_s", 0) or 900)
        report, _ = await asyncio.wait_for(
            specialist_runner.run_specialist("coder", isolated_task(task, worktree, ""), context, isolation), timeout=timeout)
        return report or ""

    async def implement(self, context: ToolContext, task: str, worktree: Worktree, label: str) -> str:
        return await self._specialist(context, task, worktree, label)

    async def test(self, context: ToolContext, task: str, worktree: Worktree) -> str:
        return await self._specialist(context, task, worktree, "tester")

    async def verify(self, context: ToolContext, worktree: Worktree, test_command: str, test_target: str) -> dict | None:
        from engine.agents.specialists.arena_runner import run_worktree_tests

        return await run_worktree_tests(_isolated_context(context, worktree), worktree.path, test_command, test_target)

    async def review(self, context: ToolContext, goal: str, diff: str, tests: dict | None,
                     worktree: Worktree) -> list["Finding"]:
        from engine.agents.review.evidence_port import TestRun, TurnEvidence
        from engine.agents.review.finding_check import verify_findings
        from engine.agents.review.reviewer import (IndependentReviewer, ReviewInputs, default_session_factory,
                                                   maintainability_enabled)

        evidence = TurnEvidence(edits=1, tests_available=tests is not None, source="verification")
        if tests is not None:
            evidence.test_runs.append(TestRun(ok=not (tests.get("failed") or tests.get("errors")),
                                              passed=int(tests.get("passed") or 0), failed=int(tests.get("failed") or 0),
                                              errors=int(tests.get("errors") or 0), after_last_edit=True,
                                              source="verification"))
        services: SettingsView = context.services
        settings = services.settings
        steps = int(getattr(settings.agent, "team_review_steps", DEFAULT_REVIEW_STEPS) or DEFAULT_REVIEW_STEPS)
        review_context = _isolated_context(context, worktree)
        # agent.review_maintainability as in a turn's review (the default kept the category on; review 2026-10-29)
        reviewer = IndependentReviewer(default_session_factory(review_context),
                                       maintainability=maintainability_enabled(settings))
        result = await reviewer.review(ReviewInputs(request=goal, diff=diff, evidence=evidence), steps)
        if result.error and not result.findings:
            raise RuntimeError(result.error)
        await verify_findings(result.findings, worktree.path, evidence, None, diff)
        return result.findings


# --------------------------------------------------------------------------- #
# The team run
# --------------------------------------------------------------------------- #

def _verification_passed(tests: dict | None) -> bool:
    return bool(tests) and int(tests.get("passed") or 0) > 0 and not (tests.get("failed") or tests.get("errors"))


def confirmed_high(findings: list) -> list:
    return [f for f in findings if getattr(f, "severity", "") == "high" and getattr(f, "verification", "") != "unverified"]


def _write_changes(tree: Path, changes: list[FileChange]) -> None:
    for change in changes:
        target = (tree / change.path).resolve()
        if not target.is_relative_to(tree.resolve()):
            continue
        if change.after is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, change.after)


class TeamRun:
    def __init__(self, context: ToolContext, goal: str, parts: list[TeamPart], roles: TeamRoles | None = None,
                 test_command: str = "", test_target: str = ""):
        self.context = context
        self.services = context.services
        self.goal = goal.strip()
        self.parts = parts
        self.roles = roles or TeamRoles()
        self.test_command = test_command
        self.test_target = test_target
        implementers = [RoleState("implementer", f"implementer: {p.name}") for p in parts] or [
            RoleState("implementer", "implementer")]
        self.outcome = TeamOutcome(self.goal, parts, [RoleState("explorer", "explorer"), *implementers,
                                                       RoleState("tester", "tester"),
                                                       RoleState("verification", "verification"),
                                                       RoleState("reviewer", "reviewer"), RoleState("merge", "merge")])

    # ------------------------------------------------------------------ progress
    async def _start(self, role: RoleState) -> float:
        role.status = "running"
        index = self.outcome.roles.index(role) + 1
        activity.report(ACTIVITY_PHASE, role.label, progress=(index, len(self.outcome.roles)), label=f"team: {role.label}")
        await self.context.status(msg("Team: {role} at work ({step}/{total})", role=role.label, step=index,
                                      total=len(self.outcome.roles)))
        return time.monotonic()

    @staticmethod
    def _end(role: RoleState, started: float, status: str = "done", summary: str = "") -> None:
        role.status, role.seconds = status, round(time.monotonic() - started, 1)
        role.summary = " ".join(str(summary or "").split())[:600]

    def _role(self, label: str) -> RoleState:
        return next(role for role in self.outcome.roles if role.label == label)

    def _skip_rest(self) -> None:
        """End of the run: roles not reached are skipped, a role still running (the run failed in it) failed."""
        for role in self.outcome.roles:
            if role.status == "pending":
                role.status = "skipped"
            elif role.status == "running":
                role.status = "failed"

    # ------------------------------------------------------------------ run
    async def run(self) -> TeamOutcome:
        from engine.agents.specialists.arena_runner import worktree_manager

        context, outcome = self.context, self.outcome
        overlaps = declared_overlaps(self.parts)
        if overlaps:
            outcome.conflicts = overlaps
            outcome.message = msg("Refused: the parts own overlapping files ({overlaps}). Give every part its own "
                                  "files, nothing was run.", overlaps="; ".join(overlaps[:4]))
            self._skip_rest()
            return outcome
        store = arena_store(self.services)
        record = store.create(context.conversation_id, context.project_root, self.goal, kind=TEAM_KIND, agent="team")
        outcome.record = record
        manager = worktree_manager(self.services)
        manager.activate(record.id)
        try:
            await self._run_roles(record, manager)
        except asyncio.CancelledError:
            record.status, record.message = STATUS_FAILED, "interrupted"
            store.save(record)
            raise
        except Exception as exc:
            logger.exception("Team task failed")
            record.status, record.message = STATUS_FAILED, f"{type(exc).__name__}: {exc}"[:500]
            outcome.message = msg("The team task failed: {error}", error=record.message)
            store.save(record)
        finally:
            self._skip_rest()
            await manager.remove_group(record.id)
        return outcome

    async def _run_roles(self, record: ArenaRecord, manager) -> None:
        context, outcome, store = self.context, self.outcome, arena_store(self.services)
        root = Path(record.project_root)
        # 1. explorer
        role = self._role("explorer")
        started = await self._start(role)
        try:
            outcome.plan = (await self.roles.explore(context, self.goal, self.parts) or "")[:MAX_CONTEXT_CHARS]
            self._end(role, started, summary=outcome.plan.split("\n", 1)[0])
        except asyncio.CancelledError:
            raise
        except Exception as exc:                              # the implementers can still explore by themselves
            self._end(role, started, "failed", f"{type(exc).__name__}: {exc}")
        # 2. implementers, one after another, each in its own worktree
        parts = self.parts or [TeamPart("all", self.goal, [])]
        changes_by_part: dict[str, list[FileChange]] = {}
        skipped_files: list[str] = []
        for number, part in enumerate(parts, 1):
            role = outcome.roles[number]
            started = await self._start(role)
            worktree = await manager.create(root, record.id, number, context=context)
            try:
                task = IMPLEMENTER_TASK.format(
                    goal=self.goal, part=f"\n## Your part: {part.name}\n{part.description}" if self.parts else "",
                    context=outcome.plan or "(no exploration available: explore the code yourself first)",
                    ownership=OWNERSHIP_NOTE.format(files=", ".join(part.files)) if self.parts else "")
                report = await self.roles.implement(context, task, worktree, role.label)
                changes, skipped = await asyncio.to_thread(manager.collect_changes, worktree)
                changes_by_part[part.name] = changes
                skipped_files += skipped
                self._end(role, started, summary=f"{len(changes)} file(s) changed. {report}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._end(role, started, "failed", f"{type(exc).__name__}: {exc}")
                changes_by_part[part.name] = []
            finally:
                await manager.remove(worktree)
        all_changes = [change for changes in changes_by_part.values() for change in changes]
        if not all_changes:
            record.status, record.message = STATUS_FAILED, "no file changed"
            outcome.message = msg("No implementer changed any file: nothing to merge.")
            store.save(record)
            return
        # Ownership: files outside the owner's set or changed by two implementers -> refused before any merge
        if self.parts:
            outside, overlapping = ownership_conflicts(
                {name: [c.path for c in changes] for name, changes in changes_by_part.items()}, self.parts)
            if outside or overlapping:
                outcome.conflicts = [f"outside ownership - {item}" for item in outside] + [
                    f"edited by two parts - {item}" for item in overlapping]
                outcome.changed = sorted({c.path for c in all_changes})
                record.status, record.message = STATUS_FAILED, "file ownership conflict"
                outcome.message = msg("Refused: file ownership conflict ({conflicts}). Nothing was merged: split the "
                                      "parts so that every file has one owner, or run them as one part.",
                                      conflicts="; ".join(outcome.conflicts[:4]))
                store.save(record)
                return
        # 3. tester in an integration worktree with all the changes
        integration = await manager.create(root, record.id, len(parts) + 1, context=context)
        try:
            await asyncio.to_thread(_write_changes, integration.path, all_changes)
            role = self._role("tester")
            started = await self._start(role)
            from engine.coding.strategies.arena import changes_diff
            diff = changes_diff(all_changes)
            try:
                report = await self.roles.test(context, TESTER_TASK.format(
                    goal=self.goal, files=", ".join(sorted({c.path for c in all_changes})[:30]),
                    diff=diff[:MAX_TESTER_DIFF_CHARS] + ("\n... (diff cut)" if len(diff) > MAX_TESTER_DIFF_CHARS else "")),
                    integration)
                self._end(role, started, summary=report)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._end(role, started, "failed", f"{type(exc).__name__}: {exc}")
            # 4. verification
            role = self._role("verification")
            started = await self._start(role)
            tests = await self.roles.verify(context, integration, self.test_command, self.test_target)
            outcome.verification = tests and {key: tests.get(key) for key in ("passed", "failed", "errors")}
            if tests is None:
                self._end(role, started, "failed", "no tests recognised in the project")
            else:
                self._end(role, started, "done" if _verification_passed(tests) else "failed",
                          f"{tests.get('passed', 0)} passed, {tests.get('failed', 0)} failed, {tests.get('errors', 0)} errors")
            final, skipped = await asyncio.to_thread(manager.collect_changes, integration)
            skipped_files += skipped
            attempt = AttemptResult(1, status="done", report="\n\n".join(
                f"{r.label}: {r.summary}" for r in outcome.roles if r.summary)[:4000])
            attempt.set_changes(final, sorted(set(skipped_files)))
            if tests is not None:
                attempt.tests_ran = True
                attempt.tests_passed, attempt.tests_failed, attempt.tests_errors = (
                    int(tests.get("passed") or 0), int(tests.get("failed") or 0), int(tests.get("errors") or 0))
                attempt.tests_uncounted = bool(tests.get("uncounted"))
                attempt.failing_names = tests.get("failing_names")
            outcome.changed = [item["path"] for item in attempt.files]
            # 5. reviewer
            role = self._role("reviewer")
            started = await self._start(role)
            findings: list = []
            try:
                findings = list(await self.roles.review(context, self.goal, attempt.diff, tests, integration) or [])
                high = confirmed_high(findings)
                self._end(role, started, "failed" if high else "done",
                          f"{len(findings)} finding(s), {len(high)} confirmed high" if findings else "no findings")
            except asyncio.CancelledError:
                raise
            except Exception as exc:                          # no review: the merge needs one, so it does not happen
                self._end(role, started, "failed", f"{type(exc).__name__}: {exc}")
                findings = None                               # type: ignore[assignment]
            outcome.findings = [f.to_dict() if hasattr(f, "to_dict") else dict(f) for f in (findings or [])]
        finally:
            await manager.remove(integration)
        record.attempts = [attempt]
        record.status = STATUS_READY if attempt.changes else STATUS_FAILED
        store.save(record)
        # 6. merge, only when the verification passed and the reviewer has no confirmed high finding
        role = self._role("merge")
        started = await self._start(role)
        reasons = []
        if not _verification_passed(tests):
            reasons.append(msg("the verification did not pass") if tests is not None else msg("no tests could verify the change"))
        if findings is None:
            reasons.append(msg("the independent review could not run"))
        elif confirmed_high(findings):
            reasons.append(msg("the reviewer has {count} confirmed high finding(s)", count=len(confirmed_high(findings))))
        if not attempt.changes:
            reasons.append(msg("nothing changed"))
        if reasons:
            self._end(role, started, "skipped", "; ".join(reasons))
            outcome.message = msg("Not merged: {reasons}. The changes are on the team card: apply or discard them there.",
                                  reasons="; ".join(reasons))
            return
        try:
            store.apply(self.services, record, 1)
        except ArenaError as exc:
            self._end(role, started, "failed", str(exc))
            outcome.message = str(exc)
            return
        outcome.merged = True
        self._end(role, started, summary=f"{len(attempt.changes)} file(s) written, restore point {record.checkpoint_id}")
        outcome.message = msg("Merged into the project: {count} file(s), restore point {checkpoint}.",
                              count=len(attempt.changes), checkpoint=record.checkpoint_id)


async def run_team(context: ToolContext, goal: str, parts: list[TeamPart] | None = None, roles: TeamRoles | None = None,
                   test_command: str = "", test_target: str = "") -> TeamOutcome:
    if context.project_root is None:
        raise TeamError(msg("No project open: open it with open_project first (the team works on copies of it)"))
    return await TeamRun(context, goal, list(parts or []), roles, test_command, test_target).run()


def record_is_merged(record: ArenaRecord | None) -> bool:
    return bool(record and record.status == STATUS_APPLIED)
