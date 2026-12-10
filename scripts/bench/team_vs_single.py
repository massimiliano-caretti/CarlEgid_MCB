"""
PC-7.5: when does the team pay off? One agent, a targeted delegation and the coding team on the same small task set,
at the same model, machine and budget. A trial the owner launches (it uses the GPU for hours): `--dry-run` first.

    python scripts/bench/team_vs_single.py --dry-run                       # the plan and its duration, nothing runs
    python scripts/bench/team_vs_single.py --model qwen3.5:9b --label pc75-1 [--engine URL] [--repeat 2]
    python scripts/bench/team_vs_single.py --report data/bench/team_vs_single/pc75-1.jsonl

Arms (the same prompt of each task, one note added by coding_bench_scenarios.py; the protocol of
docs/BENCH_OPENHANDS.md: same model, same GPU kept free, one attempt per run, the task's own time budget):
  single      "do the work yourself": no sub-agent, no team
  delegated   "hand it to a sub-agent and check its result" (delegate_task, the existing delegation scenario)
  team        the persistent project coordinator (engine/agents/projects/, team_project_arm.py): the prompt is a
              project's goal with a fixed team plan (explore, fix, test, each in its own worktree) and one shared
              budget; its integrated patch is applied, then graded like the other arms
Tasks: TASKS below, from bench/suite_v2 (one or two per kind of work), graded by the suite's hidden checks
(scripts/bench/run_coding_bench.py run_suite_task: the same grading as every coding bench run). The arm order
rotates task by task, so no arm always runs on a warm cache.

Measures, per arm and per kind of work (category):
  correct patches       runs whose hidden checks passed
  false "done"          runs that claimed success and failed the checks (row false_done)
  first valid patch     seconds to the first patch that passes the checks: candidate checkpoints are registered during
                        the run (the working copy each time it changes; the team's done tasks) and verified in order
                        after it by the same hidden checks (team_checkpoints.py, row first_valid_s); none passing, the
                        run's wall time when it passed, the upper bound it always is (row seconds; valid_times()
                        shows both); the median over the runs with a valid patch
  tokens                prompt + output tokens of the run as the engine counts them (sub-agents included where the
                        run record has them; the team: every token of the project's roles)
  successful resumes    a resume probe per arm on RESUME_TASKS: the turn is stopped at RESUME_AT of its budget, then
                        "continue" is sent in the same chat for the rest; the team's project instead goes through an
                        engine restart at RESUME_AT (`restart`, the trials' staging copy; else a stop), then resumes.
                        A resume succeeds when the task then passes

The rule (decide(), written into docs/manual/capabilities.md "When the team pays off"): automatic orchestration is
enabled for a kind of work only where the team (or the delegation) beats the single agent on THIS machine: at least
MIN_GAIN more correct patches out of the runs of that kind, no more false "done", and a first valid patch at most
MAX_SLOWDOWN times slower. Everywhere else one agent stays the default (small tasks stay with one agent, PC-7.4).

Results: data/bench/team_vs_single/<label>.jsonl (one row per run) and <label>.md (the summary and the decision).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

ARMS = ("single", "delegated", "team")
SCENARIO = {"single": "single", "delegated": "delegation", "team": "team"}
# The fixed task set: (suite v2 id, category), single-file to monorepo. The default fits the owner's rule for a trial
# (expected well under 5 h); --extended adds one task of every other kind of work (about twice as long)
TASKS = (("01_invoice_rounding", "bugfix_single"), ("03_inventory_reservations", "bugfix_multi"),
         ("05_agenda_tags", "feature_multi"), ("17_monorepo_geo_units", "monorepo"))
EXTENDED = (("11_failing_test_slug", "failing_test"), ("06_shapes_refactor", "refactor_api"),
            ("13_write_tests_ledger", "test_writing"), ("22_api_pagination", "feature_multi"))
RESUME_TASKS = ("01_invoice_rounding",)
RESUME_AT = 0.4                     # the share of the budget after which the resume probe stops the turn
RESUME_MESSAGE = "continue"
EXPECTED_SHARE = 0.6                # a run's expected share of its budget (for the estimate; the bound is 1.0)
SETUP_S = 45                        # working copy, chat, grading per run
MIN_GAIN = 0.15                     # the share of the runs the team must solve beyond the single agent
MAX_SLOWDOWN = 1.5
OUTPUT = ROOT / "data" / "bench" / "team_vs_single"


@dataclass(frozen=True)
class PlannedRun:
    arm: str
    task: str
    category: str
    budget_s: float
    repeat: int = 0
    resume: bool = False


def budgets(tasks: Iterable[str] | None = None) -> dict[str, float]:
    """{task id: its time budget} from bench/suite_v2/<id>/task.yaml."""
    import yaml

    found = {}
    for task, _ in TASKS + EXTENDED:
        if tasks is not None and task not in tasks:
            continue
        spec = yaml.safe_load((ROOT / "bench" / "suite_v2" / task / "task.yaml").read_text(encoding="utf-8")) or {}
        found[task] = float(spec.get("time_budget_s") or 1200)
    return found


def plan(repeat: int = 1, tasks: Iterable[str] | None = None, resume: bool = True,
         budget_of: dict[str, float] | None = None, scale: float = 1.0, extended: bool = False) -> list[PlannedRun]:
    """Every run, in order: the arms rotate task by task, then the resume probes."""
    wanted = set(tasks) if tasks is not None else None
    chosen = [(task, category) for task, category in TASKS + (EXTENDED if extended or wanted else ())
              if wanted is None or task in wanted]
    budget_of = budget_of if budget_of is not None else budgets([task for task, _ in chosen])
    runs: list[PlannedRun] = []
    for number in range(repeat):
        for index, (task, category) in enumerate(chosen):
            shift = (index + number) % len(ARMS)
            for arm in ARMS[shift:] + ARMS[:shift]:
                runs.append(PlannedRun(arm, task, category, budget_of[task] * scale, number))
    if resume:
        for task, category in chosen:
            if task in RESUME_TASKS:
                runs += [PlannedRun(arm, task, category, budget_of[task] * scale, 0, True) for arm in ARMS]
    return runs


def estimate(runs: list[PlannedRun]) -> dict[str, float]:
    """The expected and the longest duration in seconds (every run to its full budget)."""
    longest = sum(run.budget_s + SETUP_S for run in runs)
    expected = sum(run.budget_s * EXPECTED_SHARE + SETUP_S for run in runs)
    return {"runs": len(runs), "expected_s": round(expected), "max_s": round(longest)}


def _resume_text(run: PlannedRun) -> str:
    if not run.resume:
        return ""
    if run.arm == "team":
        return f" (an engine restart at {RESUME_AT:.0%}, then resume)"
    return f" (stopped at {RESUME_AT:.0%}, then continue)"


def render_plan(runs: list[PlannedRun], model: str) -> str:
    times = estimate(runs)
    lines = [f"PC-7.5 team vs single: {times['runs']} runs, model {model}, arms {', '.join(ARMS)}",
             f"expected about {times['expected_s'] / 3600:.1f} h, at most {times['max_s'] / 3600:.1f} h "
             f"(every run to its budget)"]
    for run in runs:
        lines.append(f"  {'resume ' if run.resume else ''}{run.arm:<9} {run.task:<26} {run.category:<14} "
                     f"budget {run.budget_s:.0f} s" + _resume_text(run))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The summary and the rule
# --------------------------------------------------------------------------- #

def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def first_valid_of(row: dict) -> float | None:
    """The run's time to its first valid patch: its first checkpoint the hidden checks passed (first_valid_s), else
    (a row without checkpoints) the end of a passed run; None without a valid patch."""
    value = row["first_valid_s"] if "first_valid_s" in row else (row.get("seconds") if row.get("passed") else None)
    return float(value) if isinstance(value, (int, float)) else None


def valid_times(rows: list[dict]) -> dict[str, dict]:
    """{arm: {"first_valid_s": median time to the first valid patch, "end_s": median end-of-run time of the passed
    runs (the upper bound), "earlier": runs whose valid patch came before their end}} (resume probes left out)."""
    found: dict[str, dict] = {}
    for arm in ARMS:
        mine = [row for row in rows if row.get("arm") == arm and not row.get("resume")]
        if not mine:
            continue
        first = [value for value in map(first_valid_of, mine) if value is not None]
        ends = [float(row["seconds"]) for row in mine if row.get("passed") and isinstance(row.get("seconds"),
                                                                                          (int, float))]
        earlier = 0
        for row in mine:
            first_s, end = first_valid_of(row), row.get("seconds")
            earlier += int(first_s is not None and isinstance(end, (int, float)) and first_s < float(end))
        found[arm] = {"first_valid_s": _median(first), "end_s": _median(ends), "earlier": earlier}
    return found


def render_valid_times(times: dict[str, dict]) -> str:
    lines = ["| Arm | First valid patch (s, checkpoints) | End of run (s, upper bound) | Valid before the end |",
             "|---|---|---|---|"]
    lines += [f"| {arm} | {cell['first_valid_s'] or '-'} | {cell['end_s'] or '-'} | {cell['earlier']} |"
              for arm, cell in times.items()]
    return "\n".join(lines)


def summarize(rows: list[dict]) -> dict[str, dict[str, dict]]:
    """{category | "all": {arm: {runs, correct, false_done, first_valid_s, tokens, resumes, resumes_ok}}}."""
    table: dict[str, dict[str, dict]] = {}
    for row in rows:
        for key in (row.get("category") or "?", "all"):
            cell = table.setdefault(key, {}).setdefault(row["arm"], {
                "runs": 0, "correct": 0, "false_done": 0, "passed_s": [], "tokens": [], "resumes": 0, "resumes_ok": 0})
            if row.get("resume"):
                cell["resumes"] += 1
                cell["resumes_ok"] += int(bool(row.get("passed")))
                continue
            cell["runs"] += 1
            cell["correct"] += int(bool(row.get("passed")))
            cell["false_done"] += int(bool(row.get("false_done")))
            found = first_valid_of(row)
            if found is not None:
                cell["passed_s"].append(found)
            tokens = (row.get("prompt_tokens") or 0) + (row.get("output_tokens") or 0)
            if tokens:
                cell["tokens"].append(float(tokens))
    for arms in table.values():
        for cell in arms.values():
            cell["first_valid_s"] = _median(cell.pop("passed_s"))
            cell["tokens"] = _median(cell.pop("tokens"))
    return table


def decide(table: dict[str, dict[str, dict]]) -> dict[str, str]:
    """{category: "single" | "delegated" | "team"}: the mode automatic orchestration should use (module docstring)."""
    decision = {}
    for category, arms in table.items():
        single = arms.get("single")
        best = "single"
        if single and single["runs"]:
            best_gain = 0.0
            for arm in ("delegated", "team"):
                other = arms.get(arm)
                if not other or not other["runs"]:
                    continue
                gain = other["correct"] / other["runs"] - single["correct"] / single["runs"]
                no_worse_claims = other["false_done"] / other["runs"] <= single["false_done"] / single["runs"]
                slow = (other["first_valid_s"] or 0) > MAX_SLOWDOWN * (single["first_valid_s"] or float("inf"))
                if gain >= MIN_GAIN and no_worse_claims and not slow and gain > best_gain:
                    best, best_gain = arm, gain
        decision[category] = best
    return decision


def render_summary(table: dict[str, dict[str, dict]], decision: dict[str, str]) -> str:
    lines = ["| Kind of work | Arm | Runs | Correct | False done | First valid patch (s) | Tokens | Resumes ok |",
             "|---|---|---|---|---|---|---|---|"]
    for category in sorted(table, key=lambda name: (name == "all", name)):
        for arm in ARMS:
            cell = table[category].get(arm)
            if cell:
                lines.append(f"| {category} | {arm} | {cell['runs']} | {cell['correct']} | {cell['false_done']} | "
                             f"{cell['first_valid_s'] or '-'} | {cell['tokens'] or '-'} | "
                             f"{cell['resumes_ok']}/{cell['resumes']} |")
    lines += ["", "Automatic orchestration (the rule of docs/manual/capabilities.md):"]
    lines += [f"- {category}: {mode}" for category, mode in sorted(decision.items())]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Running (the real runner needs the engine; tests give a fake)
# --------------------------------------------------------------------------- #

Runner = Callable[[PlannedRun], dict]
# Kept in a row when the runner gives them: the first valid patch (team_checkpoints) and the team's project
EXTRA_FIELDS = ("first_valid_s", "first_valid_from", "checkpoints", "checkpoints_tried", "project", "outcome",
                "resumed")


class BenchRunner:
    """Each run through the coding bench's own functions against a running engine (staging or live, GPU free); the
    team arm through the project coordinator (team_project_arm.py). data_dir: the engine's data folder (the team's
    candidates are read from its Arena records; None = only the end of its runs is graded); restart: the engine
    stopped and started again for the team's resume probe (None = the project is stopped instead)."""

    def __init__(self, base: str, model: str, work_root: Path, artifacts: Path, data_dir: Path | None = None,
                 restart: Callable[[], None] | None = None):
        import httpx

        self.base, self.model, self.work_root, self.artifacts = base, model, work_root, artifacts
        self.client = httpx.Client(timeout=httpx.Timeout(30.0, read=None))
        self.data_dir, self.restart = data_dir, restart

    def _task(self, task_id: str):
        from coding_bench_tasks import load_tasks
        return load_tasks("v2", [task_id])[0]

    def __call__(self, run: PlannedRun) -> dict:
        from coding_bench_grading import RunOptions

        task = self._task(run.task)
        name = f"{run.arm}-{run.task}-{run.repeat}{'-resume' if run.resume else ''}"
        work_dir, artifacts = self.work_root / name, self.artifacts / name
        options = RunOptions(model=self.model, timeout_s=run.budget_s, scenario=SCENARIO[run.arm])
        if run.arm == "team":
            from team_project_arm import Http, ProjectArm
            arm = ProjectArm(Http(self.client, self.base), self.model, self.data_dir, self.restart,
                             resume_at=RESUME_AT)
            return arm(task, work_dir, artifacts, options, run.budget_s, resume=run.resume)
        if run.resume:
            return self._resume(task, work_dir, artifacts, options, run)
        return self._watched(task, work_dir, artifacts, options)

    def _watched(self, task, work_dir: Path, artifacts: Path, options) -> dict:
        """run_suite_task with the working copy watched for candidates, verified after the run (team_checkpoints)."""
        import shutil

        from coding_bench_grading import prepare_task
        from run_coding_bench import run_suite_task
        from team_checkpoints import Checkpoints, Watcher, first_valid, grade_files

        pristine_dir = artifacts / "pristine"                  # a fresh copy: what the working copy starts as
        shutil.rmtree(pristine_dir, ignore_errors=True)
        pristine = prepare_task(task, pristine_dir, options)
        shutil.rmtree(pristine_dir, ignore_errors=True)
        checkpoints = Checkpoints()
        with Watcher(work_dir, pristine, checkpoints):
            row = run_suite_task(self.client, self.base, task, work_dir, artifacts, options)
        found = first_valid(checkpoints, lambda candidate: grade_files(task, artifacts / "checkpoint",
                                                                       candidate.files, options),
                            row.get("seconds"), bool(row.get("passed")))
        return {**row, **found}

    def _resume(self, task, work_dir: Path, artifacts: Path, options, run: PlannedRun) -> dict:
        """Stopped at RESUME_AT of the budget, then "continue" in the same chat for the rest; graded at the end."""
        from coding_bench_grading import grade_task, prepare_task
        from coding_bench_scenarios import prompt_for
        from coding_bench_turns import engine_for

        artifacts.mkdir(parents=True, exist_ok=True)
        before = prepare_task(task, work_dir, options)
        engine = engine_for(self.client, self.base)
        chat = engine.create_chat(temporary=True)
        engine.set_code_folder(chat, work_dir)
        body = {"conversation_id": chat, "model": self.model, "full_access": True, "computer_access": True,
                "autonomous": True, "time_budget_s": run.budget_s,
                "message": prompt_for(options.scenario, task.spec["prompt"].strip())}
        started = time.monotonic()
        engine.stream_turn(body, budget_s=run.budget_s * RESUME_AT)
        engine.stream_turn({**body, "message": RESUME_MESSAGE}, budget_s=max(60.0, run.budget_s * (1 - RESUME_AT)))
        seconds = round(time.monotonic() - started, 1)
        grade = grade_task(task, work_dir, before)
        engine.delete(chat)
        return {"passed": bool(grade.get("passed")), "seconds": seconds}


def execute(runs: list[PlannedRun], runner: Runner, output: Path) -> list[dict]:
    """Every run in order, each row appended to `output` as it ends (an interrupted trial keeps what it did)."""
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for run in runs:
        result = runner(run) or {}
        row = {"arm": run.arm, "task": run.task, "category": run.category, "repeat": run.repeat, "resume": run.resume,
               "budget_s": run.budget_s, **{key: result.get(key) for key in (
                   "passed", "claimed_done", "false_done", "seconds", "prompt_tokens", "output_tokens")},
               **{key: result[key] for key in EXTRA_FIELDS if key in result}}
        rows.append(row)
        with output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print the plan and its duration; nothing runs")
    parser.add_argument("--model", default="qwen3.5:9b", help="the same model for every arm")
    parser.add_argument("--label", default="", help="name of the trial's result files")
    parser.add_argument("--engine", default="", help="engine URL (default: from config/settings.yaml)")
    parser.add_argument("--repeat", type=int, default=1, help="runs of every task per arm")
    parser.add_argument("--task", action="append", default=None, help="only these task ids (repeatable)")
    parser.add_argument("--extended", action="store_true", help="add a task of every other kind of work")
    parser.add_argument("--no-resume", dest="resume", action="store_false", help="skip the resume probes")
    parser.add_argument("--budget-scale", type=float, default=1.0, help="multiplies every task's budget")
    parser.add_argument("--report", type=Path, help="summarise an existing results .jsonl; nothing runs")
    parser.add_argument("--allow-busy-gpu", action="store_true", help="run even if other GPU processes exist")
    parser.add_argument("--data-dir", type=Path, help="the engine's data folder, read only: the team's candidate "
                                                      "patches (default: only the end of its runs is graded)")
    args = parser.parse_args(argv)
    if args.report:
        rows = [json.loads(line) for line in args.report.read_text(encoding="utf-8").splitlines() if line.strip()]
        table = summarize(rows)
        print(render_summary(table, decide(table)) + "\n\n" + render_valid_times(valid_times(rows)))
        return 0
    runs = plan(args.repeat, args.task, args.resume, scale=args.budget_scale, extended=args.extended)
    print(render_plan(runs, args.model))
    if args.dry_run:
        return 0
    if not args.label:
        parser.error("--label is required for a real run")
    from coding_bench_env import check_gpu_free, engine_url, environment_facts
    if not check_gpu_free(environment_facts(), args.allow_busy_gpu):          # the protocol: a free GPU
        return 1
    base = args.engine or engine_url()
    output = OUTPUT / f"{args.label}.jsonl"
    rows = execute(runs, BenchRunner(base, args.model, OUTPUT / args.label / "work", OUTPUT / args.label / "runs",
                                     data_dir=args.data_dir), output)
    table = summarize(rows)
    summary = render_summary(table, decide(table)) + "\n\n" + render_valid_times(valid_times(rows))
    output.with_suffix(".md").write_text(f"# PC-7.5 {args.label} ({args.model})\n\n{summary}\n", encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
