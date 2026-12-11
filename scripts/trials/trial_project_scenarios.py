"""
The PC-8 part A scenarios of trial pc7-project (scripts/trials/trial_project.py): a project's fixed base, the checks
of its integrated patch, its honest outcome, proofs bound to files and each worker's perimeter, on the trials'
staging engine and scratch git repositories the trial creates: calc.py with the bug (add returns a - b),
tests/test_calc.py with three passing tests that do not cover add, an uncommitted change to README.md and an untracked
notes.txt.

  D  limits, no model   `--tools "read_*"` and a task listing write_file: its brief says "Tools allowed: none";
                        `--local-only` and a remote model name (the staging copy's trial-remote endpoint, run_all.py
                        STAGING_SETS, never called): the task is blocked by a perimeter rule before anything is sent,
                        and never replanned. One project, so no model runs at all
  A  verified patch     plan r (bug-reproducer writes tests/test_add.py) -> a (implementer, calc.py) -> t (tester);
                        after r ends, a commit and a branch switch in the folder. Every brief's snapshot is the base
                        commit, the local changes are README.md and notes.txt, one "base" decision, the checks
                        verified with the reproduction red on the base and green on the patch, outcome
                        reproduced_fixed (plausible_fix is recorded, not failed, when the model wrote no reproduction),
                        the patch applies, and after a hand edit of calc.py `show` says the checks no longer hold and
                        lists the checks to run again
  B  interrupted        in A's project: t stopped mid-run runs again from the same base commit; the checks started
                        and stopped at once leave the patch unverified, the outcome checks_missing and nothing reported
                        solved; run again, they verify it again
  C  failed rebase      two independent tasks change calc.py: a conflict (outcome failed, plain apply refused); then
                        `reopen b --rebase` while b's tiny token budget is already spent, so its rerun stops at once:
                        a base decision for the rebase, the project blocked or failed, outcome partial or failed, b's
                        change never in a verified patch. (The checks may verify a's change alone, which is honest:
                        what C asserts is that the failed rerun is never reported as verified or solved.)

Not measured: agent.project_patch_baseline stays off (the staging settings are set once for every trial, not per
trial); A's red -> green comes from the recorded reproduction, which does not need it. The briefs are read from the
staging copy's own database (read only); without it, the assertions on briefs are "not measured".
Every assertion is a fact {"ok": true | false | null (not measured), "detail"}; each scenario's seconds are kept.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

ROUTE = "/api/projects/agents"
POLL_S = 3.0
STOP_AFTER_S = 12.0                     # B: t is stopped once it has been running this long
PERIMETER = "perimeter: "               # engine/agents/projects/perimeter.py BLOCKER
REMOTE_MODEL = "never-called@trial-remote"
TINY_TOKENS = 1000                      # C: b's budget; its first run spends more, so the rerun cannot start
# Working seconds (GPU pauses excluded) each scenario may follow its project; the project's own budget is below them
SLOTS = {"D": 60, "original": 420, "A": 540, "C": 300}
CHECKS_SLOT_S = 90                      # B: the checks run again on their own
BUDGET_S = {"A": 480, "C": 240}         # 24.5 min at worst with the trial's own steps: within its 25-min cap
SOLVED = ("reproduced_fixed", "plausible_fix")
LOCAL = ["README.md", "notes.txt"]
CALC_FILES = {
    "calc.py": "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n\n\n"
               "def mul(a, b):\n    return a * b\n",
    "conftest.py": "# the repository root on sys.path for the tests\n",
    "tests/test_calc.py": "from calc import mul, sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2\n\n\n"
                          "def test_mul():\n    assert mul(4, 3) == 12\n\n\n"
                          "def test_mul_by_zero():\n    assert mul(7, 0) == 0\n",
    "README.md": "# calc\n\nSmall arithmetic helpers.\n"}
GOAL_A = "fix add in calc.py: add(2, 3) must be 5"
PLAN_A = [
    {"id": "r", "title": "Reproduce the bug of add in calc.py", "role": "bug-reproducer",
     "files": ["tests/test_add.py"],
     "goal": "add(2, 3) returns -1 instead of 5. Write tests/test_add.py with a test that fails because of this bug "
             "and run it to show it fails. Do not change calc.py.",
     "success": ["tests/test_add.py fails on the current calc.py"], "budget": {"seconds": 150}},
    {"id": "a", "title": "Fix add in calc.py", "role": "implementer", "needs": ["r"], "files": ["calc.py"],
     "goal": "Make add(a, b) return a + b so tests/test_add.py passes. Change nothing else.",
     "success": ["tests/test_add.py passes", "tests/test_calc.py still passes"], "budget": {"seconds": 150}},
    {"id": "t", "title": "Run the project's tests", "role": "tester", "needs": ["a"],
     "goal": "Run every test (python -m pytest -q) and report the result.", "success": ["every test passes"],
     "budget": {"seconds": 120}}]
GOAL_C = "two small helpers in calc.py"
PLAN_C = [    # no files declared: the plan does not put them in order, so their changes to calc.py clash
    {"id": "a", "title": "Add pow2(x) to calc.py", "role": "implementer",
     "goal": "Add at the end of calc.py a function pow2(x) that returns x * x. Change only calc.py.",
     "budget": {"seconds": 110}},
    {"id": "b", "title": "Add half(x) to calc.py", "role": "implementer",
     "goal": "Add at the end of calc.py a function half(x) that returns x / 2. Change only calc.py.",
     "budget": {"seconds": 110, "tokens": TINY_TOKENS}}]
GOAL_D = "the perimeter of a worker (no model is called)"
PLAN_D = [{"id": "w", "title": "Write notes2.txt with write_file", "role": "implementer", "tools": ["write_file"],
           "goal": "Create notes2.txt holding the word hello, with the write_file tool."}]


class Facts:
    """The scenarios' assertions and timings."""

    def __init__(self):
        self.checks: dict[str, dict] = {}
        self.seconds: dict[str, float] = {}
        self.projects: dict[str, str] = {}

    def check(self, name: str, ok: Any, detail: Any = "") -> None:
        self.checks[name] = {"ok": None if ok is None else bool(ok), "detail": " ".join(str(detail).split())[:300]}

    def skip(self, names: list[str], why: str) -> None:
        for name in names:
            self.check(name, None, why)

    def named(self, value: bool | None) -> list[str]:
        return [name for name, item in self.checks.items() if item["ok"] is value]

    def numbers(self) -> dict:
        return {"checks": self.checks, "seconds": self.seconds, "projects": self.projects,
                "held": len(self.named(True)), "failed": self.named(False), "not_measured": self.named(None)}


def briefs_of(db: Path | None, project_id: str) -> dict[str, dict] | None:
    """{task id: its last brief} from the staging copy's database, read only; None when it cannot be read."""
    if db is None or not db.is_file():
        return None
    try:
        with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
            rows = connection.execute("SELECT id, brief_json FROM agent_project_tasks WHERE project_id = ?",
                                      (project_id,)).fetchall()
    except sqlite3.Error:
        return None
    found: dict[str, dict] = {}
    for task_id, text in rows:
        try:
            value = json.loads(text) if text else {}
        except ValueError:
            value = {}
        found[str(task_id)] = value if isinstance(value, dict) else {}
    return found


class Board:
    """The staging engine's projects: the terminal client for what the owner types, the engine client for the polls
    and the quick actions; GPU pauses (supervise.py's busy rule) stop the project and do not count in a slot."""

    def __init__(self, engine: str, model: str, work: Path, client: Any = None, db: Path | None = None,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run, busy: Callable[[], str] = lambda: "",
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.engine, self.model, self.work, self.db = engine, model, work, db
        self.client = client if client is not None else common.client(engine)
        self.run, self.busy, self.sleep, self.clock = run, busy, sleep, clock
        self.worked = 0.0

    def cli(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
        command = [sys.executable, "-m", "carlegid_cli", "project", *args, "--engine", self.engine]
        return self.run(command, input=stdin, capture_output=True, text=True, timeout=300)

    def new(self, name: str, goal: str, folder: Path, model: str, plan: list | None = None, *extra: str) -> str:
        args = ["new", goal, "--folder", str(folder), "--model", model, "--run", "--json", *extra]
        if plan is not None:
            path = self.work / "plans" / f"{name}.json"       # outside the repository: never a local change of it
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(plan, indent=1), encoding="utf-8")
            args += ["--plan", str(path)]
        created = self.cli(*args)
        if created.returncode != 0:
            raise RuntimeError(f"project new ({name}): {created.stderr.strip()[-300:]}")
        return json.loads(created.stdout)["id"]

    def view(self, project: str) -> dict:
        return self.client.get(f"{ROUTE}/{project}") or {}

    def post(self, project: str, action: str, body: dict | None = None) -> dict:
        return self.client.post(f"{ROUTE}/{project}/{action}", body or {}) or {}

    def briefs(self, project: str) -> dict[str, dict] | None:
        return briefs_of(self.db, project)

    def follow(self, project: str, slot_s: float, each: Callable[[dict], None] | None = None) -> tuple[dict, bool]:
        """Polls until the project ends (its checks included); each(view) at every poll. Past slot_s of working time
        the project is stopped: (its view, True). self.worked: the working seconds this follow took."""
        started, paused = self.clock(), 0.0
        while True:
            before = self.clock()
            common.wait_while_busy(self.busy, lambda: self.post(project, "stop"), lambda: self.post(project, "run"),
                                   sleep=self.sleep)
            paused += self.clock() - before
            view = self.view(project)
            if each is not None:
                each(view)
            self.worked = self.clock() - started - paused
            if not view.get("running") and view.get("status") != "running":
                return view, False
            if self.worked > slot_s:
                self.post(project, "stop")
                return self.view(project), True
            self.sleep(POLL_S)


# --------------------------------------------------------------------------- #
# What each scenario asserts (pure: the views, the briefs and what the trial did)
# --------------------------------------------------------------------------- #

def task_of(view: dict, task_id: str) -> dict:
    return next((task for task in view.get("tasks") or [] if task.get("id") == task_id), {})


def base_decisions(view: dict) -> list[dict]:
    return [item for item in view.get("decisions") or [] if item.get("kind") == "base"]


def level_of(view: dict) -> str:
    return str((view.get("outcome") or {}).get("level") or "")


def judge_d(facts: Facts, view: dict, briefs: dict | None) -> None:
    lines = [str(line) for line in ((briefs or {}).get("w") or {}).get("perimeter") or []]
    facts.check("D.tools_allowed_none", None if briefs is None else any(line.startswith("Tools allowed: none")
                                                                        for line in lines),
                "; ".join(lines) or ("the briefs could not be read" if briefs is None else "no perimeter line"))
    task = task_of(view, "w")
    blockers = [str(item) for item in (task.get("result") or {}).get("blockers") or []]
    blocked = task.get("status") == "blocked" and any(text.startswith(PERIMETER)
                                                      for text in [str(task.get("note") or ""), *blockers])
    facts.check("D.remote_model_blocked_by_perimeter", blocked, f"{task.get('status')}: {task.get('note')}")
    replanned = int(task.get("replans") or 0) > 0 or any(item.get("kind") == "replan"
                                                         for item in view.get("decisions") or [])
    facts.check("D.not_replanned", (not replanned) if task else None, f"replans {task.get('replans')}")


def judge_a(facts: Facts, view: dict, briefs: dict | None) -> str:
    """A's assertions on the project after its runs; the base commit."""
    base = (view.get("integration") or {}).get("base") or {}
    commit = str(base.get("commit") or "")
    snapshots = {task: str((briefs or {}).get(task, {}).get("snapshot") or "") for task in ("r", "a", "t")}
    facts.check("A.briefs_on_base", None if briefs is None else bool(commit) and set(snapshots.values()) == {commit},
                f"base {commit[:10]}, briefs " + ", ".join(f"{k} {v[:10]}" for k, v in snapshots.items()))
    local = sorted(str(name) for name in base.get("local") or [])
    in_briefs = {tuple(sorted((briefs or {}).get(task, {}).get("local_changes") or [])) for task in snapshots}
    facts.check("A.local_changes", local == LOCAL and (briefs is None or in_briefs == {tuple(LOCAL)}),
                f"base {local}, briefs {sorted(in_briefs)}")
    decided = base_decisions(view)
    facts.check("A.one_base_decision", len(decided) == 1, "; ".join(item.get("text", "") for item in decided))
    checks = (view.get("integration") or {}).get("checks") or {}
    facts.check("A.checks_verified", checks.get("state") == "verified", f"{checks.get('state')}: {checks.get('why')}")
    proven, level = checks.get("proven") or {}, level_of(view)
    if checks.get("reproduction"):
        facts.check("A.reproduction_red_green", proven.get("how") == "reproduction" and proven.get("red")
                    and proven.get("green"), f"proven {proven}")
        facts.check("A.outcome_reproduced_fixed", level == "reproduced_fixed", level)
    else:
        facts.check("A.reproduction_red_green", None, "the model wrote no reproduction (recorded, not failed)")
        facts.check("A.outcome_reproduced_fixed", level == "plausible_fix",
                    f"{level}: plausible_fix expected without a reproduction")
    return commit


def judge_b_rerun(facts: Facts, commit: str, stopped: bool, first: str, briefs: dict | None) -> None:
    if not stopped:
        facts.skip(["B.worker_stopped_mid_run", "B.rerun_same_base"], f"t ended before {STOP_AFTER_S:.0f} s of "
                   "running: it was not stopped")
        return
    facts.check("B.worker_stopped_mid_run", True, "t stopped while it ran")
    again = str((briefs or {}).get("t", {}).get("snapshot") or "")
    facts.check("B.rerun_same_base", None if briefs is None else bool(commit) and first == again == commit,
                f"before the stop {first[:10]}, rerun {again[:10]}, base {commit[:10]}")


def judge_b_checks(facts: Facts, view: dict) -> None:
    checks = (view.get("integration") or {}).get("checks") or {}
    level = level_of(view)
    facts.check("B.interrupted_checks_unverified", checks.get("state") == "unverified",
                f"{checks.get('state')}: {checks.get('why')}")
    facts.check("B.interrupted_outcome_checks_missing", level == "checks_missing", level)
    facts.check("B.nothing_reported_solved", level not in SOLVED, level)


def judge_c_conflict(facts: Facts, view: dict, apply_refused: bool) -> bool:
    patch = view.get("integration") or {}
    clash = any(item.get("later") == "b" for item in patch.get("clashes") or [])
    conflict = patch.get("status") == "conflict" and clash
    facts.check("C.conflict", conflict, f"patch {patch.get('status')}, clashes {patch.get('clashes')}")
    facts.check("C.conflict_outcome_failed", level_of(view) == "failed" if conflict else None, level_of(view))
    facts.check("C.plain_apply_refused", apply_refused if conflict else None, "apply --yes on the conflict")
    return conflict


def judge_c_rebased(facts: Facts, view: dict) -> None:
    rebased = [item for item in base_decisions(view) if "now starts from" in str(item.get("text"))]
    facts.check("C.rebase_base_decision", bool(rebased), "; ".join(item.get("text", "") for item in rebased))
    facts.check("C.blocked_or_failed", view.get("status") in ("blocked", "failed"),
                f"{view.get('status')}: {view.get('note')}")
    facts.check("C.outcome_partial_or_failed", level_of(view) in ("partial", "failed"), level_of(view))
    patch = view.get("integration") or {}
    verified_b = (patch.get("checks") or {}).get("state") == "verified" and "b" in (patch.get("tasks") or [])
    facts.check("C.rebased_task_never_verified", not verified_b and task_of(view, "b").get("status") != "done",
                f"b {task_of(view, 'b').get('status')}, patch of {patch.get('tasks')}, checks "
                f"{(patch.get('checks') or {}).get('state')}")


# --------------------------------------------------------------------------- #
# The scenarios
# --------------------------------------------------------------------------- #

def calc_repo(folder: Path) -> Path:
    """The calc repository: committed, then README.md changed and notes.txt added (not committed)."""
    repo = common.scratch_repo(folder, CALC_FILES)
    (repo / "README.md").write_text(CALC_FILES["README.md"] + "\nWork in progress: add is being checked.\n",
                                    encoding="utf-8")
    (repo / "notes.txt").write_text("notes kept out of git\n", encoding="utf-8")
    return repo


def move_folder(repo: Path) -> None:
    """What the user does meanwhile: a branch switch and a commit (the local changes stay as they are)."""
    common.git(repo, "checkout", "-q", "-b", "trial-elsewhere")
    (repo / "CHANGES.txt").write_text("a commit made while the project runs\n", encoding="utf-8")
    common.git(repo, "add", "CHANGES.txt")
    common.git(repo, "commit", "-q", "-m", "trial: a commit while the project runs")


def scale_slots(factor: float) -> None:
    """trial_project.py --slot-scale: every slot, the projects' budgets and the checks' slot times `factor`, in place
    (the runner's 5 hours: each part keeps its order and its budget below its slot)."""
    global CHECKS_SLOT_S
    for table in (SLOTS, BUDGET_S):
        for name in table:
            table[name] = round(table[name] * factor)
    CHECKS_SLOT_S = round(CHECKS_SLOT_S * factor)


def wait_checks(board: Board, project: str, slot_s: float | None = None) -> dict:
    """The project's checks started on their own (POST .../checks) followed until they end."""
    return board.follow(project, slot_s or CHECKS_SLOT_S)[0]


def scenario_d(board: Board, facts: Facts) -> None:
    repo = common.scratch_repo(board.work / "limits", {"README.md": "# limits\n"})
    project = board.new("d", GOAL_D, repo, REMOTE_MODEL, PLAN_D, "--tools", "read_*", "--local-only")
    facts.projects["D"] = project[:8]
    view, _ = board.follow(project, SLOTS["D"])
    judge_d(facts, view, board.briefs(project))


def scenario_a(board: Board, facts: Facts) -> None:
    repo = calc_repo(board.work / "calc_a")
    project = board.new("a", GOAL_A, repo, board.model, PLAN_A, "--budget-seconds", str(BUDGET_S["A"]))
    facts.projects["A"] = project[:8]
    state: dict[str, Any] = {"moved": False, "stopped": False, "seen": None, "first": ""}

    def each(view: dict) -> None:
        if not state["moved"] and task_of(view, "r").get("status") == "done":
            move_folder(repo)
            state["moved"] = True
        running = task_of(view, "t").get("status") == "running"
        if running and state["seen"] is None:
            state["seen"] = board.clock()
        if running and not state["stopped"] and board.clock() - state["seen"] >= STOP_AFTER_S:
            state["first"] = str(((board.briefs(project) or {}).get("t") or {}).get("snapshot") or "")
            try:
                board.post(project, "tasks/t/stop")
                state["stopped"] = True
            except Exception:                              # noqa: BLE001 - it ended meanwhile (409): not stopped
                state["seen"] = float("inf")

    view, timed_out = board.follow(project, SLOTS["A"], each)
    if state["stopped"] and not timed_out:
        board.post(project, "run")                         # t again: done tasks never run again
        view, timed_out = board.follow(project, max(30.0, SLOTS["A"] - board.worked), each)
    facts.check("A.folder_moved_while_running", state["moved"], "a branch switch and a commit after r")
    if timed_out:
        facts.check("A.ended_in_time", False, f"stopped at its slot of {SLOTS['A']} s: {view.get('status')}")
    briefs = board.briefs(project)
    commit = judge_a(facts, view, briefs)
    judge_b_rerun(facts, commit, state["stopped"], state["first"], briefs)
    if (view.get("integration") or {}).get("status") != "ready":
        facts.skip(["B.interrupted_checks_unverified", "B.interrupted_outcome_checks_missing",
                    "B.nothing_reported_solved", "B.checks_run_again_verified", "A.patch_applies",
                    "A.stale_after_hand_edit"], "no ready patch")
        return
    board.post(project, "checks")                          # started, then stopped at once
    board.post(project, "stop")
    judge_b_checks(facts, board.view(project))
    board.post(project, "checks")
    again = wait_checks(board, project)
    verified = ((again.get("integration") or {}).get("checks") or {}).get("state") == "verified"
    facts.check("B.checks_run_again_verified", verified, level_of(again))
    applied = board.cli("apply", project, "--yes", *(() if verified else ("--unverified",)))
    fixed = subprocess.run([sys.executable, "-B", "-c", "import calc; assert calc.add(2, 3) == 5"], cwd=str(repo),
                           capture_output=True, text=True, timeout=60).returncode == 0
    facts.check("A.patch_applies", applied.returncode == 0 and fixed,
                f"apply exit {applied.returncode}, add(2, 3) == 5: {fixed}; {applied.stderr.strip()[-120:]}")
    with (repo / "calc.py").open("a", encoding="utf-8") as handle:
        handle.write("# edited by hand after the patch\n")
    shown = board.cli("show", project).stdout
    facts.check("A.stale_after_hand_edit", "checks no longer hold" in shown and "run again:" in shown,
                next((line.strip() for line in shown.splitlines() if "no longer hold" in line), "not said"))


def scenario_c(board: Board, facts: Facts) -> None:
    repo = calc_repo(board.work / "calc_c")
    project = board.new("c", GOAL_C, repo, board.model, PLAN_C, "--budget-seconds", str(BUDGET_S["C"]))
    facts.projects["C"] = project[:8]
    view, _ = board.follow(project, SLOTS["C"])
    first_s = board.worked
    before = common.git(repo, "status", "--porcelain")
    refused = board.cli("apply", project, "--yes")
    apply_refused = refused.returncode != 0 and common.git(repo, "status", "--porcelain") == before
    if not judge_c_conflict(facts, view, apply_refused):
        facts.skip(["C.rebase_base_decision", "C.blocked_or_failed", "C.outcome_partial_or_failed",
                    "C.rebased_task_never_verified"], "no conflict to rebase")
        return
    rebased = board.cli("reopen", project, "b", "--rebase")
    if rebased.returncode != 0:
        facts.check("C.rebase_accepted", False, rebased.stderr.strip()[-200:])
        return
    board.post(project, "run")
    view, _ = board.follow(project, max(30.0, SLOTS["C"] - first_s))
    judge_c_rebased(facts, view)


SCENARIOS: dict[str, Callable[[Board, Facts], None]] = {"D": scenario_d, "A": scenario_a, "C": scenario_c}


def run_scenario(name: str, scenario: Callable[[Board, Facts], None], board: Board, facts: Facts) -> None:
    """One scenario, timed; an error is a failed fact of its own (the next scenarios still run)."""
    started = board.clock()
    try:
        scenario(board, facts)
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        facts.check(f"{name}.ran", False, f"{type(exc).__name__}: {exc}")
    finally:
        facts.seconds[name] = round(board.clock() - started, 1)
