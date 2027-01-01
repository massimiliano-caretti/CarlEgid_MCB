"""
The harness A/B: does CarlEgid's coding agent combined with the harness-trained 27B adapters (pi tool dialect)
beat CarlEgid as it is today AND the pure pi harness on the same model, on the same small coding tasks, decided in
one wall-clock budget (default 180 min, model loads and the calibration included)?

Arms (scripts/eval/harness_ab_arms.py):
    A   CarlEgid today: carlegid tools, the coding model the engine picks (--today-model auto)
    B   the real pi harness on <big>-pi through the engine's /v1 (engine/coding/harnesses, sandboxed)
    C   CarlEgid's coding agent with tool_dialect pi (dual tools) on <big>-pi
    D   C with tool_dialect_standard_only
    L   CarlEgid today with its lean coding harness (the request's harness: lean, that turn only; harness_ab_lean)
    E   (optional) CarlEgid's carlegid tools on <big> (the super adapter): a better model vs a better interface
    B2  (optional) the real OpenCode harness on <big>-opencode
Optional arms join only when the budget leaves room (harness_ab_planner.make_plan).

Tasks: eval/harness_ab/tasks.yaml (18 tasks, 3 per category: bugfix, feature, refactor, multi_file, test_writing,
shell), each graded by hidden tests in a throwaway git workspace; never a user's project.

Usage:
    python scripts/eval/harness_ab.py --dry-run                     # fake models and harness: the whole pipeline
    python scripts/eval/harness_ab.py --calibrate-only              # live: guard + calibration + the plan, no task
    python scripts/eval/harness_ab.py --budget-minutes 180          # live: the A/B
    python scripts/eval/harness_ab.py --arms A,B,C,D,E --label night1
    python scripts/eval/harness_ab.py --arms A,L,B --today-model qwen3.5:9b --big-model qwen3.5:9b --no-adapters \
        --budget-minutes 120 --heat-resume-c 80 --label lean-9b      # the lean harness against A and pi alone

Live runs need CarlEgid running (this script never starts, restarts or reconfigures it), local_models serving the
27B aliases, and an idle engine: it refuses to start while any chat has a turn in progress or a person is asleep,
and pauses (then ends with a valid partial result) when a chat starts. Engine arms send their tool dialect as
request fields (tool_dialect, tool_dialect_standard_only), arm L its harness profile (harness): the engine must take
them (checked in its OpenAPI document before the start, and in each turn's traces and run record after it). Before
each block a hot CPU pauses the A/B (harness_ab_heat; --heat-* options); the summary states the minutes lost to the
heat and chat pauses. Results: eval/results/harness_ab/<date>[_label]/
(rows.jsonl, calibration.json, plan.json, summary.json, summary.md; runs/<n>_<arm>_<task>/ with diffs and traces
stays on this computer: .gitignore).
"""

from __future__ import annotations

import argparse
import atexit
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness_ab_arms as arms_mod  # noqa: E402
import harness_ab_tasks as tasks_mod  # noqa: E402
from harness_ab_guard import IdleGuard, RealClock, VirtualClock  # noqa: E402
from harness_ab_heat import FakeSensor, HeatPolicy, cool_down  # noqa: E402
from harness_ab_planner import Estimator, Speeds  # noqa: E402
from harness_ab_report import pause_line  # noqa: E402
from harness_ab_run import Config, Deps, run_ab  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_DIR / "eval" / "results" / "harness_ab"
DIALECT_FIELDS = ("tool_dialect", "tool_dialect_standard_only")
HARNESS_FIELD = "harness"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CarlEgid x harness adapters A/B", allow_abbrev=False)
    parser.add_argument("--dry-run", action="store_true", help="fake models, harness and engine (seconds, no GPU)")
    parser.add_argument("--calibrate-only", action="store_true", help="guard, calibration and the plan; no task")
    parser.add_argument("--budget-minutes", type=float, default=180.0, help="the whole wall clock (default 180)")
    parser.add_argument("--arms", default="A,B,C,D,E,B2", help="arms in priority order (E, B2 are optional)")
    parser.add_argument("--today-model", default="auto", help="arm A's chat model (auto = the engine's choice)")
    parser.add_argument("--today-probe", default="qwen3.5:9b", help="the /v1 name the calibration times for arm A")
    parser.add_argument("--no-adapters", action="store_true",
                        help="arms B, C, D on --big-model itself, no LoRA adapter (e.g. --big-model qwen3.5:9b)")
    parser.add_argument("--big-model", default="qwen3.8:27b", help="the local GGUF's base alias")
    parser.add_argument("--max-steps", type=int, default=40, help="step cap of every engine turn")
    parser.add_argument("--tolerance", type=int, default=0, help="tasks the combined arm may lose and stay ON")
    parser.add_argument("--pause-max-minutes", type=float, default=10.0, help="longest pause for a chat")
    heat = parser.add_argument_group("heat pause (before each block)")
    heat.add_argument("--heat-pause-c", type=float, default=92.0, help="a pause starts at this CPU °C (default 92)")
    heat.add_argument("--heat-resume-c", type=float, default=80.0, help="the pause ends below this CPU °C (default 80)")
    heat.add_argument("--heat-max-wait-minutes", type=float, default=0.0,
                      help="longest single heat pause, then the block starts hot (default 0 = until cool)")
    heat.add_argument("--no-heat-pause", action="store_true", help="never pause for the CPU temperature")
    parser.add_argument("--seed", type=int, default=0, help="seed of the task order inside each category")
    parser.add_argument("--task", action="append", default=[], help="task key prefix (repeatable; default all)")
    parser.add_argument("--label", default="")
    parser.add_argument("--out", type=Path, help="results folder (default eval/results/harness_ab/<date>[_label])")
    parser.add_argument("--engine", help="engine URL (default: from config/settings.yaml)")
    parser.add_argument("--api-key-env", default="", help="environment variable holding a /v1 key (default: none)")
    parser.add_argument("--skip-dialect-check", action="store_true",
                        help="do not refuse the dialect arms when the engine's OpenAPI lacks the request fields")
    fake = parser.add_argument_group("dry run")
    fake.add_argument("--fake-tps", type=float, default=6.0, help="the fake 27B generation tok/s")
    fake.add_argument("--fake-busy-at", type=int, action="append", default=[],
                      help="the guard's Nth poll (1-based) sees a chat (repeatable: tests the pause)")
    fake.add_argument("--fake-broken-arm", action="append", default=[], help="an arm whose traces disagree")
    fake.add_argument("--fake-temps", default="", help="the fake CPU sensor's readings in °C, comma separated")
    fake.add_argument("--real-grading", action="store_true", help="dry run graded by the hidden tests (slower)")
    return parser


def heat_policy(args) -> HeatPolicy:
    return HeatPolicy(pause_at_c=args.heat_pause_c, resume_at_c=args.heat_resume_c,
                      max_wait_s=max(0.0, args.heat_max_wait_minutes) * 60, enabled=not args.no_heat_pause)


def output_dir(args) -> Path:
    if args.out:
        return args.out
    if args.dry_run:
        return Path(tempfile.mkdtemp(prefix="harness-ab-dry-"))
    stem = date.today().isoformat() + (f"_{args.label}" if args.label else "")
    target, n = RESULTS_DIR / stem, 2
    while target.exists():
        target, n = RESULTS_DIR / f"{stem}_{n}", n + 1
    return target


def selected_tasks(args) -> tuple[list[str], list]:
    categories, tasks = tasks_mod.load_manifest()
    if args.task:
        tasks = [t for t in tasks if any(t.key.startswith(p) or t.task.id.startswith(p) for p in args.task)]
    return categories, tasks


# --------------------------------------------------------------------------- #
# The dry run
# --------------------------------------------------------------------------- #

def dry_deps(args, arms) -> Deps:
    from harness_ab_calibration import fake_calibration
    from harness_ab_fake import FakeRunner, solution_grade

    clock = VirtualClock()
    speeds = {arms_mod.BIG_RESIDENCY: Speeds(90.0, 120.0, args.fake_tps), arms_mod.SMALL_RESIDENCY: Speeds(20.0, 800.0,
                                                                                                         35.0)}
    runner = FakeRunner(clock, Estimator(speeds), tuple(args.fake_broken_arm))
    sensor = FakeSensor([float(t) for t in args.fake_temps.split(",") if t.strip()])
    policy = heat_policy(args)
    return Deps(clock=clock, guard=IdleGuard(clock, tuple(args.fake_busy_at)),
                cool_down=lambda limit_s: cool_down(policy, sensor, clock, print, limit_s),
                calibrate=lambda probes: fake_calibration(probes, speeds, clock),
                runners={arms_mod.ENGINE: runner, arms_mod.HARNESS: runner}, prepare=tasks_mod.prepare,
                grade=tasks_mod.grade if args.real_grading else solution_grade, say=print)


# --------------------------------------------------------------------------- #
# The live run
# --------------------------------------------------------------------------- #

def engine_base(args) -> str:
    if args.engine:
        return args.engine.rstrip("/")
    sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))
    from coding_bench_env import engine_url

    return engine_url()


def preflight(client, base: str, arms: list, args) -> tuple[list, list[str]]:
    """(the arms that can run, problems that refuse the whole A/B). Read-only GETs: nothing is loaded."""
    problems, keep = [], []
    try:
        listed = {str(m.get("id")) for m in client.get(f"{base}/v1/models", timeout=30).json().get("data") or []}
    except Exception as exc:                                  # the engine is not there
        return [], [f"GET /v1/models failed: {type(exc).__name__}: {exc}"]
    try:
        body = client.get(f"{base}/openapi.json", timeout=30).json()["components"]["schemas"]["ChatBody"]["properties"]
    except Exception:
        body = {}
    takes_dialect = all(name in body for name in DIALECT_FIELDS)
    for arm in arms:
        if arm.model != "auto" and arm.model not in listed:
            print(f"  arm {arm.name} left out: /v1/models does not list {arm.model}")
        elif arm.kind == arms_mod.ENGINE and arm.dialect != "carlegid" and not takes_dialect \
                and not args.skip_dialect_check:
            print(f"  arm {arm.name} left out: the engine's ChatBody has no {' / '.join(DIALECT_FIELDS)} "
                  "(merge the per-request tool dialect first, or --skip-dialect-check)")
        elif arm.kind == arms_mod.ENGINE and arm.profile and HARNESS_FIELD not in body and not args.skip_dialect_check:
            print(f"  arm {arm.name} left out: the engine's ChatBody has no {HARNESS_FIELD} field "
                  "(the per-request harness profile), or --skip-dialect-check")
        else:
            keep.append(arm)
    if not any(a.name == "A" for a in keep):
        problems.append("arm A (the baseline) cannot run")
    return keep, problems


def live_deps(args, out_dir: Path):
    import httpx

    import harness_ab_calibration as calibration
    from harness_ab_guard import ChatGuard
    from harness_ab_live import EngineRunner, HarnessRunner

    sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))
    import bench_hygiene as hygiene
    from blueprints_ab import package_temperature

    base = engine_base(args)
    key = os.environ.get(args.api_key_env, "") if args.api_key_env else ""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    client = httpx.Client(timeout=httpx.Timeout(3600, connect=10), verify=False, headers=headers)   # local engine
    clock = RealClock()
    policy = heat_policy(args)
    guard = ChatGuard(lambda path: client.get(f"{base}{path}", timeout=30).json(), clock)
    ca_file = ""
    if base.startswith("https://"):
        answer = client.get(f"{base}/api/tls/authority.crt", timeout=30)
        if answer.status_code == 200:
            # This computer's certificate: in a temporary file, never beside the results (they are published)
            handle, ca_file = tempfile.mkstemp(prefix="carlegid-ab-", suffix=".crt")
            with os.fdopen(handle, "wb") as stream:
                stream.write(answer.content)
            atexit.register(Path(ca_file).unlink, missing_ok=True)

    def post(body: dict) -> dict:
        answer = client.post(f"{base}/v1/chat/completions", json=body, timeout=calibration.REQUEST_TIMEOUT_S)
        answer.raise_for_status()
        return answer.json()

    deps = Deps(clock=clock, guard=guard, calibrate=lambda probes: calibration.calibrate(post, probes, clock),
                runners={arms_mod.ENGINE: EngineRunner(client, base, guard, args.max_steps),
                         arms_mod.HARNESS: HarnessRunner(f"{base}/v1", key or "dummy", ca_file)},
                prepare=tasks_mod.prepare, grade=tasks_mod.grade,
                cool_down=lambda limit_s: cool_down(policy, package_temperature, clock, print, limit_s),
                renew_quiet=lambda: hygiene.quiet(client, base, True, "harness-ab"), say=print)
    return deps, client, base, hygiene


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        policy = heat_policy(args)
    except ValueError as exc:
        print(f"refused: {exc}")
        return 2
    arms = arms_mod.select([n.strip() for n in args.arms.split(",") if n.strip()], today_model=args.today_model,
                           today_probe=args.today_probe, big=args.big_model,
                           adapters=not args.no_adapters)
    categories, tasks = selected_tasks(args)
    out_dir = output_dir(args)
    work_root = Path(tempfile.mkdtemp(prefix="harness-ab-work-"))
    client = hygiene = base = None
    if args.dry_run:
        deps = dry_deps(args, arms)
    else:
        deps, client, base, hygiene = live_deps(args, out_dir)
        arms, problems = preflight(client, base, arms, args)
        if problems:
            print("refused: " + "; ".join(problems))
            return 2
    config = Config(arms=arms, budget_s=args.budget_minutes * 60, out_dir=out_dir, work_root=work_root, seed=args.seed,
                    tolerance=args.tolerance, pause_max_s=args.pause_max_minutes * 60,
                    calibrate_only=args.calibrate_only, label=args.label, heat_rule=policy.describe())
    print(f"harness A/B: {len(tasks)} task(s), arms {', '.join(a.name for a in arms)}, "
          f"{args.budget_minutes:.0f} min, results in {out_dir}")
    try:
        summary = run_ab(config, deps, categories, tasks)
    finally:
        if hygiene is not None:
            hygiene.quiet(client, base, False, "harness-ab")
        if client is not None:
            client.close()
    if "refused" in summary or "failed" in summary:
        print("refused: " + "; ".join(summary.get("refused") or [summary.get("failed", "")]))
        return 2
    print(f"ended: {summary['ended']}; {pause_line(summary['pauses'])}")
    print(f"summary: {out_dir / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
