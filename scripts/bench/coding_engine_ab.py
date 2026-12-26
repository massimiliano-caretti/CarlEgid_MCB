"""
Which engine and which model for coding (eval/plans/ca0-mtp35b.yaml), in one run with a hard time limit:
  speed   the 9B's weights on CarlEgid's own llama-server, with and without the multi-token-prediction (MTP) head,
          against Ollama;
  model   the 35B mixture of experts on llama-server as the coding model, against the 9B on Ollama.

    python scripts/bench/coding_engine_ab.py --dry-run           the steps, the order, the times; starts nothing
    python scripts/bench/coding_engine_ab.py --run RUN --root DIR --gpu-lock F --staging-lock F [--resume]

Stage 1 (coding_engine_steps.py, at most steps.max_minutes): recorded real steps asked to every arm. The first look: an
arm that does not pass the plan's bar goes no further, and with none left the run ends there.
Stage 2 (coding_engine_tasks.py): whole development tasks, the arm chosen per question against the baseline.

Every measure, a step or a task, is taken on a quiet machine: no chat on the live CarlEgid, nobody else asking Ollama
(live_chat_guard.py), few CPU cores kept busy by other programs and none of them on the GPU (coding_engine_machine.py).
A plan without `steps` has no stage 1: its arms go straight to whole tasks, for one of two other questions:
  settings   the same engine and model with other settings (engines.arms.<name>.sets), each task twice or more
  ceiling    which tasks can be solved at all here, with a cap wide enough: named one by one, no test (once is enough)
A measure they disturb is void: kept in the rows, taken again once, then "not measured", never a failure.

Time: the plan's max_minutes is the wall time of the whole run from the moment it holds both locks, waits included;
nothing that could end after it is started. steps.max_minutes does not count the waits.

Files in --root: state.json, steps.jsonl, tasks.jsonl (one row per try; --resume takes only what is not measured),
bench/ (run_coding_bench.py's own), stages/, campaign.log. The numbers go to the ledger; the model's answers are not
kept. Run it from a clean clone of the commit to measure.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_engine_arms as engine_arms  # noqa: E402
import coding_engine_steps as steps_stage  # noqa: E402
import coding_engine_tasks as tasks_stage  # noqa: E402
import coding_step_measure as measure  # noqa: E402
import coding_step_select as select  # noqa: E402
from coding_engine_machine import CALM_S, MachineWatch  # noqa: E402
from coding_bench_tasks import load_tasks  # noqa: E402
from coding_vs_openhands_plan import OWNER_LIMIT_S  # noqa: E402
from coding_vs_openhands_state import STATE, State, read_state, resume_problem  # noqa: E402
from engine.maintenance.evaluation import ledger, plans  # noqa: E402

PLAN_ID = "ca0-mtp35b"
RERUNS = 1                          # a void measure is taken again once
QUESTIONS = ("speed", "model")
DIRECT_QUESTIONS = ("settings", "ceiling")             # a plan without stage 1
TASK_LIMITS = ("min_tasks", "max_runs_lost", "max_false_done_rise", "min_seconds_gain", "min_runs_gained")
LIMITS = ("min_steps", "max_usable_loss", "min_decode_ratio", "max_step_s_model", "tie", *TASK_LIMITS)


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def plan_problems(plan: dict) -> list[str]:
    found = plans.problems(plan)
    if found:
        return found
    try:
        arms = engine_arms.arms_of(plan)
    except ValueError as exc:
        return [str(exc)]
    questions, rule = plan.get("questions") or {}, plan["tasks"]
    allowed = DIRECT_QUESTIONS if direct(plan) else QUESTIONS
    asked = [arm for item in questions.values() for arm in item["arms"]]
    if not questions or not set(questions) <= set(allowed):
        found.append(f"questions: some of {allowed}")
    if direct(plan) and any(len(item["arms"]) != 1 for item in questions.values()):
        found.append("questions: one arm each without stage 1, which chooses among several")
    if sorted([plan["baseline"], *asked]) != sorted(plan["conditions"]) or list(arms) != plan["conditions"]:
        found.append("conditions: the arms of `engines`, in order: the baseline, and each other arm under one question")
    missing = [name for name in (TASK_LIMITS if direct(plan) else LIMITS) if name not in plan["thresholds"]]
    if missing:
        return [*found, f"thresholds: missing {missing}"]
    if rule["repeats"] < (1 if set(questions) == {"ceiling"} else 2):
        found.append("tasks.repeats: at least 2")
    if len(set(rule["order"])) != len(rule["order"]) or plan["sample"]["n"] != len(rule["order"]):
        found.append("tasks.order: each task once, sample.n of them")
    if len(load_tasks("v2", rule["order"])) != len(rule["order"]):
        found.append("tasks.order: development tasks of bench/suite_v2")
    for count in range(len(questions) + 1 if direct(plan) else 2, len(questions) + 2):
        if not plan["thresholds"]["min_tasks"] <= tasks_stage.sure_tasks(plan, count) <= len(rule["order"]):
            found.append(f"tasks.sure.{count}: between min_tasks and the whole order")
        elif longest_s(plan, count) > limit_s(plan):
            found.append(f"tasks.sure.{count}: the very longest run is {longest_s(plan, count) / 60:.0f} min, over the "
                         f"plan's {limit_s(plan) / 60:g}")
    if limit_s(plan) > OWNER_LIMIT_S:
        found.append("max_minutes: over the owner's limit")
    return found


def direct(plan: dict) -> bool:
    """No stage 1: the arms go straight to whole tasks."""
    return not plan.get("steps")


def limit_s(plan: dict) -> float:
    return plan["max_minutes"] * 60.0


def longest_s(plan: dict, arms: int) -> float:
    """The very longest run with this many arms on whole tasks (which ones does not matter: every cap is the same)."""
    if direct(plan):
        return tasks_stage.longest_s(plan, plan["conditions"][:arms])
    looks = plan["steps"]["passes"] * len(plan["conditions"]) * CALM_S       # stage 1's limit does not count them
    return plan["steps"]["max_minutes"] * 60.0 + looks + tasks_stage.longest_s(plan, plan["conditions"][:arms])


def dry_run(plan: dict, found: list, chosen: list) -> str:
    """What the run would do. Files are looked at, nothing is started and nothing is asked."""
    arms, rule = engine_arms.arms_of(plan), plan.get("steps")
    head = f"plan {plan['id']}: at most {limit_s(plan) / 60:g} min from the locks to the end, waits included"
    if rule is None:
        own = [f"  {name}: {arm.model} on {arm.engine}" + (f"; {', '.join(arm.sets)}" if arm.sets else "")
               for name, arm in arms.items()]
        return "\n".join([head, "no stage 1", *own, *_files_refused(plan), *_task_lines(plan)])
    lines = [head,
             f"stage 1, at most {rule['max_minutes']} min: {len(chosen)} recorded steps (of {len(found)} usable, "
             f"{select.counts(found)['tasks']} tasks) x {len(arms)} arms x {rule['passes']} passes"]
    lines += [f"    {step.id}: prompt {step.call.record['prompt_eval_count']} tokens, wrote {step.call.record['eval_count']}"
              for step in chosen]
    total = 0.0
    for name, arm in arms.items():
        guess = steps_stage.expected_s(arm, chosen, rule["passes"])
        total += guess
        what = arm.engine + (f", draft {arm.draft}" if arm.draft else "") + (f", {' '.join(arm.extra_args)}"
                                                                             if arm.extra_args else "")
        lines.append(f"  {name}: {arm.model} on {what}; about {guess / 60:.1f} min")
    lines.append(f"  about {total / 60:.0f} min in all, no prompt cached; order: "
                 + ", ".join(name for _number, name in steps_stage.passes(list(arms), rule["passes"])))
    problem = steps_stage.choice_problem(plan, chosen) if chosen else "no recorded step found: the traces of steps.sources"
    lines.append(f"  REFUSED: {problem}" if problem else "  the steps are the plan's")
    return "\n".join([*lines, *_files_refused(plan), *_task_lines(plan), "no arm passes stage 1: the run ends there"])


def _files_refused(plan: dict) -> list[str]:
    return [f"  REFUSED: {item}" for item in engine_arms.missing_files(plan)]


def _task_lines(plan: dict) -> list[str]:
    """Stage 2 with each number of arms it can have."""
    lines, first = [], len(plan["questions"]) + 1 if direct(plan) else 2
    names, tasks = [plan["baseline"], *(item["arms"][0] for item in plan["questions"].values())], plan["tasks"]
    for count in range(first, len(names) + 1):
        sure, chosen_arms = tasks_stage.sure_tasks(plan, count), names[:count]
        parts = tasks_stage.schedule(chosen_arms, tasks["order"][:sure], tasks["repeats"], tasks["block"])
        runs = sum(len(item) for _arm, item in parts)
        head = "whole tasks" if direct(plan) else f"stage 2 with {count - 1} arm{'s' if count > 2 else ''} that passed"
        lines.append(f"{head}: {sure} tasks x {tasks['repeats']} "
                     f"repeats x {count} arms = {runs} runs of {tasks['budget_s']} s; the very longest "
                     f"{tasks_stage.longest_s(plan, chosen_arms) / 60:.0f} min, the whole run {longest_s(plan, count) / 60:.0f} min")
        lines += [f"    {arm}: " + ", ".join(f"{task} #{repeat}" for task, repeat in item) for arm, item in parts]
        if sure < len(tasks["order"]):
            lines.append(f"    then, only while the limit allows: {', '.join(tasks['order'][sure:])}")
    return lines


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

class NotCalm(RuntimeError):
    """Other programs kept the machine busy for machine.wait_s: the run stops, holding no lock, to be resumed."""


class Lab:
    """The rows on disk, the quiet machine around every measure, and the time."""

    def __init__(self, plan: dict, root: Path, run: str, guard, watch, log, used_s: float = 0.0, clock=time.monotonic):
        self.plan, self.root, self.run, self.guard, self.watch, self.log = plan, Path(root), run, guard, watch, log
        self.clock, self.began, self.before = clock, clock(), used_s
        self._rows = {stage: self._read(stage) for stage in ("steps", "tasks")}

    def _read(self, stage: str) -> list[dict]:
        path = self.root / f"{stage}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
            if path.is_file() else []

    def rows(self, stage: str) -> list[dict]:
        return self._rows[stage]

    def write(self, stage: str, row: dict) -> dict:
        self._rows[stage].append(row)
        with (self.root / f"{stage}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def used_s(self) -> float:
        return self.before + self.clock() - self.began

    def total_left(self) -> float:
        return limit_s(self.plan) - self.used_s()

    def stage_left(self) -> float:
        """Stage 1's seconds left: what its measures took, the waits aside; never more than the run's own."""
        spent = sum(float(row.get("used_s") or 0) for row in self.rows("steps"))
        return min(self.plan["steps"]["max_minutes"] * 60.0 - spent, self.total_left())

    def quiet(self) -> None:
        """Waits for the chats, the other programs in Ollama and a calm machine."""
        self.guard.wait_idle()
        if self.total_left() > 0 and not self.watch.wait_calm(self.plan["machine"]["wait_s"]):
            raise NotCalm(f"the machine was busy for {self.plan['machine']['wait_s'] / 60:g} minutes")

    async def measure(self, stage: str, key: dict, work, call_s: float) -> dict:
        """One piece of stage 1. `work(limits)` gives the row's numbers; an engine's error is a "failed" row."""
        for attempt in range(RERUNS + 1):
            if self.stage_left() > 0:
                await asyncio.to_thread(self.quiet)
            if self.stage_left() <= 0:
                return self.write(stage, {**key, "attempt": attempt, "status": "out of time", "used_s": 0})
            started, left = self.clock(), self.stage_left()
            limits = measure.Limits(call_s=call_s, left=lambda: left - (self.clock() - started),
                                    disturbed=lambda: self.guard.run_disturbed)
            self.guard.run_started()
            self.watch.begin()
            try:
                row = {"status": "measured", **await work(limits)}
            except measure.Disturbed:
                row = {"status": "void"}
            except measure.OutOfTime:
                row = {"status": "out of time"}
            except Exception as exc:  # noqa: BLE001 - an engine that refuses or dies is this arm's result, not the run's end
                row = {"status": "failed", "why": f"{type(exc).__name__}: {exc}"[:300]}
            finally:
                why, state = self._after()
            row = self._judged(row, why, state)
            self.write(stage, {**key, "attempt": attempt, **row, "used_s": round(self.clock() - started, 2)})
            self.log(f"{key['arm']} {key['id']}: {row['status']} {row.get('why', '')}".rstrip())
            if row["status"] != "void":
                break
        return self.rows(stage)[-1]

    def measure_task(self, key: dict, work, longest: float) -> dict:
        """One run of a whole task. `work(attempt)` gives the row's numbers."""
        for attempt in range(RERUNS + 1):
            self.quiet()
            if self.total_left() < longest:                  # an earlier try, or the wait, used it up
                break
            self.guard.run_started()
            self.watch.begin()
            try:
                row = {"status": "measured", **work(attempt)}
            finally:
                why, state = self._after()
            row = self._judged(row, why, state)
            self.write("tasks", {**key, "attempt": attempt, **row, "other_cores": self.watch.cores})
            self.log(f"{key['arm']} {key['task']} #{key['repeat']}: {row['status']} {row.get('why', '')} "
                     f"passed {row.get('passed')} in {row.get('seconds')} s; {self.total_left() / 60:.0f} min left")
            if row["status"] != "void":
                break
        return self.rows("tasks")[-1] if self.rows("tasks") else {}

    def _after(self) -> tuple[str, dict]:
        return self.watch.end(), self.guard.run_ended()

    @staticmethod
    def _judged(row: dict, why: str, state: dict) -> dict:
        """A disturbed measure is void, whatever it says; one that ran out of the run's time stays so."""
        if state.get("contended"):
            why = "; ".join(item for item in ("a chat or another program used the model", why) if item)
        return {**row, "status": "void", "why": why} if why and row["status"] != "out of time" else row


def result(plan: dict, lab: Lab, went_on: dict[str, str], stopped: str) -> dict:
    numbers = {} if direct(plan) else steps_stage.analyse(plan, lab.rows("steps"))
    passed = {} if direct(plan) else steps_stage.bar(plan, numbers)
    return {"steps": numbers, "bar": passed, "went_on": went_on, "stopped": stopped,
            "verdicts": {question: tasks_stage.verdict(plan, lab.rows("tasks"), question, arm)
                         for question, arm in went_on.items()},
            "void": sum(row["status"] == "void" for stage in ("steps", "tasks") for row in lab.rows(stage)),
            "used_min": round(lab.used_s() / 60, 1)}


async def run_stages(plan: dict, arms: dict, chosen: list, lab: Lab, rig, stage, state) -> dict:
    """Both stages; the result, whatever ended them."""
    if direct(plan):
        went_on = {question: item["arms"][0] for question, item in plan["questions"].items()}
        return await whole_tasks(plan, arms, lab, stage, state, went_on)
    state.update(phase="stage 1")
    stopped = await steps_stage.StepStage(plan, arms, chosen, rig, lab).run()
    numbers = steps_stage.analyse(plan, lab.rows("steps"))
    passed = steps_stage.bar(plan, numbers)
    lab.log("stage 1:\n" + steps_stage.format_numbers(numbers, passed))
    went_on = steps_stage.winners(plan, numbers, passed)
    if not went_on:
        return result(plan, lab, {}, stopped or "no arm passed stage 1")
    return await whole_tasks(plan, arms, lab, stage, state, went_on)


async def whole_tasks(plan: dict, arms: dict, lab: Lab, stage, state, went_on: dict[str, str]) -> dict:
    state.update(phase="stage 2", went_on=went_on, used_s=round(lab.used_s()))
    names = [plan["baseline"], *went_on.values()]
    stopped = await asyncio.to_thread(tasks_stage.TaskStage(plan, arms, names, stage, lab).run)
    return result(plan, lab, went_on, stopped)


def format_result(found: dict) -> str:
    lines = [f"{found['used_min']} min used, {found['void']} void measures" + ("; stage 1:" if found["steps"] else "")]
    lines += [steps_stage.format_numbers(found["steps"], found["bar"])] if found["steps"] else []
    lines += ["stage 2:", *(tasks_stage.format_verdict(question, item) for question, item in found["verdicts"].items())] \
        if found["verdicts"] else ["stage 2: not run"]
    return "\n".join([*lines, *([f"ended early: {found['stopped']}"] if found["stopped"] else [])])


def start_problem(args, plan: dict, commit: str, before: dict) -> str:
    """'' when the run may start: its folder, the commit, the plan, the model files and Ollama's model."""
    from coding_vs_openhands import ollama_digest

    if args.resume:
        problem = resume_problem(before, plan["id"], args.run, commit)
        if not problem and before.get("plan_digest") != plans.digest(plan):
            problem = "the plan changed since that run started"
    else:
        problem = "the folder holds a run already: --resume, or another --root" if before else ""
        if not problem and (not commit or commit.endswith("-dirty")):
            problem = f"commit {commit or 'unknown'}: run from a clean clone"
    if problem:
        return problem
    if missing := engine_arms.missing_files(plan):
        return "; ".join(missing)
    model = plan["frozen"]["model"]
    found = ollama_digest(model)
    return "" if found == plan["frozen"]["digests"]["model"] else f"{model} is not the plan's (digest {found!r})"


def campaign(args, plan: dict, chosen: list, log) -> int:                            # pragma: no cover - needs the GPU
    from coding_engine_live import StagingTasks, StepRig
    from coding_vs_openhands import OLLAMA_URL
    from live_chat_guard import DAYTIME_POLL_S, QUIET_S, STAGING_PORTS, bench_guard

    commit, before = ledger.commit(), read_state(args.root)
    problem = start_problem(args, plan, commit, before)
    if problem:
        log(f"refused: {problem}")
        return 2
    state = State(args.root / STATE, plan=plan["id"], plan_digest=plans.digest(plan), run=args.run, commit=commit)
    # its staging engine is named, so a chat of the owner stops the staging turn at once (the bench's own guard is off)
    guard = bench_guard(f"http://127.0.0.1:{STAGING_PORTS[0]}", ollama=OLLAMA_URL, quiet_s=QUIET_S, poll_s=DAYTIME_POLL_S,
                        own_ports=STAGING_PORTS)
    machine = plan["machine"]
    lab = Lab(plan, args.root, args.run, guard, MachineWatch(machine["max_other_cores"], machine["max_other_gpu_mb"],
                                                             log=log), log, used_s=float(before.get("used_s") or 0))
    arms, stage = engine_arms.arms_of(plan), StagingTasks(plan, args.root, log)
    try:
        found = asyncio.run(run_stages(plan, arms, chosen, lab, StepRig(plan, args.root, log), stage, state))
    except NotCalm as exc:
        log(f"stopped: {exc}; nothing recorded, --resume goes on from here")
        return 3
    finally:
        stage.stop()
        guard.close()
        state.update(used_s=round(lab.used_s()))
    log(format_result(found))
    summary = {**found, "guard": guard.summary()}
    ledger.record(plan["id"], args.run, {**summary, "rows": {name: lab.rows(name) for name in ("steps", "tasks")}},
                  summary, {plan["frozen"]["model"]: plan["frozen"]["digests"]["model"],
                            **{name: item["id"] for name, item in plan["engines"]["files"].items()}})
    state.update(phase="recorded")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plan", default=PLAN_ID)
    parser.add_argument("--dry-run", action="store_true", help="the steps, the order and the times; starts nothing")
    parser.add_argument("--run", default="", help="the run id (a plain name)")
    parser.add_argument("--root", type=Path, help="working folder of the run (outside every data folder)")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock (taken first)")
    parser.add_argument("--staging-lock", default="", help="the staging lock (taken second)")
    parser.add_argument("--resume", action="store_true", help="continue the stopped run --run in --root")
    args = parser.parse_args(argv)
    plan = plans.load(args.plan)
    problems = plan_problems(plan)
    if problems:
        print(f"the plan has problems: {problems}", file=sys.stderr)
        return 2
    found, chosen = ([], []) if direct(plan) else steps_stage.chosen_steps(plan)
    if args.dry_run:
        print(dry_run(plan, found, chosen))
        return 0
    if not (args.run and args.root and args.gpu_lock and args.staging_lock):
        parser.error("--run, --root, --gpu-lock and --staging-lock are needed to run (or --dry-run)")
    problem = "" if direct(plan) else steps_stage.choice_problem(plan, chosen)
    if problem:
        print(f"refused: {problem}", file=sys.stderr)
        return 2
    args.root = args.root.expanduser().resolve()          # pragma: no cover - from here on the GPU
    args.root.mkdir(parents=True, exist_ok=True)

    def log(text: str) -> None:
        line = f"{time.strftime('%F %T')} {text}"
        print(line, flush=True)
        with (args.root / "campaign.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    from coding_staging_ab import lock
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))
    held = []
    try:
        for path in (args.gpu_lock, args.staging_lock):
            log(f"waiting for {path}")
            held.append(lock(Path(path).expanduser(), log))
        return campaign(args, plan, chosen, log)
    finally:
        for handle in held[::-1]:
            handle.close()
        log("done")


if __name__ == "__main__":
    sys.exit(main())
