"""
Step replay: a coding setting measured on the recorded STEPS where it acts, not on whole tasks (docs/BENCH_OPENHANDS.md,
"Replaying recorded steps"). A step's request is rebuilt from the dev nights' traces exactly as the engine sent it
(off) and as it would send it with the setting on, both are asked to the same local model, in balanced order, and the
answers are measured. No tool call of the model is ever run; nothing is written outside --root and data/results.

    python scripts/bench/coding_step_replay.py --dry-run                 the steps, the choice, the time; starts nothing
    python scripts/bench/coding_step_replay.py --power                   the power of the plan (simulated, minutes of CPU)
    python scripts/bench/coding_step_replay.py --run RUN --root DIR --gpu-lock F [--resume]

The plan (eval/plans/<id>.yaml) holds under `replay`: the trace folders, the seed, per setting its steps per task, draws,
minutes, confidence and the digest of its choice (a run whose choice differs does not start), and the settings it does
not run, with the reason.

Time. replay.max_minutes is the GPU time of the whole run, model load included; each setting stops at its own share, and
what the first leaves goes to the next. The limit is hard: a call still open at the end is closed and its step is not
measured. Waiting for the owner's chats uses no GPU and is not counted; a step they disturbed counts, is asked again
once, and disturbed again is not measured.

Files in --root: state.json, steps.jsonl (one row per step tried: --resume asks again only the steps not measured),
campaign.log. The numbers go to the ledger (data/results); the model's answers are not kept.

Split by size: coding_step_traces.py (the traces), _select.py (the steps), _arms.py (the two requests), _measure.py
(asking and measuring), _analysis.py (intervals, verdicts, power). Offline looks: coding_step_losses.py.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_step_analysis as analysis  # noqa: E402
import coding_step_arms as arms  # noqa: E402
import coding_step_measure as measure  # noqa: E402
import coding_step_select as select  # noqa: E402
from coding_step_traces import load_turns, project_at  # noqa: E402
from coding_vs_openhands_state import STATE, State, read_state, resume_problem  # noqa: E402
from engine.maintenance.evaluation import ledger, plans  # noqa: E402

PLAN_ID = "ca0-step-replay"
OLLAMA_URL = "http://127.0.0.1:11434"
ROWS = "steps.jsonl"
FINAL = ("measured", "not eligible")          # a resumed run does not ask these again
LOAD_LIMIT_S = 240.0
PREFILL_S = 5.0                               # one arm's prompt read again after the editing tip (dry-run estimate)


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def plan_problems(plan: dict) -> list[str]:
    found = plans.problems(plan)
    if found:
        return found
    replay = plan.get("replay") or {}
    settings = replay.get("settings") or {}
    if not settings or not set(settings) <= set(analysis.MAIN):
        return [f"replay.settings: some of {sorted(analysis.MAIN)}"]
    if set(settings) & set(replay.get("not_run") or {}):
        found.append("replay.not_run names a setting that is run")
    if sum(1 - item["confidence"] for item in settings.values()) > 1 - plan["analysis"]["confidence"] + 1e-9:
        found.append("the settings' error rates add up to more than the plan's (Bonferroni)")
    if replay["load_minutes"] + sum(item["minutes"] for item in settings.values()) > replay["max_minutes"]:
        found.append("the settings' minutes and the load pass replay.max_minutes")
    for name, item in settings.items():
        least = analysis.least_tasks(item["confidence"])
        if plan["thresholds"].get(f"min_tasks_{name}", 0) < least:
            found.append(f"thresholds.min_tasks_{name}: at least {least} at confidence {item['confidence']}")
    return found


def chosen_steps(plan: dict, turns=None) -> tuple[dict[str, list], dict[str, list]]:
    """(every usable step per setting, the chosen ones per setting that is run)."""
    replay = plan["replay"]
    model, num_ctx = plan["frozen"]["model"], replay["num_ctx"]
    turns = load_turns(replay["sources"]) if turns is None else turns
    found = select.eligible(turns, model, num_ctx)
    chosen = {}
    for name, item in replay["settings"].items():
        usable = [step for step in found[name] if step.resent >= item.get("min_resent", 0)]
        chosen[name] = select.choose(usable, item["per_task"], replay["seed"])
    return found, chosen


def choice_problem(plan: dict, chosen: dict[str, list]) -> str:
    """'' when the traces give the very steps the plan was written on."""
    for name, item in plan["replay"]["settings"].items():
        if select.digest(chosen[name]) != item["digest"]:
            return (f"{name}: the chosen steps are not the plan's (digest {select.digest(chosen[name])}, plan "
                    f"{item['digest']}): a trace or a rule changed, write a new plan")
    return ""


def expected_minutes(name: str, item: dict, steps: list) -> float:
    """From the recorded times of the same steps (a guess, not a limit: the limit is item.minutes)."""
    if name == "D":
        return sum(2 * PREFILL_S + 2 * item["draws"] * step.call.gen_s for step in steps) / 60
    retries = [step.turn.calls[step.call.index + 1].record["wall_s"] for step in steps
               if len(step.turn.calls) > step.call.index + 1]
    stop = statistics.mean(step.call.record["wall_s"] for step in steps) if steps else 0
    retry = statistics.mean(retries) if retries else 0
    return len(steps) * (1.8 * stop + (2 * item["draws"] + 1) * retry) / 60


def dry_run(plan: dict, found: dict, chosen: dict) -> str:
    replay = plan["replay"]
    lines = [f"plan {plan['id']}: at most {replay['max_minutes']} min of GPU (hard), load {replay['load_minutes']} min"]
    for name, setting in select.SETTINGS.items():
        have = select.counts(found[name])
        text = f"  {name} {setting}: {have['steps']} usable steps, {have['tasks']} tasks, {have['nights']} nights"
        item = replay["settings"].get(name)
        if item is None:
            lines.append(f"{text}; NOT RUN: {' '.join(str(replay['not_run'][name]).split())}")
            continue
        picked = select.counts(chosen[name])
        lines.append(f"{text}; replayed: {picked['steps']} steps of {picked['tasks']} tasks x 2 arms x {item['draws']} "
                     f"draws, at most {item['minutes']} min (expected {expected_minutes(name, item, chosen[name]):.0f}), "
                     f"interval at {item['confidence']}, choice {select.digest(chosen[name])}")
    problem = choice_problem(plan, chosen)
    return "\n".join(lines + [f"  REFUSED: {problem}" if problem else "  the choice is the plan's"])


def recorded_d(plan: dict, found: dict) -> dict[str, list[tuple[int, int]]]:
    least = plan["replay"]["settings"]["D"].get("min_resent", 0)
    rows: dict[str, list[tuple[int, int]]] = {}
    for step in found["D"]:
        if step.resent >= least:
            rows.setdefault(step.task, []).append((step.call.record["eval_count"], step.resent))
    return rows


def recorded_t(found: dict, chosen: dict) -> dict[str, tuple[int, int, int]]:
    """{task: (stops replayed, retries recorded, of them with a first call that does not act)}."""
    rows = {}
    for task, stops in select.counts(chosen["T"])["per_task"].items():
        after = [step.turn.calls[step.call.index + 1] for step in found["T"]
                 if step.task == task and len(step.turn.calls) > step.call.index + 1]
        rows[task] = (stops, len(after), sum(not call.calls or call.calls[0]["name"] in arms.READS for call in after))
    return rows


def power(plan: dict, found: dict, chosen: dict, runs: int = 300) -> str:
    """The chance of a `proved` interval for effects of several sizes, on the assumptions of replay.power."""
    given, lines = plan["replay"]["power"], []
    settings = plan["replay"]["settings"]
    if "D" in settings:
        rows, item = recorded_d(plan, found), settings["D"]
        for noise in given["D"]["noise"]:
            got = {part: analysis.power_d(rows, per_task=item["per_task"], draws=item["draws"], followed=part,
                                          noise=noise, failed=given["D"]["failed"], confidence=item["confidence"],
                                          failed_tokens=plan["thresholds"]["failed_edit_tokens"], runs=runs)
                   for part in given["D"]["followed"]}
            lines.append(f"  D noise {noise}: " + ", ".join(f"{part:.0%} followed {value:.2f}"
                                                            for part, value in got.items()))
    if "T" in settings:
        rows, item = recorded_t(found, chosen), settings["T"]
        for again in given["T"]["stops_again"]:
            got = {part: analysis.power_t(rows, draws=item["draws"], avoided=part, stops_again=again,
                                          tries=item["tries"], confidence=item["confidence"], runs=runs * 10,
                                          min_tasks=plan["thresholds"]["min_tasks_T"]) for part in given["T"]["avoided"]}
            lines.append(f"  T stops again {again}: " + ", ".join(f"{part:.0%} avoided {value:.2f}"
                                                                  for part, value in got.items()))
    return "\n".join(["power (the chance that the interval lies wholly on the good side):", *lines])


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def read_rows(root: Path) -> list[dict]:
    path = Path(root) / ROWS
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def latest(rows: list[dict]) -> dict[str, dict]:
    """The last row of each step (a step asked again replaces its earlier try)."""
    return {row["id"]: row for row in rows if row.get("id")}


def arm_order(number: int, draws: int) -> list[str]:
    """D: one arm's draws together (the second reads its prompt from the cache), the first arm alternating."""
    first, second = ("off", "on") if number % 2 == 0 else ("on", "off")
    return [first] * draws + [second] * draws


def alternating(number: int, draws: int) -> list[str]:
    """T: off on on off off on ..., or the other way round (both arms extend the same cached prompt)."""
    pair = ("off", "on") if number % 2 == 0 else ("on", "off")
    return [arm for draw in range(draws) for arm in (pair if draw % 2 == 0 else pair[::-1])]


async def replay_step(client, plan: dict, step, number: int, limits: measure.Limits) -> dict:
    """{status, arms: {off: [draws], on: [draws]}} of one step."""
    name, call = step.setting, step.call
    item, model = plan["replay"]["settings"][name], plan["frozen"]["model"]
    files = project_at(step.turn, call.index)
    found: dict[str, list[dict]] = {"off": [], "on": []}
    if name == "D":
        requests = {"off": call.messages, "on": arms.diet_messages(call.messages, model)}
        order = arm_order(number, item["draws"])
        for arm in order:
            answer = await measure.ask(client, model, requests[arm], call.tools, call.record.get("think"), call.options,
                                       limits)
            found[arm].append(measure.edit_draw(answer, files, step.task))
        return {"status": "measured", "first": order[0], "arms": found}
    budget = plan["replay"]["thinking_budget_tokens"]
    thinking, tries = await measure.stopped_thinking(client, model, call, limits, budget, item["tries"])
    if not thinking:
        return {"status": "not eligible", "tries": tries, "arms": {}}
    order = alternating(number, item["draws"])
    for arm in order:
        follow = len(found[arm]) < item["followed"]
        found[arm].append(await measure.retry_draw(client, model, call, step.task, thinking, arm == "on", files, limits,
                                                   budget, follow))
    return {"status": "measured", "first": order[0], "tries": tries, "arms": found}


class Runner:
    """The steps one after the other, under the guard and the time limits. `clock`: monotonic seconds."""

    def __init__(self, plan: dict, chosen: dict, client, guard, root: Path, log, clock=time.monotonic, reruns: int = 1):
        self.plan, self.chosen, self.client, self.guard = plan, chosen, client, guard
        self.root, self.log, self.clock, self.reruns = Path(root), log, clock, reruns
        self.rows = read_rows(root)
        self.used = sum(float(row.get("used_s") or 0) for row in self.rows)

    def write(self, row: dict) -> None:
        self.rows.append(row)
        self.used += float(row.get("used_s") or 0)
        with (self.root / ROWS).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    async def timed(self, work, call_s: float, end_s: float) -> dict:
        """One piece of work on a quiet GPU; its GPU time is counted whatever happened. {status, used_s, ...}."""
        waited = await asyncio.to_thread(self.guard.wait_idle)
        started = self.clock()
        limits = measure.Limits(call_s=call_s, left=lambda: end_s - self.used - (self.clock() - started),
                                disturbed=lambda: self.guard.run_disturbed)
        self.guard.run_started()
        try:
            row = await work(limits)
        except measure.Disturbed:
            row = {"status": "disturbed", "arms": {}}
        except measure.OutOfTime:
            row = {"status": "out of time", "arms": {}}
        finally:
            used = self.clock() - started
            state = await asyncio.to_thread(self.guard.run_ended)
        if state.get("contended"):
            row = {**row, "status": "disturbed"}
        return {**row, "used_s": round(used, 2), "waited_s": waited}

    async def load(self) -> None:
        replay = self.plan["replay"]
        options = {"num_ctx": replay["num_ctx"], "num_predict": 1}
        ask = [{"role": "user", "content": "ok"}]

        async def work(limits):
            answer = await measure.ask(self.client, self.plan["frozen"]["model"], ask, [], False, options, limits)
            return {"status": answer.done}
        row = await self.timed(work, LOAD_LIMIT_S, replay["max_minutes"] * 60.0)
        self.write({"id": "", "setting": "load", **row})
        self.log(f"model loaded in {row['used_s']:.0f} s ({row['status']})")

    async def run(self) -> str:
        """'' = every step had its turn; else why it stopped."""
        await self.load()
        replay, stopped = self.plan["replay"], []
        for name, item in replay["settings"].items():
            end = min(replay["max_minutes"] * 60.0, self.share_end(name))
            steps = self.chosen[name]
            for number, step in enumerate(steps):
                if latest(self.rows).get(step.id, {}).get("status") in FINAL:
                    continue
                if self.used >= end:
                    stopped.append(f"{name}: {len(steps) - number} steps left at its time limit")
                    break
                await self.step(step, number, item, end)
        return "; ".join(stopped)

    def share_end(self, name: str) -> float:
        """The run's used seconds at which `name` must end: the load and every share up to its own."""
        replay, total = self.plan["replay"], self.plan["replay"]["load_minutes"]
        for other, item in replay["settings"].items():
            total += item["minutes"]
            if other == name:
                break
        return total * 60.0

    async def step(self, step, number: int, item: dict, end: float) -> None:
        for attempt in range(self.reruns + 1):
            row = await self.timed(lambda limits: replay_step(self.client, self.plan, step, number, limits),
                                   item["call_s"], end)
            self.write({"id": step.id, "setting": step.setting, "task": step.task, "night": step.turn.night,
                        "attempt": attempt, **row})
            self.log(f"{step.id}: {row['status']} in {row['used_s']:.0f} s ({self.used / 60:.1f} min used)")
            if row["status"] != "disturbed" or self.used >= end:
                return


def result(plan: dict, rows: list[dict]) -> dict:
    """Every setting's numbers and verdict, from the last row of each step."""
    units = list(latest(rows).values())
    settings = plan["replay"]["settings"]
    found = {name: analysis.analyse(name, units, plan["thresholds"], item["confidence"])
             for name, item in settings.items()}
    return {"settings": found, "used_min": round(sum(float(row.get("used_s") or 0) for row in rows) / 60, 1),
            "status": {name: dict(Counter(row["status"] for row in units if row["setting"] == name)) for name in settings},
            "not_run": plan["replay"].get("not_run") or {}}


def format_result(found: dict) -> str:
    lines = [f"{found['used_min']} min of GPU used"]
    for name, item in found["settings"].items():
        lines.append(f"{name} {select.SETTINGS[name]}: {item['verdict'].upper()} ({item['units']} steps measured, "
                     f"{found['status'][name]})")
        for key, value in item["numbers"].items():
            ci = value["ci"]
            shown = "not measured" if value["estimate"] is None else (
                f"{value['estimate']:+.3f} [{ci[0]:+.3f}, {ci[1]:+.3f}]" if ci else f"{value['estimate']:+.3f} [no interval]")
            lines.append(f"    {key}: {shown} over {value['n']} tasks (on against off, at {item['confidence']})")
    return "\n".join(lines + [f"{name} {select.SETTINGS[name]}: not run" for name in found["not_run"]])


async def campaign(args, plan: dict, chosen: dict, log) -> int:                     # pragma: no cover - needs the GPU
    from coding_vs_openhands import ollama_digest
    from engine.llm.backends.ollama_client import OllamaClient
    from live_chat_guard import DAYTIME_POLL_S, DISTURBED_RERUNS, QUIET_S, STAGING_PORTS, bench_guard

    commit, model = ledger.commit(), plan["frozen"]["model"]
    before = read_state(args.root)
    if args.resume:
        problem = resume_problem(before, plan["id"], args.run, commit)
        if not problem and before.get("plan_digest") != plans.digest(plan):
            problem = "the plan changed since that run started"
    else:
        problem = "the folder holds a run already: --resume, or another --root" if before else ""
        if not problem and (not commit or commit.endswith("-dirty")):
            problem = f"commit {commit or 'unknown'}: run from a clean clone"
    if not problem and ollama_digest(model) != plan["frozen"]["digests"]["model"]:
        problem = f"{model} is not the plan's (digest {ollama_digest(model)!r})"
    if problem:
        log(f"refused: {problem}")
        return 2
    state = State(args.root / STATE, plan=plan["id"], plan_digest=plans.digest(plan), run=args.run, commit=commit)
    state.update(phase="running")
    guard = bench_guard("", ollama=OLLAMA_URL, quiet_s=QUIET_S, poll_s=DAYTIME_POLL_S, own_ports=STAGING_PORTS)
    client = OllamaClient(OLLAMA_URL, timeout_s=LOAD_LIMIT_S, keep_alive="10m")
    runner = Runner(plan, chosen, client, guard, args.root, log, reruns=DISTURBED_RERUNS)
    try:
        stopped = await runner.run()
    finally:
        guard.close()
        await client.aclose()
    found = result(plan, runner.rows)
    log(format_result(found))
    summary = {**found, "stopped": stopped, "guard": guard.summary()}
    ledger.record(plan["id"], args.run, {**summary, "rows": runner.rows}, summary,
                  {model: plan["frozen"]["digests"]["model"]})
    state.update(phase="recorded")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plan", default=PLAN_ID)
    parser.add_argument("--dry-run", action="store_true", help="the steps, the choice and the time; starts nothing")
    parser.add_argument("--power", action="store_true", help="simulate the plan's power; starts nothing")
    parser.add_argument("--run", default="", help="the run id (a plain name)")
    parser.add_argument("--root", type=Path, help="working folder of the run (outside every data folder)")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock, held for the whole run")
    parser.add_argument("--resume", action="store_true", help="continue the stopped run --run in --root")
    args = parser.parse_args(argv)
    plan = plans.load(args.plan)
    problems = plan_problems(plan)
    if problems:
        print(f"the plan has problems: {problems}", file=sys.stderr)
        return 2
    found, chosen = chosen_steps(plan)
    if args.dry_run or args.power:
        print(dry_run(plan, found, chosen) if args.dry_run else power(plan, found, chosen))
        return 0
    if not (args.run and args.root and args.gpu_lock):
        parser.error("--run, --root and --gpu-lock are needed to run (or --dry-run, --power)")
    problem = choice_problem(plan, chosen)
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
    log(f"waiting for {args.gpu_lock}")
    held = lock(Path(args.gpu_lock), log)
    try:
        return asyncio.run(campaign(args, plan, chosen, log))
    finally:
        held.close()
        log("done")


if __name__ == "__main__":
    sys.exit(main())
