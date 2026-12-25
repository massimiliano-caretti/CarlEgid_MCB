"""
PC-1.3 (eval/plans/ca0-reduced.yaml, CA-0 reduced): CarlEgid against OpenHands Agent Canvas 1.46.0 on the coding
suite v2, the same model (qwen3.5:9b, the same Ollama), the same GPU, the same time budget per task, one run each.

    python scripts/bench/coding_vs_openhands.py --run RUN --root DIR --key-file KEY [--gpu-lock F] [--staging-lock F]
    python scripts/bench/coding_vs_openhands.py --plan ca0-1h --run RUN ...   (about one hour: 4 tasks, 420 s each)
    python scripts/bench/coding_vs_openhands.py --smoke TASK --budget-s 240 --root DIR --key-file KEY ...

Run it from a clean clone of the commit to measure (the ledger records that clone's commit, and the staging engine and
the bench run from it while the working checkout may change). What a run does, in order:
  1. takes the GPU lock, then the staging lock (flock, blocking), and waits while a chat is in progress on the live
     CarlEgid (a GET);
  2. checks the frozen facts of the plan: the model's digest in Ollama and the OpenHands image id;
  3. starts a staging copy of CarlEgid from this checkout (scripts/dev/staging.py: ports 8783-8785, an empty data
     folder, the plan's settings), the proxy (scripts/bench/ollama_openai_proxy.py) on Docker's bridge gateway and
     the OpenHands container (published on 127.0.0.1 only);
  4. runs the tasks block by block up to each look of the plan's stopping rule, in the plan's order; the arm that goes
     first alternates per block. CarlEgid: one run_coding_bench.py invocation against the staging engine. OpenHands:
     scripts/bench/openhands_runs.py, then its working copies graded by run_coding_bench.py --compare-tool (the same
     hidden checks);
  5. after each block: McNemar on the tasks done, at the look confidence; stops when the interval excludes 0;
  6. records the result (eval/results/ca0-reduced/<run>.json of this checkout, data/results/... with every row) and
     stops the container, the proxy and the staging copy (also on SIGTERM).
DIR/state.json says where it is (phase, block, tasks done, the last look); DIR/campaign.log is the full log.
--resume (with the same --run and --root) continues a stopped run: same plan, same clean commit, not yet recorded; the
rows already measured stay and each arm runs only the tasks it has no counted row for (coding_vs_openhands_state.py).
--smoke runs one task on both arms with its own budget and records nothing in the ledger.
The arms are the plan's conditions: carlegid and openhands (ca0-*), or with carlegid_lean, the lean coding mode
(G2.1, docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md) on the same staging copy, asked per turn (--coding-lean-mode on; the full arm
then sends off): eval/plans/ca0-lean3.yaml. Without an openhands arm no proxy or container is started and the image is
not checked. The analysis compares the first condition that is not the baseline with the baseline (the stopping rule's
interval); every other pair is described beside it.
frozen.carlegid_sets (a list of "dotted.key=VALUE", VALUE in YAML) are written into the staging copy's configuration
beside the bench's own (eval/plans/ca0-rematch.yaml: the OFF coding settings under trial as CarlEgid's arm).
--dry-run prints the plan's blocks, the cap per task, the context and the longest the run can take, and starts nothing.
A plan's `suite` names the tasks' suite: v2 (the default) or unseen, the frozen held-out set (eval/plans/code-unseen16.yaml,
bench/heldout/code_unseen16: never opened while tuning, reported apart), or unseen_tw8, the frozen held-out test-writing
set (eval/plans/code-unseen-tw8.yaml, bench/heldout/code_unseen_tw8, the same rules).
Several CarlEgid arms in one run: frozen.carlegid_arms gives each condition carlegid_<name> its own settings on top of
frozen.carlegid_sets; the staging copy is started again with an arm's settings before its block (eval/plans/ca0-ablations.yaml;
coding_vs_openhands_plan.py). stopping.blocks (optional) alternates the arms per block where the plan has no look.
Fold-over designs: a plan's `design` gives each block its own tasks and its own two arms, so that several settings are
measured in one run (coding_vs_openhands_design.py; the effects and the verdicts: coding_vs_openhands_effects.py;
eval/plans/ca0-four.yaml). It runs whole or resumed: --max-tasks, --smoke, --reuse and --live are refused.
stopping.max_minutes (optional): the plan's own limit instead of the owner's 5 h; a longer plan is refused and a step
that could end after it is not started (its tasks: not measured).
Reused arms: reuse_arms (plan) or --reuse ARM=RECORD take an arm's rows from a recorded run instead of running it, only
when every frozen identity matches (coding_vs_openhands_reuse.py; refused naming each differing field); recorded with
its source and "not paired in time". --live ARM runs a plan-reused arm.

Fairness (docs/BENCH_OPENHANDS.md): both arms are graded on the working copy as it was at the cap (cap_snapshot.py:
what an arm writes after it is put back and listed, writes_after_cap); with frozen.num_ctx both start from that
context (CarlEgid: the staging engine's context choice for the model; OpenHands: the proxy's --num-ctx) and each
grows it only when a prompt does not fit; every call's num_ctx, prompt-reading and decoding seconds are recorded for
both (CarlEgid: its turn traces; OpenHands: the proxy's log), and the proxy keeps OpenHands' trajectory (bounded
request / answer bodies, DIR/proxy_bodies.jsonl).

Daytime (docs/BENCH_OPENHANDS.md): the live CarlEgid and other programs share this Ollama and GPU, so every task of
every arm runs under the same guard (scripts/bench/live_chat_guard.py): before it, a wait while the live CarlEgid has
a chat running or another program has a request in Ollama, then QUIET_S with nothing (the wait is logged, never part
of the task's budget); while it runs, a GET and a read of the process table every DAYTIME_POLL_S. A task they overlap
is disturbed: kept in the raw rows, run again once, and disturbed again it is "not measured", never a failure.
CarlEgid's arms: run_coding_bench.py's own guard (the processes serving the staging engine's port are the arm's own);
OpenHands: openhands_runs.run_tasks with this process's guard (the proxy is its child, so its own). The totals read
resolved / measured, with the tasks not measured beside them.
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import bench_claims  # noqa: E402
import coding_staging_ab as staging  # noqa: E402
import openhands_runs as oh  # noqa: E402
from coding_bench_tasks import load_tasks  # noqa: E402
from engine.llm.residency.ollama_clients import foreign_requests  # noqa: E402
from bench_identity import hardware_fingerprint  # noqa: E402
from engine.maintenance.evaluation import ledger, plans  # noqa: E402
from coding_vs_openhands_rows import (  # noqa: E402,F401 - split by size; the names stay importable from here
    ARMS, ROW_KEYS, compare, descriptive, format_totals, merged_rows, openhands_meta, other_pairs, per_task,
    proxy_calls, rows_of, slow_decode, thresholds_met, totals)
from coding_vs_openhands_state import State, read_state, resume_problem, used_s  # noqa: E402,F401
from coding_vs_openhands_services import (  # noqa: E402,F401 - split by size; the names stay importable from here
    CONTAINER, LIVE_LOCAL_CONFIG, OH_PORT, PROXY_LISTEN, Services, wait_port)
from live_chat_guard import (DAYTIME_POLL_S, DISTURBED_RERUNS, QUIET_S, STAGING_PORTS, bench_guard,  # noqa: E402
                              ollama_clients)
import coding_vs_openhands_design as designs  # noqa: E402
import coding_vs_openhands_effects as effects  # noqa: E402
import coding_vs_openhands_reuse as reuse  # noqa: E402
from coding_vs_openhands_plan import (  # noqa: E402,F401 - split by size; the names stay importable from here
    CARLEGID_GRACE_S, CONTEXT_CHOICES, DEFAULT_NUM_CTX, IMAGE, LEAN_ARM, MINIMAL_ARM, MODEL, OLLAMA_URL, OPENHANDS_ENV,
    OWNER_LIMIT_S, PLAN_SUITES, RESTAGE_S, SET_ITEM, STAGING_SETS, START_S, TOOL_NAME, arm_order, block_sizes, blocks,
    estimate, first_tasks, fitting_tasks, format_estimate, plan_arm_sets, plan_arms, plan_extra_models, plan_limit_s,
    plan_num_ctx, plan_reuse, plan_sets, plan_steps, plan_suite, primary_pair, restarts, step_longest_s)

PLAN_ID = "ca0-reduced"
KNOWN_ARMS = ("carlegid", LEAN_ARM, MINIMAL_ARM, "openhands")     # and carlegid_<name> (frozen.carlegid_arms)
MAX_WAIT_S = 6 * 3600.0
# a row's keys kept in the private record: the final message too, so a reused arm's claims are read again
SAVED_KEYS = (*ROW_KEYS, "tokens", "final_text", "final_answer")


def ollama_digest(name: str, base: str = "http://127.0.0.1:11434") -> str:
    with urllib.request.urlopen(f"{base}/api/tags", timeout=20) as response:
        models = json.loads(response.read().decode()).get("models") or []
    return next((m.get("digest", "")[:12] for m in models if m.get("name") == name), "")


def image_id(image: str = IMAGE) -> str:
    done = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"], capture_output=True, text=True)
    return done.stdout.strip()


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def bench_command(block: list[str], arm: str, label: str, engine: str, root: Path, projects: Path,
                  arms: tuple[str, ...] = ARMS, keep_measures: bool = True, suite: str = "v2",
                  model: str = MODEL) -> list[str]:
    """run_coding_bench.py for one arm's block. With a lean arm in the plan, both CarlEgid arms name their mode (on /
    off) so the engine's agent.coding_lean_mode never decides; without one the command is as before. keep_measures
    (the plan's frozen.keep_measures): CarlEgid's turns run in ordinary chats of the staging copy, not temporary ones,
    so their traces (every request), the context breakdown and the machine's calibrations are kept (a temporary chat
    writes nothing outside its folder: lean3-3 lost all of them, and printed "calls 0"). On by default since
    BENCH-HONEST (memory stays frozen: nothing is learnt); a plan opts out only with frozen.keep_measures: false.
    The minimal loop (MINIMAL_ARM) asks the same Ollama directly, with its own record of every call."""
    command = [sys.executable, str(ROOT / staging.BENCH), "--suite", suite, *block, "--results-dir",
               str(root / "bench"), "--label", label]
    if arm == MINIMAL_ARM:
        return command + ["--model", model, "--minimal", "--ollama", OLLAMA_URL, "--allow-busy-gpu",
                          "--work-root", str(root / "work_minimal")]
    if arm.startswith("carlegid"):
        lean = ["--coding-lean-mode", "on" if arm == LEAN_ARM else "off"] if LEAN_ARM in arms else []
        own = lean or sum(name.startswith("carlegid") for name in arms) > 1      # one working folder per arm
        return command + ["--model", model, *staging.COMMON, *lean, "--engine", engine, "--allow-busy-gpu",
                          "--work-root", str(root / (f"work_{arm}" if own else "work")), "--grade-at-cap",
                          *(["--keep-measures"] if keep_measures else [])]
    return command + ["--compare-tool", str(projects), "--tool-name", TOOL_NAME, "--work-root", str(root / "grade")]


QUIET_WAIT_S = 600.0


def ollama_quiet(limit_s: float, log, poll_s: float = 10.0, probe=foreign_requests) -> bool:
    """No other program has a request in Ollama (live 2026-12-13: another application kept qwen3.5:4b busy and the
    staging copy, waiting its turn, spent each task's whole budget with no token, while OpenHands would not have
    waited). Waits up to `limit_s`; True when quiet or when it cannot be told."""
    started = time.monotonic()
    while True:
        clients = ollama_clients(OLLAMA_URL, STAGING_PORTS, probe=probe)
        if not clients:
            return True
        if time.monotonic() - started >= limit_s:
            return False
        log(f"waiting: {', '.join(clients[:3])}")
        time.sleep(poll_s)


def live_facts() -> dict:
    """Ollama's version and the machine's fingerprint, measured at the start (part of every arm's identity)."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/version", timeout=20) as response:
            version = str(json.loads(response.read().decode()).get("version") or "")
    except (OSError, ValueError):
        version = ""                                    # not measured: an arm is then never reused against it
    return {"ollama_version": version, "hardware": hardware_fingerprint()["id"]}


def arm_identities(plan: dict, facts: dict | None) -> dict[str, dict]:
    """Every arm's identity in this run (coding_vs_openhands_reuse.arm_identity)."""
    commit = ledger.commit()
    local = reuse.live_config_digest(LIVE_LOCAL_CONFIG if LIVE_LOCAL_CONFIG.is_file() else None)
    return {arm: reuse.arm_identity(designs.arm_plan(plan, arm), arm, commit=commit, local_config=local, live=facts)
            for arm in plan_arms(plan)}


def openhands_dirs(root: Path) -> tuple[Path, Path]:
    """(the working copies the container mounts, OpenHands' meta per task)."""
    return root / "openhands" / "projects", root / "openhands" / "openhands_meta"


def campaign_rows(root: Path, run: str, arms: tuple[str, ...], reused: dict) -> dict[str, dict[str, dict]]:
    """Every arm's counted rows of this run, OpenHands' meta and the proxy's calls merged in, reused arms laid over."""
    rows = merged_rows(root / "bench" / "results.jsonl", run, openhands_dirs(root)[1], arms, root / "proxy.jsonl")
    return reuse.overlay(rows, reused, arms)


def measured_tasks(root: Path, run: str, arms: tuple[str, ...]) -> dict[str, set[str]]:
    """The tasks each arm already has a counted row for in this run (a resumed run does not run them again)."""
    return {arm: set(rows_of(root / "bench" / "results.jsonl", f"{run}-{arm}")) for arm in arms}


def run_arm(arm: str, tasks: list[str], label: str, *, services: Services, guard, api, plan: dict, root: Path,
            arms: tuple[str, ...], arm_sets: dict, num_ctx: int | None, budget, llm_base: str,
            config_digests: dict, log) -> None:
    """One arm on one block's tasks. CarlEgid's arms and the minimal loop: one run_coding_bench.py, which waits for
    quiet before each task itself (its own guard). OpenHands: the tasks under this process's guard, then the measured
    ones graded (a task disturbed on every try is not graded: not measured)."""
    projects, meta_dir = openhands_dirs(root)
    suite = plan_suite(plan)
    if arm.startswith("carlegid") or arm == MINIMAL_ARM:
        if arm in arm_sets:                             # this arm's settings (frozen.carlegid_arms): a new copy
            services.restage(arm_sets[arm], num_ctx)
            config_digests[arm] = services.config_digest
        command = bench_command(tasks, arm, label, services.engine, root, projects, arms,
                                keep_measures=plan["frozen"].get("keep_measures", True) is not False, suite=suite)
        if budget:
            command += ["--timeout", str(budget)]
        log(f"bench {label}: {' '.join(command[2:])}")
        code = staging.run_bench(command, ROOT, services.env, None, MAX_WAIT_S, root / "carlegid.log", log)
        if code != 0:
            log(f"CarlEgid's bench ended with code {code}")
        return
    metas = oh.run_tasks(load_tasks(suite, tasks), api=api, projects=projects, meta_dir=meta_dir, model=MODEL,
                         llm_base=llm_base, container=CONTAINER, before_task=lambda task: services.ensure_alive(projects),
                         log=log, budget_s=budget, grade_at_cap=True, guard=guard, reruns=DISTURBED_RERUNS)
    graded = oh.measured(metas)
    if not graded:
        log("OpenHands: no task of this block measured (disturbed on every try): nothing to grade")
        return
    command = bench_command(graded, arm, label, "", root, projects, suite=suite)
    with (root / "grading.log").open("a", encoding="utf-8") as out:
        done = subprocess.run(command, cwd=ROOT, env=services.env, stdout=out, stderr=subprocess.STDOUT)
    log(f"OpenHands' answers graded (code {done.returncode})")


def step_caps(plan: dict, tasks: list[str], budget) -> list[float]:
    return [float(budget or task.time_budget_s) for task in load_tasks(plan_suite(plan), tasks)]


def analyse_rows(plan: dict, rows: dict, done: list[str], arms: tuple[str, ...], primary: tuple[str, str]) -> dict:
    """The comparisons after a block: McNemar on the primary pair and the other pairs described, or a design's effects
    per setting (never a stop: its one look is its end)."""
    if designs.of(plan):
        return effects.analyse(plan, rows)
    analysis = compare(rows, done, plans.look_confidence(plan), primary)
    if len(arms) > 2:
        analysis["pairs"] = other_pairs(rows, done, plans.look_confidence(plan), primary)
    return analysis


def run_campaign(args, plan: dict, services: Services, log) -> int:
    root, run = args.root, args.run
    refused = designs.refusal(plan, smoke=args.smoke, reuse=getattr(args, "reuse", []), live=getattr(args, "live", []))
    if refused:
        log(f"refused: {refused}")
        return 2
    projects = openhands_dirs(root)[0]
    plan_blocks = [[args.smoke]] if args.smoke else blocks(plan)
    plan_id, arms, primary = plan["id"], plan_arms(plan), primary_pair(plan)
    try:            # the arms whose rows come from a recorded run (reuse_arms, --reuse, --live): never with --smoke
        records = {} if args.smoke else reuse.chosen(plan, reuse.parse_reuse(getattr(args, "reuse", [])),
                                                     getattr(args, "live", []) or [])
    except reuse.ReuseRefused as exc:
        log(f"refused: {exc}")
        return 2
    live_arms = tuple(arm for arm in arms if arm not in records)
    with_openhands = "openhands" in live_arms
    # the task budget: --budget-s (smoke), else the plan's frozen.budget_s (the same cap for both arms), else each
    # task's own time_budget_s
    budget = args.budget_s or plan["frozen"].get("budget_s")
    commit, previous = ledger.commit(), read_state(root)
    resuming = bool(getattr(args, "resume", False))
    if resuming and resume_problem(previous, plan_id, run, commit):
        log(f"refused: cannot resume: {resume_problem(previous, plan_id, run, commit)}")
        return 2
    state = State(root / "state.json", plan=plan_id, run=run, smoke=bool(args.smoke), blocks=plan_blocks,
                  reused=sorted(records), commit=commit,
                  **({"resumed": [*previous.get("resumed", []), previous.get("started")]} if resuming else {}))
    chats = staging.LiveChats()
    state.update(phase="waiting for a quiet live CarlEgid")
    if not chats.wait_free(MAX_WAIT_S, log):
        log("not started: a chat is in progress on the live CarlEgid")
        return 3
    if not ollama_quiet(QUIET_WAIT_S, log):
        log("not started: another program is asking Ollama something (close it, then launch again)")
        return 3
    digest, image = ollama_digest(MODEL), image_id() if with_openhands else ""
    if digest != plan["frozen"]["digests"]["model"] or (with_openhands and image != plan["frozen"]["openhands_image"]):
        log(f"refused: frozen facts differ (model {digest}, image {image})")
        return 2
    extra = {name: ollama_digest(name) for name in plan_extra_models(plan)}
    if extra != plan_extra_models(plan):
        log(f"refused: frozen extra models differ ({extra})")
        return 2
    identity, reused, notes = ({} if args.smoke else arm_identities(plan, live_facts())), {}, {}
    for arm, path in records.items():
        try:
            reused[arm], identity[arm], notes[arm] = reuse.reused_arm(plan, arm, path, identity[arm])
        except reuse.ReuseRefused as exc:
            log(f"refused: {exc}")
            return 2
        log(f"arm {arm}: NOT RUN, its rows come from {notes[arm]['source_plan']}/{notes[arm]['source_run']} "
            f"(recorded {notes[arm]['source_recorded_at']}, commit {notes[arm]['source_commit']}): "
            f"{reuse.NOT_PAIRED}")
    state.update(phase="starting services")
    num_ctx, arm_sets = plan_num_ctx(plan), plan_arm_sets(plan)
    run_steps, clock = plan_steps(plan, live_arms, plan_blocks), time.monotonic()
    used_before, limit_s = used_s(root, previous) if resuming else 0.0, plan_limit_s(plan)
    own_limit = plan["stopping"].get("max_minutes") is not None and not args.smoke
    first = next((arm for arm, _tasks in run_steps[0] if arm in arm_sets), None)
    services.start_staging(arm_sets[first] if first else plan_sets(plan))
    if num_ctx:
        services.set_context(num_ctx)
    if with_openhands:
        services.start_proxy(num_ctx or DEFAULT_NUM_CTX)
        services.start_container(projects)
    api = oh.Api(f"http://127.0.0.1:{OH_PORT}", services.key, httpx.Client(timeout=httpx.Timeout(120, connect=10)))
    llm_base = f"http://{PROXY_LISTEN}/v1"
    done: list[str] = []
    analysis: dict = {}
    out_of_time = False
    config_digests: dict[str, str] = {}
    # the daytime guard of this process: OpenHands' tasks, and the quiet before each arm's bench starts (that bench
    # then guards its own tasks with the same rule)
    # (its own staging engines are its own: live 2026-12-23, the copy it had started counted as another program)
    guard = bench_guard("", ollama=OLLAMA_URL, quiet_s=QUIET_S, poll_s=DAYTIME_POLL_S, own_ports=STAGING_PORTS)
    measured = measured_tasks(root, run, live_arms) if resuming else {arm: set() for arm in live_arms}
    try:
        for index, block in enumerate(plan_blocks):
            for arm, tasks in run_steps[index]:
                todo = [task for task in tasks if task not in measured[arm]]
                if not todo:
                    log(f"block {index + 1}: {arm} already measured (resumed run)")
                    continue
                used = used_before + time.monotonic() - clock
                if own_limit and used + RESTAGE_S + step_longest_s(arm, step_caps(plan, todo, budget)) > limit_s:
                    log(f"block {index + 1}: {arm} not started: it could end after the plan's {limit_s / 60:g} min "
                        f"({used / 60:.0f} used); what is left is not measured")
                    out_of_time = True
                    break
                state.update(phase=f"block {index + 1}: {arm}", done=done,
                             **({"used_s": round(used)} if own_limit else {}))
                guard.wait_idle()
                run_arm(arm, todo, f"{run}-{arm}", services=services, guard=guard, api=api, plan=plan, root=root,
                        arms=arms, arm_sets=arm_sets, num_ctx=num_ctx, budget=budget, llm_base=llm_base,
                        config_digests=config_digests, log=log)
            done += [] if out_of_time else block
            rows = campaign_rows(root, run, arms, reused)
            analysis = analyse_rows(plan, rows, done, arms, primary)
            at_look = args.smoke or len(done) in plan["stopping"]["looks"]      # a run stops only at a look
            log(f"{'look' if at_look else 'block (not a look: no stop)'} at {len(done)}: {json.dumps(analysis)}")
            log(f"totals at {len(done)}: {format_totals(designs.per_arm(plan, totals, rows, done))}")
            state.update(phase=f"block {index + 1} analysed", done=done, analysis=analysis)
            if out_of_time or (at_look and analysis.get("resolved", {}).get("stopped")):
                break
    finally:
        guard.close()
    rows = campaign_rows(root, run, arms, reused)
    described = designs.per_arm(plan, descriptive, rows, done)
    if args.smoke:
        state.update(phase="smoke done", analysis=analysis, descriptive=described)
        log(f"smoke: {json.dumps(described)}")
        return 0
    is_design = bool(designs.of(plan))
    stopped_by = "limit" if out_of_time else "rule" if analysis.get("resolved", {}).get("stopped") and \
        len(done) in plan["stopping"]["looks"] else "maximum"
    counted_tasks = plan["stopping"]["task_order"] if is_design else done       # a design's rows count, all of them
    claims = bench_claims.claims_report({arm: {task: row for task, row in rows[arm].items() if task in counted_tasks}
                                         for arm in arms})
    log(bench_claims.format_claims(claims))
    starved = slow_decode(rows, counted_tasks)
    if any(starved["tasks"].values()):
        log(f"FAIRNESS: tasks written below half the median speed ({starved['median_tokens_per_s']} tokens/s), their "
            f"outcome is not a measure of the harness: {json.dumps(starved['tasks'])}")
    counted = designs.per_arm(plan, totals, rows, done)     # resolved / measured, the tasks not measured beside
    log(f"totals: {format_totals(counted)}")
    if is_design:
        log(effects.format_effects(analysis))
    measured_pairs = analysis["pairs"] if is_design else analysis["resolved"].get("n")
    summary = {"comparisons": analysis, "descriptive": described, "claims": claims, "totals": counted,
               "thresholds_met": effects.thresholds_met(analysis) if is_design else
               thresholds_met(plan, analysis, described),
               "per_task": designs.per_task(plan, per_task, rows, done),          # None = not measured, never False
               "staging_config_digest": services.config_digest,
               "fairness": {"num_ctx_start": num_ctx or None, "proxy_num_ctx": num_ctx or DEFAULT_NUM_CTX,
                            "grade_at_cap": True, "budget_s": budget, "slow_decode": starved},
               "arm_identity": identity,
               "_run": {"runs_planned": plan["sample"]["n"], "runs_done": len(done), "stopped_by": stopped_by,
                        # complete only when every task run so far has a graded row on both arms
                        "complete": measured_pairs == len(counted_tasks),
                        "not_measured": {arm: item["not_measured"] for arm, item in counted.items()}}}
    if notes:
        summary["reused_arms"] = notes                  # source plan, run, date, commit; "not paired in time"
        summary["_run"]["paired_in_time"] = list(live_arms)
    if len(config_digests) > 1:
        summary["staging_config_digests"] = config_digests
    results = {**summary, "rows": {arm: {task: {key: row.get(key) for key in SAVED_KEYS if key in row}
                                         for task, row in rows[arm].items()} for arm in arms}}
    models = {MODEL: plan["frozen"]["digests"]["model"], **plan_extra_models(plan),
              **({IMAGE: plan["frozen"]["openhands_image"]} if "openhands" in arms else {})}
    origin = ledger.record(plan_id, run, results, summary, models)
    log(f"recorded {plan_id}/{run} at commit {origin['commit']}: {json.dumps(summary['thresholds_met'])}")
    for arm, note in notes.items():
        log(f"arm {arm} reused from {note['source_plan']}/{note['source_run']} ({note['source_recorded_at']}): "
            "not paired in time")
    state.update(phase="recorded", result=str(ledger.PUBLIC / plan_id / f"{run}.json"), commit=origin["commit"])
    return 0


def plan_problems(plan: dict) -> list[str]:
    """plans.problems, then what this harness reads: arms, settings per arm, blocks, reused arms."""
    found = plans.problems(plan)
    if found:
        return found
    try:
        sets = plan_arm_sets(plan)
        plan_reuse(plan), block_sizes(plan), plan_extra_models(plan), plan_suite(plan), plan_num_ctx(plan)
        found = designs.problems(plan)
        if not found and plan["stopping"].get("max_minutes") is not None and \
                (longest := estimate(plan)["longest_s"]) > plan_limit_s(plan):
            found = [f"stopping.max_minutes: the very longest run is {longest / 60:.0f} min, over the plan's own limit"]
    except ValueError as exc:
        return [str(exc)]
    if found:
        return found
    return [f"unknown arm {arm!r} (known: {', '.join(KNOWN_ARMS)}, or carlegid_<name> in frozen.carlegid_arms)"
            for arm in plan_arms(plan) if arm not in KNOWN_ARMS and arm not in sets]


def dry_run(plan: dict, records: dict, max_tasks: int | None) -> str:
    """The plan's length with the arms it reuses left out (what fits the owner's limit when it does not), and for
    each reused arm whose record is given, its identity checked now (Ollama's version and the machine: at the start)."""
    cut = first_tasks(plan, max_tasks)
    found = estimate(cut, reused=tuple(records))
    if found["longest_s"] > found["limit_s"] and not designs.of(plan):
        found["fitting_tasks"] = fitting_tasks(plan, reused=tuple(records))
    lines = [format_estimate(found)]
    for arm, path in records.items():
        if path is None:
            lines.append(f"  {arm}: give --reuse {arm}=RECORD at launch (that run's data/results/<plan>/<run>.json)")
            continue
        mine = arm_identities(cut, None)[arm]
        try:
            reuse.reused_arm(cut, arm, path, mine, live=False)
            lines.append(f"  {arm}: {path}: every identity matches (Ollama's version and the machine: at the start)")
        except reuse.ReuseRefused as exc:
            lines.append(f"  {arm}: REFUSED: {exc}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs the GPU, Docker and Ollama
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run", default="", help="the run id (a plain name)")
    parser.add_argument("--plan", default=PLAN_ID, help="the plan (ca0-reduced, or ca0-1h: about one hour)")
    parser.add_argument("--root", type=Path, help="working folder (outside every data folder; not with --dry-run)")
    parser.add_argument("--key-file", type=Path, help="the OpenHands session key (not with --dry-run)")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock (taken first)")
    parser.add_argument("--staging-lock", default="", help="the staging lock (taken second)")
    parser.add_argument("--smoke", default="", help="one v2 task on both arms, nothing recorded")
    parser.add_argument("--budget-s", type=float, default=None, help="--smoke only: the budget of the task")
    parser.add_argument("--dry-run", action="store_true", help="print the plan's blocks and length; start nothing")
    parser.add_argument("--max-tasks", type=int, default=None,
                        help="only the first N tasks of the plan's order (a partial run, never recorded complete)")
    parser.add_argument("--reuse", action="append", default=[], metavar="ARM=RECORD",
                        help="take ARM's rows from a recorded run (its data/results/<plan>/<run>.json) instead of "
                             "running it: only when every frozen identity matches (docs/BENCH_OPENHANDS.md)")
    parser.add_argument("--live", action="append", default=[], metavar="ARM",
                        help="run ARM even though the plan reuses it (reuse_arms)")
    parser.add_argument("--resume", action="store_true",
                        help="continue the stopped run --run in --root (same plan, same clean commit, not recorded): "
                             "the tasks already measured are not run again")
    args = parser.parse_args(argv)
    if args.dry_run:
        plan = plans.load(args.plan)
        if plan_problems(plan):
            print(plan_problems(plan))
            return 0
        refused = designs.refusal(plan, max_tasks=args.max_tasks, smoke=args.smoke, reuse=args.reuse, live=args.live)
        if refused:
            print(f"refused: {refused}")
            return 2
        try:
            print(dry_run(plan, reuse.chosen(plan, reuse.parse_reuse(args.reuse), args.live, dry_run=True),
                          args.max_tasks))
        except reuse.ReuseRefused as exc:
            print(f"refused: {exc}")
            return 2
        return 0
    if bool(args.smoke) == bool(args.run):
        parser.error("give --run RUN or --smoke TASK")
    if args.root is None or args.key_file is None:
        parser.error("--root and --key-file are needed to run")
    if args.resume and args.smoke:
        parser.error("--resume continues a run (--run RUN), not a smoke test")
    if args.budget_s and not args.smoke:
        parser.error("--budget-s only with --smoke: a run uses its plan's budget (frozen.budget_s, else the task's)")
    args.root = args.root.expanduser().resolve()
    args.run = args.run or f"smoke-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    args.root.mkdir(parents=True, exist_ok=True)
    plan = plans.load(args.plan)
    problems = plan_problems(plan)
    if problems:
        print(f"the plan has problems: {problems}", file=sys.stderr)
        return 2
    refused = designs.refusal(plan, max_tasks=args.max_tasks, smoke=args.smoke, reuse=args.reuse, live=args.live)
    if refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 2
    plan = first_tasks(plan, args.max_tasks)

    def log(text: str) -> None:
        line = f"{time.strftime('%F %T')} {text}"
        print(line, flush=True)
        with (args.root / "campaign.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    services = Services(args.root, args.key_file.read_text(encoding="utf-8").strip(), log)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))
    locks = []
    try:
        for path in (args.gpu_lock, args.staging_lock):
            if path:
                log(f"waiting for {path}")
                locks.append(staging.lock(Path(path), log))
        log("locks taken" if locks else "no lock given")
        return run_campaign(args, plan, services, log)
    except Exception as exc:
        log(f"failed: {type(exc).__name__}: {exc}")
        raise
    finally:
        services.stop()
        for handle in locks:
            handle.close()
        log("done")


if __name__ == "__main__":
    sys.exit(main())
