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
--smoke runs one task on both arms with its own budget and records nothing in the ledger.
The arms are the plan's conditions: carlegid and openhands (ca0-*), or with carlegid_lean, the lean coding mode
(G2.1, docs/PLAN_CODING_BEAT_OPENHANDS.md) on the same staging copy, asked per turn (--coding-lean-mode on; the full arm
then sends off): eval/plans/ca0-lean3.yaml. Without an openhands arm no proxy or container is started and the image is
not checked. The analysis compares the first condition that is not the baseline with the baseline (the stopping rule's
interval); every other pair is described beside it.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_staging_ab as staging  # noqa: E402
import openhands_runs as oh  # noqa: E402
from coding_bench_tasks import load_tasks  # noqa: E402
from engine.maintenance.evaluation import ledger, plans, stats  # noqa: E402

PLAN_ID = "ca0-reduced"
ARMS = ("carlegid", "openhands")
LEAN_ARM = "carlegid_lean"                # G2.1: CarlEgid with the lean coding mode on for every turn
KNOWN_ARMS = ("carlegid", LEAN_ARM, "openhands")
MODEL = "qwen3.5:9b"
STAGING_SETS = ('agent.escalation="off"', f'router.agent_model="{MODEL}"', f'router.conversation_model="{MODEL}"',
                f'agent.specialists.coder.model="{MODEL}"', f'ollama.title_model="{MODEL}"')
IMAGE = "ghcr.io/openhands/agent-canvas:1.46.0"
TOOL_NAME = "openhands-1.46.0"
CONTAINER = "pc13-openhands"
OH_PORT = 8799                          # 8797 is Strata's in the live configuration
PROXY_LISTEN = "172.17.0.1:11435"       # Docker's bridge gateway: containers and this machine only
LIVE_LOCAL_CONFIG = Path.home() / "PYTHON CODE" / "CarlEgid_MCB" / "config" / "settings.local.yaml"
MAX_WAIT_S = 6 * 3600.0


# --------------------------------------------------------------------------- #
# The plan's blocks and the analysis
# --------------------------------------------------------------------------- #

def blocks(plan: dict) -> list[list[str]]:
    order, start, found = plan["stopping"]["task_order"], 0, []
    for look in plan["stopping"]["looks"]:
        found.append(order[start:look])
        start = look
    return found


def plan_arms(plan: dict) -> tuple[str, ...]:
    """The plan's conditions, in its order (ca0-* plans: carlegid, openhands)."""
    return tuple(plan.get("conditions") or ARMS)


def primary_pair(plan: dict) -> tuple[str, str]:
    """(arm, baseline): the first condition that is not the baseline, against the baseline."""
    arms = plan_arms(plan)
    baseline = plan.get("baseline") or arms[-1]
    return next(arm for arm in arms if arm != baseline), baseline


def arm_order(index: int, arms: tuple[str, ...] = ARMS) -> tuple[str, ...]:
    """The plan's first arm first in blocks 1, 3...; the order reversed in blocks 2, 4..."""
    return arms if index % 2 == 0 else arms[::-1]


def rows_of(results_file: Path, label: str) -> dict[str, dict]:
    """The bench's rows of one label, by task id (the last row of a task wins: a rerun after a yielded turn)."""
    found: dict[str, dict] = {}
    if results_file.is_file():
        for line in results_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("label") == label and row.get("id") and not row.get("skipped"):
                found[row["id"]] = row
    return found


def openhands_meta(meta_dir: Path) -> dict[str, dict]:
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(meta_dir.glob("*.json"))}


def compare(rows: dict[str, dict[str, dict]], done: list[str], confidence: float,
            pair: tuple[str, str] = ARMS) -> dict:
    """resolved (McNemar, first - second arm of the pair: carlegid - openhands by default) and seconds (paired
    bootstrap of the medians) on the tasks done."""
    first, second = pair
    paired = [task for task in done if task in rows.get(first, {}) and task in rows.get(second, {})]
    if not paired:
        return {"resolved": {"n": 0, "error": "no paired task", "stopped": False}}
    a = [bool(rows[first][task].get("passed")) for task in paired]
    b = [bool(rows[second][task].get("passed")) for task in paired]
    test = stats.mcnemar(a, b, confidence=confidence)
    found = {"resolved": {"n": len(paired), first: round(test["rate_a"], 4), second: round(test["rate_b"], 4),
                          "difference": round(test["difference"], 4),
                          "ci_difference": [round(x, 4) for x in test["ci_difference"]],
                          f"only_{first}": test["only_a"], f"only_{second}": test["only_b"],
                          "p_value": round(test["p_value"], 5)}}
    seconds = stats.paired_bootstrap([float(rows[first][task].get("seconds") or 0) for task in paired],
                                     [float(rows[second][task].get("seconds") or 0) for task in paired],
                                     statistic="median", confidence=confidence)
    found["seconds_median"] = {"n": len(paired), "difference": round(seconds["estimate"], 1),
                               "ci_difference": [round(x, 1) for x in seconds["ci"]], "secondary": True}
    for item in found.values():
        item["confidence"] = round(confidence, 4)
    found["resolved"]["stopped"] = plans.excludes_zero(found["resolved"]["ci_difference"])
    return found


def other_pairs(rows: dict[str, dict[str, dict]], done: list[str], confidence: float,
                primary: tuple[str, str]) -> dict:
    """Every pair of arms but the primary one, described (resolved only): {"<a>_vs_<b>": ...}."""
    arms = list(rows)
    return {f"{a}_vs_{b}": compare(rows, done, confidence, (a, b))["resolved"]
            for index, a in enumerate(arms) for b in arms[index + 1:] if {a, b} != set(primary)}


def descriptive(rows: dict[str, dict[str, dict]], done: list[str]) -> dict:
    """Per arm: resolved, out-of-scope and protected edits, time, tokens; CarlEgid's false done; OpenHands' stops."""
    found = {}
    for arm in rows:
        chosen = [rows[arm][task] for task in done if task in rows[arm]]
        if not chosen:
            continue
        seconds = [float(row.get("seconds") or 0) for row in chosen]
        item = {"tasks": len(chosen), "resolved": sum(bool(row.get("passed")) for row in chosen),
                "out_of_scope": sum(1 for row in chosen if row.get("out_of_scope")),
                "protected_violations": sum(1 for row in chosen if row.get("protected_violations")),
                "regressions": sum(1 for row in chosen if row.get("regression_ok") is False),
                "check_not_run": sum(1 for row in chosen if row.get("check_not_run")),
                "seconds_median": round(float(np.median(seconds)), 1),
                "seconds_p90": round(float(np.quantile(seconds, 0.9)), 1), "seconds_total": round(sum(seconds))}
        if arm.startswith("carlegid"):
            item["false_done"] = sum(1 for row in chosen if row.get("false_done"))
            item["claimed_done"] = sum(1 for row in chosen if row.get("claimed_done"))
            item["timed_out"] = sum(1 for row in chosen if row.get("timed_out"))
        else:
            reasons: dict[str, int] = {}
            for row in chosen:
                reasons[row.get("stop_reason") or "?"] = reasons.get(row.get("stop_reason") or "?", 0) + 1
            item["stop_reasons"] = reasons
            item["answers_not_applied"] = sum(1 for row in chosen if row.get("answer_applied") is False)
        found[arm] = item
    return found


def thresholds_met(plan: dict, comparison: dict, described: dict) -> dict:
    limits, resolved = plan["thresholds"], comparison["resolved"]
    return {"min_resolved_gain_ci_low": bool(resolved.get("ci_difference"))
            and resolved["ci_difference"][0] > limits["min_resolved_gain_ci_low"],
            "max_false_done": max((item.get("false_done", 0) for arm, item in described.items()
                                   if arm.startswith("carlegid")), default=0) <= limits["max_false_done"]}


ROW_KEYS = ("passed", "seconds", "target_ok", "regression_ok", "out_of_scope", "protected_violations", "changed_files",
            "check_not_run", "claimed_done", "false_done", "timed_out", "stop_reason", "prompt_tokens", "output_tokens",
            "steps", "tool_calls", "peak_vram_mb", "answer_applied", "language", "category", "stray_files")


def merged_rows(results_file: Path, run: str, meta_dir: Path,
                arms: tuple[str, ...] = ARMS) -> dict[str, dict[str, dict]]:
    """rows[arm][task]: the bench's rows; OpenHands' time, stop reason, tokens and peaks come from its meta."""
    rows = {arm: rows_of(results_file, f"{run}-{arm}") for arm in arms}
    for task, meta in (openhands_meta(meta_dir).items() if "openhands" in rows else ()):
        if task in rows["openhands"]:
            rows["openhands"][task].update(seconds=meta.get("seconds"), stop_reason=meta.get("stop_reason"),
                                           tokens=meta.get("tokens"), peak_vram_mb=meta.get("peak_vram_mb"))
    return rows


# --------------------------------------------------------------------------- #
# The services: staging copy, proxy, container
# --------------------------------------------------------------------------- #

def ollama_digest(name: str, base: str = "http://127.0.0.1:11434") -> str:
    with urllib.request.urlopen(f"{base}/api/tags", timeout=20) as response:
        models = json.loads(response.read().decode()).get("models") or []
    return next((m.get("digest", "")[:12] for m in models if m.get("name") == name), "")


def image_id(image: str = IMAGE) -> str:
    done = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"], capture_output=True, text=True)
    return done.stdout.strip()


def wait_port(host: str, port: int, timeout_s: float = 120.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        with socket.socket() as probe:
            probe.settimeout(2)
            if probe.connect_ex((host, port)) == 0:
                return True
        time.sleep(2)
    return False


class Services:
    """Started in order, stopped in reverse (also on SIGTERM); each stop only touches what this run started."""

    def __init__(self, root: Path, key: str, log):
        self.root, self.key, self.log = root, key, log
        self.stage = ""
        self.proxy: subprocess.Popen | None = None
        self.container = False
        self.engine, self.env, self.config_digest = "", dict(os.environ), ""

    def start_staging(self) -> None:
        arm = staging.Arm(("PC-1.3",), MODEL, (), STAGING_SETS)
        empty = self.root / "empty_data"
        empty.mkdir(parents=True, exist_ok=True)
        self.stage = f"pc13-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        command = staging.staging_command(sys.executable, ROOT, self.root / "stages", self.stage, empty,
                                          LIVE_LOCAL_CONFIG if LIVE_LOCAL_CONFIG.is_file() else None, arm)
        started = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"the staging copy did not start:\n{started.stdout[-1500:]}{started.stderr[-1500:]}")
        report = json.loads(started.stdout[started.stdout.index("{"):])
        config_path = Path(report["config"])
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        missing = staging.missing_sets(config, STAGING_SETS)
        if missing:
            raise RuntimeError(f"the staging configuration does not hold {missing}")
        self.config_digest = ledger.digest_named([(config_path.name, config_path.read_bytes())])
        self.engine = report["engine"]["url"]
        self.env = {**os.environ, "CARLEGID_CONFIG": str(config_path),
                    "CARLEGID_LOCAL_CONFIG": str(config_path.with_name("settings.local.yaml")),
                    "CARLEGID_STAGING": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.log(f"staging engine {self.engine} ({self.root / 'stages' / self.stage})")

    def start_proxy(self) -> None:
        host, port = PROXY_LISTEN.rsplit(":", 1)
        out = (self.root / "proxy.out").open("a")
        self.proxy = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "bench" / "ollama_openai_proxy.py"),
                                       "--listen", PROXY_LISTEN, "--num-ctx", "32768",
                                       "--log", str(self.root / "proxy.jsonl")], stdout=out, stderr=subprocess.STDOUT)
        if not wait_port(host, int(port), 30):
            raise RuntimeError(f"the proxy does not listen on {PROXY_LISTEN}")
        self.log(f"proxy on {PROXY_LISTEN} (pid {self.proxy.pid})")

    def start_container(self, projects: Path) -> None:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)       # a leftover of this campaign only
        projects.mkdir(parents=True, exist_ok=True)
        os.chmod(projects, 0o777)
        command = ["docker", "run", "-d", "--name", CONTAINER, "-p", f"127.0.0.1:{OH_PORT}:8000",
                   "-e", f"OH_SESSION_API_KEYS_0={self.key}", "-e", "VITE_ENABLE_BROWSER_TOOLS=false",
                   "-v", f"{projects}:{oh.CONTAINER_PROJECTS}", IMAGE]
        started = subprocess.run(command, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"the OpenHands container did not start: {started.stderr[-500:]}")
        self.container = True
        end = time.monotonic() + 300
        while time.monotonic() < end:
            try:
                if httpx.get(f"http://127.0.0.1:{OH_PORT}/openapi.json", timeout=5).status_code == 200:
                    self.log(f"OpenHands on 127.0.0.1:{OH_PORT} ({CONTAINER})")
                    return
            except httpx.HTTPError:
                pass
            time.sleep(3)
        raise RuntimeError("the OpenHands container does not answer")

    def ensure_alive(self, projects: Path) -> None:
        """Before an OpenHands task: the proxy and the container still answer, else started again (logged)."""
        if self.proxy is None or self.proxy.poll() is not None:
            self.log("the proxy had stopped: started again")
            self.start_proxy()
        try:
            alive = httpx.get(f"http://127.0.0.1:{OH_PORT}/openapi.json", timeout=10).status_code == 200
        except httpx.HTTPError:
            alive = False
        if not alive:
            self.log("the OpenHands container did not answer: started again")
            self.start_container(projects)

    def stop(self) -> None:
        if self.container:
            logs = subprocess.run(["docker", "logs", "--tail", "400", CONTAINER], capture_output=True, text=True)
            (self.root / "openhands_container.log").write_text(logs.stdout + logs.stderr, encoding="utf-8")
            subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
            self.container = False
            self.log("OpenHands container removed")
        if self.proxy is not None and self.proxy.poll() is None:
            self.proxy.terminate()
            try:
                self.proxy.wait(15)
            except subprocess.TimeoutExpired:
                self.proxy.kill()
            self.log("proxy stopped")
        self.proxy = None
        if self.stage:
            stopped = subprocess.run([sys.executable, str(ROOT / staging.STAGING_TOOL), "stop", "--root",
                                      str(self.root / "stages"), "--name", self.stage], cwd=ROOT, capture_output=True,
                                     text=True)
            self.log(f"staging copy stopped ({'ok' if stopped.returncode == 0 else stopped.stderr[-300:]})")
            self.stage = ""


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def bench_command(block: list[str], arm: str, label: str, engine: str, root: Path, projects: Path,
                  arms: tuple[str, ...] = ARMS) -> list[str]:
    """run_coding_bench.py for one arm's block. With a lean arm in the plan, both CarlEgid arms name their mode (on /
    off) so the engine's agent.coding_lean_mode never decides; without one the command is as before."""
    command = [sys.executable, str(ROOT / staging.BENCH), "--suite", "v2", *block, "--results-dir",
               str(root / "bench"), "--label", label]
    if arm.startswith("carlegid"):
        lean = ["--coding-lean-mode", "on" if arm == LEAN_ARM else "off"] if LEAN_ARM in arms else []
        return command + ["--model", MODEL, *staging.COMMON, *lean, "--engine", engine, "--allow-busy-gpu",
                          "--work-root", str(root / (f"work_{arm}" if lean else "work"))]
    return command + ["--compare-tool", str(projects), "--tool-name", TOOL_NAME, "--work-root", str(root / "grade")]


class State:
    def __init__(self, path: Path, **fields):
        self.path, self.data = path, {"pid": os.getpid(), "started": datetime.now().isoformat(timespec="seconds"),
                                      **fields}

    def update(self, **fields) -> None:
        self.data.update(fields, updated=datetime.now().isoformat(timespec="seconds"))
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def run_campaign(args, plan: dict, services: Services, log) -> int:
    root, run = args.root, args.run
    projects, meta_dir = root / "openhands" / "projects", root / "openhands" / "openhands_meta"
    plan_blocks = [[args.smoke]] if args.smoke else blocks(plan)
    plan_id, arms, primary = plan["id"], plan_arms(plan), primary_pair(plan)
    with_openhands = "openhands" in arms
    # the task budget: --budget-s (smoke), else the plan's frozen.budget_s (the same cap for both arms), else each
    # task's own time_budget_s
    budget = args.budget_s or plan["frozen"].get("budget_s")
    state = State(root / "state.json", plan=plan_id, run=run, smoke=bool(args.smoke), blocks=plan_blocks)
    chats = staging.LiveChats()
    state.update(phase="waiting for a quiet live CarlEgid")
    if not chats.wait_free(MAX_WAIT_S, log):
        log("not started: a chat is in progress on the live CarlEgid")
        return 3
    digest, image = ollama_digest(MODEL), image_id() if with_openhands else ""
    if digest != plan["frozen"]["digests"]["model"] or (with_openhands and image != plan["frozen"]["openhands_image"]):
        log(f"refused: frozen facts differ (model {digest}, image {image})")
        return 2
    state.update(phase="starting services")
    services.start_staging()
    if with_openhands:
        services.start_proxy()
        services.start_container(projects)
    api = oh.Api(f"http://127.0.0.1:{OH_PORT}", services.key, httpx.Client(timeout=httpx.Timeout(120, connect=10)))
    llm_base = f"http://{PROXY_LISTEN}/v1"
    done: list[str] = []
    analysis: dict = {}
    for index, block in enumerate(plan_blocks):
        for arm in arm_order(index, arms):
            state.update(phase=f"block {index + 1}: {arm}", done=done)
            label = f"{run}-{arm}"
            if arm.startswith("carlegid"):
                command = bench_command(block, arm, label, services.engine, root, projects, arms)
                if budget:
                    command += ["--timeout", str(budget)]
                log(f"bench {label}: {' '.join(command[2:])}")
                code = staging.run_bench(command, ROOT, services.env, chats, MAX_WAIT_S, root / "carlegid.log", log)
                if code != 0:
                    log(f"CarlEgid's bench ended with code {code}")
            else:
                def ready(task) -> None:
                    chats.wait_free(MAX_WAIT_S, log)
                    services.ensure_alive(projects)

                tasks = load_tasks("v2", block)
                oh.run_tasks(tasks, api=api, projects=projects, meta_dir=meta_dir, model=MODEL, llm_base=llm_base,
                             container=CONTAINER, before_task=ready, log=log, budget_s=budget)
                command = bench_command(block, arm, label, "", root, projects)
                with (root / "grading.log").open("a", encoding="utf-8") as out:
                    graded = subprocess.run(command, cwd=ROOT, env=services.env, stdout=out, stderr=subprocess.STDOUT)
                log(f"OpenHands' answers graded (code {graded.returncode})")
        done += block
        rows = merged_rows(root / "bench" / "results.jsonl", run, meta_dir, arms)
        analysis = compare(rows, done, plans.look_confidence(plan), primary)
        if len(arms) > 2:
            analysis["pairs"] = other_pairs(rows, done, plans.look_confidence(plan), primary)
        log(f"look at {len(done)}: {json.dumps(analysis)}")
        state.update(phase=f"block {index + 1} analysed", done=done, analysis=analysis)
        if analysis["resolved"].get("stopped"):
            break
    rows = merged_rows(root / "bench" / "results.jsonl", run, meta_dir, arms)
    described = descriptive(rows, done)
    if args.smoke:
        state.update(phase="smoke done", analysis=analysis, descriptive=described)
        log(f"smoke: {json.dumps(described)}")
        return 0
    stopped_by = "rule" if analysis["resolved"].get("stopped") else "maximum"
    summary = {"comparisons": analysis, "descriptive": described,
               "thresholds_met": thresholds_met(plan, analysis, described),
               "per_task": {task: {arm: bool((rows[arm].get(task) or {}).get("passed")) for arm in arms}
                            for task in done},
               "staging_config_digest": services.config_digest,
               "_run": {"runs_planned": plan["sample"]["n"], "runs_done": len(done), "stopped_by": stopped_by,
                        # complete only when every task run so far has a graded row on both arms
                        "complete": analysis["resolved"].get("n") == len(done)}}
    results = {**summary, "rows": {arm: {task: {key: row.get(key) for key in (*ROW_KEYS, "tokens") if key in row}
                                         for task, row in rows[arm].items()} for arm in arms}}
    models = {MODEL: plan["frozen"]["digests"]["model"],
              **({IMAGE: plan["frozen"]["openhands_image"]} if with_openhands else {})}
    origin = ledger.record(plan_id, run, results, summary, models)
    log(f"recorded {plan_id}/{run} at commit {origin['commit']}: {json.dumps(summary['thresholds_met'])}")
    state.update(phase="recorded", result=str(ledger.PUBLIC / plan_id / f"{run}.json"), commit=origin["commit"])
    return 0


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs the GPU, Docker and Ollama
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run", default="", help="the run id (a plain name)")
    parser.add_argument("--plan", default=PLAN_ID, help="the plan (ca0-reduced, or ca0-1h: about one hour)")
    parser.add_argument("--root", required=True, type=Path, help="working folder (outside every data folder)")
    parser.add_argument("--key-file", required=True, type=Path, help="the OpenHands session key")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock (taken first)")
    parser.add_argument("--staging-lock", default="", help="the staging lock (taken second)")
    parser.add_argument("--smoke", default="", help="one v2 task on both arms, nothing recorded")
    parser.add_argument("--budget-s", type=float, default=None, help="--smoke only: the budget of the task")
    args = parser.parse_args(argv)
    if bool(args.smoke) == bool(args.run):
        parser.error("give --run RUN or --smoke TASK")
    if args.budget_s and not args.smoke:
        parser.error("--budget-s only with --smoke: a run uses its plan's budget (frozen.budget_s, else the task's)")
    args.root = args.root.expanduser().resolve()
    args.run = args.run or f"smoke-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    args.root.mkdir(parents=True, exist_ok=True)
    plan = plans.load(args.plan)
    problems = plans.problems(plan) + [f"unknown arm {arm!r} (known: {', '.join(KNOWN_ARMS)})"
                                       for arm in plan_arms(plan) if arm not in KNOWN_ARMS]
    if problems:
        print(f"the plan has problems: {problems}", file=sys.stderr)
        return 2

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
