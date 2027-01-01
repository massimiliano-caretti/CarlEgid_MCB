"""
Arena records: the attempts of an arena (or of an isolated delegation) and their changes.

An arena runs the same task N times, each attempt in its own worktree (see worktrees.py).
When it ends, the worktrees are removed and what remains is this record, saved in
data/arenas/<id>.json: for every attempt the score, the tests, the diff and the file changes.
The user then picks one from the Arena card in the chat:

  apply    writes the changes of the attempt into the real project, with a restore point
           (undo_changes / the checkpoint list can revert it). A file changed in the
           meantime by the user is a conflict: nothing is written.
  discard  forgets all the attempts.

Eligibility first, then the score (eligibility_problem, attempt_rank_key). The mandatory criteria decide which
attempts can be picked at all: a change was made, the run ended without an error (no timeout, no crash), the bug's
reproduction test passes when there is one, no SERIOUS lint error introduced (analysis/serious_lint.py: undefined
names, syntax errors...; style findings stay in the score), the tests ran when the project has tests, and no failing test was
introduced: by NAME when the runs printed them (record.baseline_tests["failing_names"], AttemptResult.failing_names:
any test failing on the attempt that was not failing before makes it ineligible, even when the total went down),
otherwise by count (an attempt may fail no more tests than the project failed before the attempts). Pre-existing
failures are not held against it, and without a baseline every failure counts as introduced. Only the
eligible attempts are ranked by score; no eligible attempt = no automatic pick (record.validated False): the closest
attempt is shown as partial / not verified, never as the validated winner.

Scores (0-100): tests 50, judge 30, lint 10, diff size 10 (see score_attempt). On a bug task with a confirmed
reproduction test (engine/coding/analysis/reproduction.py) the test is also part of the score.

Hybrid verifier (agents/arena_runner.py, agents/best_of_n.py): the tests WRITTEN by the attempts are also run on
the other attempts (cross tests: 15 points of the score), an optional local critic model rates every attempt (mixed
into the judge part) and a pairwise judge compares the two best (the winner gets PAIRWISE_BONUS). The record then
carries the automatic pick (auto_pick, pick_reason).

Best-of-N records (kind "best_of_n", agents/best_of_n.py): attempt 1 is the turn itself, already in the project
(status "applied", applied_attempt 1); every attempt's changes are relative to the state BEFORE the turn, so the
user (or the automatic pick) can switch the project to another attempt: switch() undoes the applied attempt and
writes the chosen one, with a restore point.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection

from engine.coding.analysis.serious_lint import lint_problem
from engine.coding.strategies import arena_write
from engine.core.atomic_write import replace_problem
from engine.coding.workspace.worktrees import FileChange
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, new_id, safe_child, utc_now_iso
from engine.core.service_views import PermissionsSandbox

STATUS_RUNNING, STATUS_READY, STATUS_APPLIED, STATUS_DISCARDED, STATUS_FAILED = (
    "running", "ready", "applied", "discarded", "failed")
BEST_OF_N = "best_of_n"
TREE_SEARCH = "tree_search"            # agents/tree_search.py: nodes of a search, node 1 = the turn (like best-of-N)
SWITCHABLE_KINDS = (BEST_OF_N, TREE_SEARCH)   # the turn's attempt is applied; another one replaces it (switch)
MAX_DIFF_LINES_STORED = 1500
PAIRWISE_BONUS = 5.0
RECORD_RETENTION_S = 14 * 24 * 3600


class ArenaError(ValueError):
    """Error to show to the user (created with msg())."""


@dataclass
class AttemptResult:
    number: int
    hint: str = ""
    status: str = "pending"            # pending | running | done | timeout | failed
    score: float = 0.0
    tests_ran: bool = False
    tests_passed: int = 0
    tests_failed: int = 0
    tests_errors: int = 0
    tests_uncounted: bool = False                         # the test command succeeded, its number of tests unknown (E001)
    failing_names: list[str] | None = None                # names of the failing / erroring tests (None: unknown)
    lint_errors: int = 0
    lint_notes: list[str] = field(default_factory=list)
    serious_lint: list[list[str]] | None = None           # serious findings [file, code, message] (None: not compared)
    serious_lint_before: list[list[str]] | None = None    # the same files before the attempts (analysis/serious_lint.py)
    diff_lines: int = 0
    judge_rating: int | None = None
    judge_summary: str = ""
    report: str = ""
    error: str = ""
    duration_s: float = 0.0
    diff: str = ""
    files: list[dict] = field(default_factory=list)       # [{"path", "status"}]
    skipped_files: list[str] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)     # FileChange as dict (content before/after)
    repro_ran: bool = False                               # the bug's reproduction test was run on the attempt
    repro_passed: bool | None = None
    repro_test: str = ""
    cross_ran: bool = False                               # tests written by the attempts run on this attempt
    cross_passed: int = 0
    cross_failed: int = 0
    critic_rating: int | None = None                      # optional local critic model (1-10)
    pairwise_won: bool = False                            # winner of the pairwise judge between the two best

    def set_changes(self, changes: list[FileChange], skipped: list[str]) -> None:
        self.changes = [asdict(change) for change in changes]
        self.files = [{"path": change.path, "status": change.status} for change in changes]
        self.skipped_files = skipped
        self.diff = changes_diff(changes)
        self.diff_lines = sum(1 for line in self.diff.splitlines()
                              if line[:1] in "+-" and not line.startswith(("+++", "---")))

    def file_changes(self) -> list[FileChange]:
        return [FileChange(**data) for data in self.changes]


@dataclass
class ArenaRecord:
    id: str
    conversation_id: str
    project_root: str
    task: str
    kind: str = "arena"                # "arena" | "delegate" | "team" (agents/team_mode.py)
    agent: str = "coder"
    status: str = STATUS_RUNNING
    created_at: str = field(default_factory=utc_now_iso)
    baseline_tests: dict | None = None
    attempts: list[AttemptResult] = field(default_factory=list)
    applied_attempt: int | None = None
    checkpoint_id: int | None = None
    message: str = ""
    auto_pick: int | None = None       # attempt picked by the hybrid verifier
    pick_reason: str = ""
    pairwise: dict | None = None       # {"a", "b", "winner", "reason"} of the pairwise judge
    tree: dict | None = None           # tree search: {"nodes": [{id, parent, depth, visits, value...}], ...}
    applying: dict | None = None       # a write in progress (arena_write.py): left there = the engine stopped in it
    validated: bool | None = None      # the pick passed the mandatory criteria (False: no attempt is eligible)

    def attempt(self, number: int) -> AttemptResult | None:
        return next((a for a in self.attempts if a.number == number), None)

    def tests_available(self) -> bool:
        return self.baseline_tests is not None or any(a.tests_ran for a in self.attempts)

    def not_eligible(self, attempt: AttemptResult, tests_available: bool | None = None) -> str:
        """Why the attempt cannot be picked ("" = eligible), against this record's baseline."""
        available = self.tests_available() if tests_available is None else tests_available
        return eligibility_problem(attempt, self.baseline_tests, available)

    def rank_key(self, attempt: AttemptResult, tests_available: bool | None = None) -> tuple:
        available = self.tests_available() if tests_available is None else tests_available
        return attempt_rank_key(attempt, self.baseline_tests, available)

    def ranking(self) -> list[AttemptResult]:
        available = self.tests_available()
        return sorted(self.attempts, key=lambda attempt: self.rank_key(attempt, available))

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "ArenaRecord":
        known = set(AttemptResult.__dataclass_fields__)
        attempts = [AttemptResult(**{k: v for k, v in a.items() if k in known}) for a in data.pop("attempts", [])]
        fields = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in fields}, attempts=attempts)

    def public(self) -> dict:
        """Data for the interface (without the full file contents)."""
        data = self.to_json()
        ranking = self.ranking()
        available = self.tests_available()
        problems = {attempt.number: self.not_eligible(attempt, available) for attempt in self.attempts}
        top = ranking[0] if ranking and self.status != STATUS_RUNNING else None
        best = top.number if top is not None and not problems[top.number] else None
        order = {attempt.number: index for index, attempt in enumerate(ranking)}
        for attempt in data["attempts"]:
            attempt.pop("changes", None)
            attempt["not_eligible"] = problems.get(attempt["number"], "")
        data["attempts"] = sorted(data["attempts"], key=lambda a: order.get(a["number"], len(order)))
        data["best_attempt"] = self.auto_pick or best
        if data["validated"] is None and top is not None and top.changes:
            data["validated"] = best is not None             # records saved before the eligibility rule
        data["switchable"] = self.kind in SWITCHABLE_KINDS and self.status == STATUS_APPLIED
        return data


def changes_diff(changes: list[FileChange]) -> str:
    """Unified diff of all the changed files, to be READ: truncated beyond MAX_DIFF_LINES_STORED lines and without
    the exact line endings. What identifies a change is its contents (agents/projects/checks.patch_id), never this."""
    lines: list[str] = []
    for change in changes:
        source = "/dev/null" if change.before is None else f"a/{change.path}"
        target = "/dev/null" if change.after is None else f"b/{change.path}"
        shown = list(difflib.unified_diff((change.before or "").splitlines(), (change.after or "").splitlines(),
                                          source, target, lineterm="", n=3))
        if not shown and change.before != change.after:      # an empty file, or only its line endings
            shown = [f"--- {source}", f"+++ {target}", "@@ " + (
                "empty file" if not (change.before or change.after) else "only the line endings change") + " @@"]
        lines += shown
    if len(lines) > MAX_DIFF_LINES_STORED:
        lines = lines[:MAX_DIFF_LINES_STORED] + [f"... ({len(lines) - MAX_DIFF_LINES_STORED} diff lines omitted)"]
    return "\n".join(lines)


def reproduction_failed(ran: bool | None, passed: bool | None) -> bool:
    """True when the bug's reproduction test was run and did not pass (such an attempt cannot be the best)."""
    return bool(ran) and passed is not True


def failing_tests(counts: dict | None) -> int:
    """Failed + errored tests of a run's counts ({passed, failed, errors}); 0 for no run."""
    return int(counts.get("failed") or 0) + int(counts.get("errors") or 0) if counts else 0


MAX_INTRODUCED_SHOWN = 5


def introduced_tests(failing: int, names: list[str] | None, before: int, before_names: list[str] | None) -> list[str] | None:
    """
    The tests failing now (failing / names) that were not failing in the baseline (before / before_names), by name;
    None when the names cannot decide: missing on either side, or the baseline's list not complete (fewer names than
    its failing tests: the count rule then decides). A test renamed or newly parametrized that fails is introduced
    (it was not failing before). [] = no introduced failure, unless some failures now have no name (None).
    """
    if names is None or before_names is None or len(set(before_names)) != before:
        return None
    known = set(before_names)
    new = [name for name in names if name not in known]
    return new if new or len(set(names)) == failing else None


def introduced_failures(failing: int, names: list[str] | None, before: int,
                        before_names: list[str] | None) -> tuple[bool, list[str]]:
    """(a failing test was introduced, its names when known): by name when possible, else more failures than before."""
    new = introduced_tests(failing, names, before, before_names)
    return (failing > before, []) if new is None else (bool(new), new)


def shown_names(names: list[str], limit: int = MAX_INTRODUCED_SHOWN) -> str:
    return ", ".join(names[:limit]) + (f" (+{len(names) - limit} more)" if len(names) > limit else "")


def tests_words(attempt: AttemptResult, compact: bool = False) -> str:
    """The attempt's tests in words (E001): counted, a command that succeeded with no count it printed, or not run."""
    if not attempt.tests_ran:
        return "tests not run"
    if attempt.tests_uncounted:
        return "test command succeeded (number of tests unknown)"
    if compact:
        return f"tests {attempt.tests_passed}/{attempt.tests_passed + attempt.tests_failed + attempt.tests_errors}"
    return f"tests {attempt.tests_passed} passed / {attempt.tests_failed} failed / {attempt.tests_errors} errors"


def eligibility_problem(attempt: AttemptResult, baseline: dict | None, tests_available: bool) -> str:
    """
    The first mandatory criterion the attempt misses ("" = eligible for the pick): a change, a run without errors,
    the reproduction test passing (when there is one), no serious lint error introduced (by identity, pre-existing
    ones allowed, no rule when lint did not run: analysis/serious_lint.py), the tests run (when the project has tests), and no failing test
    introduced compared with the baseline run, by name when both runs name their failures (introduced_failures;
    pre-existing failures are allowed; with no baseline, none is).
    """
    if not attempt.changes:
        return "no change"
    if attempt.status in ("timeout", "failed"):
        return f"the run ended with an error ({attempt.error or attempt.status})"[:200]
    if reproduction_failed(attempt.repro_ran, attempt.repro_passed):
        return "the reproduction test fails"
    lint = lint_problem(attempt.serious_lint_before, attempt.serious_lint)
    if lint:
        return lint
    if not attempt.tests_ran:
        return "the tests did not run" if tests_available else ""
    failing = attempt.tests_failed + attempt.tests_errors
    if baseline is None:
        return f"{failing} failing tests and no baseline run to tell pre-existing failures apart" if failing else ""
    before = failing_tests(baseline)
    introduced, names = introduced_failures(failing, attempt.failing_names, before, baseline.get("failing_names"))
    if names:
        return (f"{len(names)} failing tests introduced: {shown_names(names)} ({failing} failing, {before} before "
                "the attempts)")[:400]
    if introduced:
        return f"{failing - before} failing tests introduced ({failing} failing, {before} before the attempts)"
    if not (attempt.tests_passed or failing or attempt.tests_uncounted) and int(baseline.get("passed") or 0):
        return "no test ran (the project had passing tests before)"
    return ""


def attempt_rank_key(attempt: AttemptResult, baseline: dict | None = None, tests_available: bool | None = None) -> tuple:
    """
    Ranking: eligible attempts first (eligibility_problem: a regression is never compensated by the judge or a small
    diff), then those passing the reproduction test (or without one), then by score. tests_available None = the
    attempt ran tests or there is a baseline.
    """
    available = (attempt.tests_ran or baseline is not None) if tests_available is None else tests_available
    return (bool(eligibility_problem(attempt, baseline, available)),
            reproduction_failed(attempt.repro_ran, attempt.repro_passed), -attempt.score, attempt.number)


def candidate_rank_key(score: float, repro_ok: bool | None, introduced: bool = False) -> tuple:
    """
    Same rule for try_candidates: (no failing test introduced compared with the current version, passes the
    reproduction test or has none, score); higher is better.
    """
    return (not introduced, repro_ok is not False, score)


def score_attempt(attempt: AttemptResult, tests_available: bool) -> float:
    """
    0-100. Tests weigh most (50), then the judge (30), the linter (10) and a small diff (10). A test command that
    succeeded without a count it printed is neutral (25, as no tests), never 50 for one invented pass (E001).
    An attempt that changed nothing scores 0: there is nothing to apply.
    With a reproduction test (bug task): 20 points go to it (the rest is scaled to 80); failing it halves the score.
    """
    if not attempt.changes:
        return 0.0
    if tests_available:
        total = attempt.tests_passed + attempt.tests_failed + attempt.tests_errors
        tests = 50.0 * attempt.tests_passed / total if attempt.tests_ran and total else 0.0
        if attempt.tests_ran and attempt.tests_uncounted:
            tests = 25.0                                    # it succeeded, how many tests is unknown: neutral
    else:
        tests = 25.0                                        # no tests: neutral
    judge = 30.0 * (attempt.judge_rating or 0) / 10 if attempt.judge_rating is not None else 15.0
    lint = max(0.0, 10.0 - 3.0 * attempt.lint_errors)
    size = 10.0 if attempt.diff_lines <= 20 else max(0.0, 10.0 * (1 - (attempt.diff_lines - 20) / 380))
    if attempt.critic_rating is not None:               # local critic model: mixed into the judgement
        critic = 30.0 * attempt.critic_rating / 10
        judge = (judge + critic) / 2 if attempt.judge_rating is not None else critic
    penalty = 5.0 if attempt.status in ("timeout", "failed") else 0.0
    total = max(0.0, tests + judge + lint + size - penalty)
    cross_total = attempt.cross_passed + attempt.cross_failed
    if attempt.cross_ran and cross_total:                # tests written by the attempts, run on this one
        total = 0.85 * total + 15.0 * attempt.cross_passed / cross_total
    if attempt.repro_ran:
        total = 0.8 * total + 20.0 if attempt.repro_passed else 0.4 * total
    if attempt.pairwise_won:
        total += PAIRWISE_BONUS
    return round(min(total, 100.0), 1)


class ArenaStore:
    """Arena records saved as JSON in data/arenas/ (one file per arena)."""

    def __init__(self, root: Path):
        self._root = root
        self._lock = threading.Lock()

    def _file(self, arena_id: str) -> Path:
        if not is_valid_id(arena_id):
            raise ArenaError(msg("Arena not found"))
        return safe_child(self._root, arena_id).with_suffix(".json")

    def create(self, conversation_id: str, project_root: Path, task: str, kind: str = "arena", agent: str = "coder") -> ArenaRecord:
        record = ArenaRecord(new_id(), conversation_id, str(project_root), task, kind=kind, agent=agent)
        self.save(record)
        return record

    def save(self, record: ArenaRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._file(record.id)
        with self._lock:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(record.to_json()), encoding="utf-8")
            temporary.replace(path)

    def get(self, arena_id: str) -> ArenaRecord | None:
        try:
            path = self._file(arena_id)
            return ArenaRecord.from_json(json.loads(path.read_text(encoding="utf-8")))
        except (ArenaError, OSError, ValueError, TypeError):
            return None

    def for_conversation(self, conversation_id: str) -> list[ArenaRecord]:
        records = []
        needle = json.dumps(conversation_id)               # other chats' records are skipped before parsing
        for path in sorted(self._root.glob("*.json")) if self._root.is_dir() else []:
            try:
                if needle not in path.read_text(encoding="utf-8"):
                    continue
            except OSError:
                continue
            record = self.get(path.stem)
            if record and record.conversation_id == conversation_id:
                records.append(record)
        return records

    def mark_interrupted(self, running: set[str] | frozenset[str] = frozenset()) -> int:
        """Arenas still "running" but not in progress in this engine (`running`) were interrupted by a stop."""
        count = 0
        for path in sorted(self._root.glob("*.json")) if self._root.is_dir() else []:
            record = self.get(path.stem)
            if record and record.status == STATUS_RUNNING and record.id not in running:
                record.status, record.message = STATUS_FAILED, "interrupted"
                self.save(record)
                count += 1
        return count

    def remove_old(self, max_age_s: float = RECORD_RETENTION_S, keep: Collection[str] = ()) -> int:
        """Records older than max_age_s removed; keep: ids held by their owner (a project's integrated patch lives
        as long as the project, engine/agents/projects/integration.py kept_records)."""
        limit = time.time() - max_age_s
        removed = 0
        for path in list(self._root.glob("*.json")) if self._root.is_dir() else []:
            if path.stem not in keep and path.stat().st_mtime < limit:
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    def delete(self, arena_id: str) -> None:
        """One record removed (its owner is gone); an unknown id is ignored."""
        if is_valid_id(arena_id):
            self._file(arena_id).unlink(missing_ok=True)

    def delete_conversation(self, conversation_id: str, keep: Collection[str] = ()) -> None:
        for record in self.for_conversation(conversation_id):
            if record.id not in keep:
                self._file(record.id).unlink(missing_ok=True)

    # ------------------------------------------------------------------ #
    # Apply / discard
    # ------------------------------------------------------------------ #

    def check_applicable(self, record: ArenaRecord, number: int) -> AttemptResult:
        if record.status == STATUS_RUNNING:
            raise ArenaError(msg("The arena is still running"))
        if record.kind in SWITCHABLE_KINDS and record.status == STATUS_APPLIED:
            attempt = record.attempt(number)
            if attempt is None:
                raise ArenaError(msg("Attempt {number} not found", number=number))
            if number == record.applied_attempt:
                raise ArenaError(msg("An attempt of this arena was already applied ({number})", number=number))
            if not attempt.changes:
                raise ArenaError(msg("Attempt {number} changed no file", number=number))
            return attempt
        if record.status == STATUS_APPLIED:
            raise ArenaError(msg("An attempt of this arena was already applied ({number})", number=record.applied_attempt))
        if record.status == STATUS_DISCARDED:
            raise ArenaError(msg("The attempts of this arena were discarded"))
        attempt = record.attempt(number)
        if attempt is None:
            raise ArenaError(msg("Attempt {number} not found", number=number))
        if not attempt.changes:
            raise ArenaError(msg("Attempt {number} changed no file", number=number))
        return attempt

    def apply(self, services: PermissionsSandbox, record: ArenaRecord, number: int, keep: bool = False) -> list[str]:
        """
        Writes the changes of the attempt into the real project with a new restore point.
        Returns the changed paths. ArenaError (nothing written) on conflicts. keep: the other attempts keep their
        changes (a project's patch, which an undo makes ready again).
        """
        self.recover(services, record)
        attempt = self.check_applicable(record, number)
        if record.kind in SWITCHABLE_KINDS and record.status == STATUS_APPLIED:
            return self.switch(services, record, number)
        root = Path(record.project_root).resolve()
        if not root.is_dir():
            raise ArenaError(msg("Project folder not found: {path}", path=root))
        targets: list[tuple[Path, FileChange, bytes | None]] = []
        conflicts: list[str] = []
        for change in attempt.file_changes():
            target = (root / change.path).resolve()
            if not target.is_relative_to(root):
                raise ArenaError(msg("Path outside the project: {path}", path=change.path))
            # Bytes, like the baseline hash (worktrees.file_hash): reading text would turn CRLF into LF
            current = target.read_bytes() if target.is_file() else None
            if (hashlib.sha1(current).hexdigest() if current is not None else "") != change.before_hash:
                conflicts.append(change.path)
            if current is not None and replace_problem(target):
                raise ArenaError(msg("A file cannot be replaced safely, nothing was applied: {problem}",
                                     problem=replace_problem(target)))   # e.g. a hard link
            targets.append((target, change, current))
        if conflicts:
            raise ArenaError(msg("These files changed in the project after the arena started: {files}. "
                                 "Nothing was applied.", files=", ".join(conflicts[:8])))
        checkpoints = services.checkpoints
        checkpoint_id = None
        if checkpoints is not None:
            label = {"arena": f"Arena attempt {number}: ", "team": "Team task: "}.get(record.kind, "Isolated delegation: ") + record.task
            checkpoint_id = checkpoints.begin(record.conversation_id, label)
        def applied() -> None:
            record.status, record.applied_attempt, record.checkpoint_id = STATUS_APPLIED, number, checkpoint_id
            for other in record.attempts:
                if other.number != number and not keep:
                    other.changes = []                     # no longer needed: keeps the record small

        written = self._write_all(services, record, checkpoint_id,
                                  [(target, current, change.after) for target, change, current in targets], applied)
        services.file_reads.forget_conversation(record.conversation_id)   # the changed files must be read again
        return written

    def _write_all(self, services: PermissionsSandbox, record: ArenaRecord, checkpoint_id: int | None,
                   writes: list[tuple[Path, bytes | None, str | None]], finish: Callable[[], None]) -> list[str]:
        """All the files or none (arena_write.py): (target, its bytes now, the new text; None = absent)."""
        root = Path(record.project_root).resolve()
        try:
            return arena_write.write_all(services.checkpoints, record, root, checkpoint_id, writes, self.save,
                                         finish)
        except OSError as exc:
            raise ArenaError(msg("A file cannot be replaced safely, nothing was applied: {problem}",
                                 problem=exc)) from exc             # the ones already written were put back

    def recover(self, services: PermissionsSandbox, record: ArenaRecord) -> bool:
        """An earlier write of this record cut in the middle by a stop, put back (arena_write.py)."""
        return arena_write.recover(services.checkpoints, record, self.save)

    def recover_interrupted(self, checkpoints: Any) -> int:
        """The records an engine that stopped left in the middle of a write: their files put back (arena_write.py)."""
        count = 0
        for path in sorted(self._root.glob("*.json")) if self._root.is_dir() else []:
            record = self.get(path.stem)
            if record is not None and record.applying and arena_write.recover(checkpoints, record, self.save):
                count += 1
        return count

    def switch(self, services: PermissionsSandbox, record: ArenaRecord, number: int) -> list[str]:
        """
        Best-of-N: the project holds the applied attempt; undo it and write attempt `number` instead (both relative to
        the state before the turn). ArenaError (nothing written) when a file differs from what the applied attempt left.
        """
        self.recover(services, record)
        target_attempt = self.check_applicable(record, number)
        current_attempt = record.attempt(record.applied_attempt or 0)
        if current_attempt is None:
            raise ArenaError(msg("Attempt {number} not found", number=record.applied_attempt))
        root = Path(record.project_root).resolve()
        if not root.is_dir():
            raise ArenaError(msg("Project folder not found: {path}", path=root))
        applied = {change.path: change for change in current_attempt.file_changes()}
        wanted = {change.path: change for change in target_attempt.file_changes()}
        writes: list[tuple[Path, bytes | None, str | None]] = []
        conflicts: list[str] = []
        for relative in sorted(set(applied) | set(wanted)):
            target = (root / relative).resolve()
            if not target.is_relative_to(root):
                raise ArenaError(msg("Path outside the project: {path}", path=relative))
            expected = applied[relative].after if relative in applied else wanted[relative].before
            new = wanted[relative].after if relative in wanted else applied[relative].before
            current = _project_text(target)
            if current != expected:
                conflicts.append(relative)
            if target.is_file() and replace_problem(target):
                raise ArenaError(msg("A file cannot be replaced safely, nothing was applied: {problem}",
                                     problem=replace_problem(target)))
            if current != new:
                writes.append((target, target.read_bytes() if target.is_file() else None, new))
        if conflicts:
            raise ArenaError(msg("These files changed in the project after the arena started: {files}. "
                                 "Nothing was applied.", files=", ".join(conflicts[:8])))
        checkpoints = services.checkpoints
        checkpoint_id = None
        if checkpoints is not None:
            label = "Tree search: node" if record.kind == TREE_SEARCH else "Best of N: attempt"
            checkpoint_id = checkpoints.begin(record.conversation_id, f"{label} {number}: " + record.task)
        def switched() -> None:
            record.applied_attempt, record.checkpoint_id = number, checkpoint_id

        written = self._write_all(services, record, checkpoint_id, writes, switched)
        services.file_reads.forget_conversation(record.conversation_id)
        return written

    def discard(self, record: ArenaRecord) -> None:
        if record.status == STATUS_RUNNING:
            raise ArenaError(msg("The arena is still running"))
        if record.status == STATUS_APPLIED:
            raise ArenaError(msg("An attempt of this arena was already applied ({number})", number=record.applied_attempt))
        record.status = STATUS_DISCARDED
        for attempt in record.attempts:
            attempt.changes = []
        self.save(record)


def _project_text(path: Path) -> str | None:
    """Text of a project file as the attempts record it (None = missing; undecodable bytes are replaced)."""
    if not path.is_file():
        return None
    return path.read_bytes().decode("utf-8", errors="replace")


def arena_card(record: ArenaRecord) -> dict[str, Any]:
    """Special chat attachment that the interface shows as the Arena card."""
    return {"id": new_id(), "kind": "arena", "name": "arena", "arena_id": record.id, "arena_kind": record.kind}


def arena_store(services: PermissionsSandbox) -> ArenaStore:
    """The store of the engine (created on first use, kept on the services)."""
    store = getattr(services, "arenas", None)
    if store is None:
        store = ArenaStore(services.settings.paths.data_dir / "arenas")
        services.arenas = store
    return store
