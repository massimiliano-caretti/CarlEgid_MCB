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
Reused arms: reuse_arms (plan) or --reuse ARM=RECORD take an arm's rows from a recorded run instead of running it, only
when every frozen identity matches (coding_vs_openhands_reuse.py; refused naming each differing field); recorded with
its source and "not paired in time". --live ARM runs a plan-reused arm.

Fairness (docs/BENCH_OPENHANDS.md): both arms are graded on the working copy as it was at the cap (cap_snapshot.py:
what an arm writes after it is put back and listed, writes_after_cap); with frozen.num_ctx both start from that
context (CarlEgid: the staging engine's context choice for the model; OpenHands: the proxy's --num-ctx) and each
grows it only when a prompt does not fit; every call's num_ctx, prompt-reading and decoding seconds are recorded for
both (CarlEgid: its turn traces; OpenHands: the proxy's log), and the proxy keeps OpenHands' trajectory (bounded
request / answer bodies, DIR/proxy_bodies.jsonl).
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
import yaml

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
    ARMS, ROW_KEYS, compare, descriptive, merged_rows, openhands_meta, other_pairs, proxy_calls, rows_of, slow_decode,
    thresholds_met)
import coding_vs_openhands_reuse as reuse  # noqa: E402
from coding_vs_openhands_plan import (  # noqa: E402,F401 - split by size; the names stay importable from here
    CARLEGID_GRACE_S, CONTEXT_CHOICES, DEFAULT_NUM_CTX, IMAGE, LEAN_ARM, MINIMAL_ARM, MODEL, OLLAMA_URL, OPENHANDS_ENV,
    OWNER_LIMIT_S, PLAN_SUITES, SET_ITEM, STAGING_SETS, START_S, TOOL_NAME, arm_order, block_sizes, blocks, estimate,
    first_tasks, fitting_tasks, format_estimate, plan_arm_sets, plan_arms, plan_extra_models, plan_num_ctx, plan_reuse,
    plan_sets, plan_suite, primary_pair, restarts)

PLAN_ID = "ca0-reduced"
KNOWN_ARMS = ("carlegid", LEAN_ARM, MINIMAL_ARM, "openhands")     # and carlegid_<name> (frozen.carlegid_arms)
CONTAINER = "pc13-openhands"
OH_PORT = 8799                          # 8797 is Strata's in the live configuration
PROXY_LISTEN = "172.17.0.1:11435"       # Docker's bridge gateway: containers and this machine only
LIVE_LOCAL_CONFIG = Path.home() / "PYTHON CODE" / "CarlEgid_MCB" / "config" / "settings.local.yaml"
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
        self.sets: tuple[str, ...] | None = None          # the extra settings the running staging copy holds
        self.starts = 0

    def start_staging(self, extra_sets: tuple[str, ...] = ()) -> None:
        sets = (*STAGING_SETS, *extra_sets)                # frozen.carlegid_sets: the plan's settings under trial
        arm = staging.Arm(("PC-1.3",), MODEL, (), sets)
        empty = self.root / "empty_data"
        empty.mkdir(parents=True, exist_ok=True)
        self.stage = f"pc13-{datetime.now().strftime('%Y%m%d_%H%M%S')}" + (f"-{self.starts}" if self.starts else "")
        self.starts += 1
        command = staging.staging_command(sys.executable, ROOT, self.root / "stages", self.stage, empty,
                                          LIVE_LOCAL_CONFIG if LIVE_LOCAL_CONFIG.is_file() else None, arm)
        started = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"the staging copy did not start:\n{started.stdout[-1500:]}{started.stderr[-1500:]}")
        report = json.loads(started.stdout[started.stdout.index("{"):])
        config_path = Path(report["config"])
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        missing = staging.missing_sets(config, sets)
        if missing:
            raise RuntimeError(f"the staging configuration does not hold {missing}")
        self.config_digest = ledger.digest_named([(config_path.name, config_path.read_bytes())])
        self.engine, self.sets = report["engine"]["url"], tuple(extra_sets)
        self.env = {**os.environ, "CARLEGID_CONFIG": str(config_path),
                    "CARLEGID_LOCAL_CONFIG": str(config_path.with_name("settings.local.yaml")),
                    "CARLEGID_STAGING": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.log(f"staging engine {self.engine} ({self.root / 'stages' / self.stage})")

    def start_proxy(self, num_ctx: int = DEFAULT_NUM_CTX) -> None:
        host, port = PROXY_LISTEN.rsplit(":", 1)
        self.num_ctx = num_ctx
        out = (self.root / "proxy.out").open("a")
        self.proxy = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "bench" / "ollama_openai_proxy.py"),
                                       "--listen", PROXY_LISTEN, "--num-ctx", str(num_ctx),
                                       "--log", str(self.root / "proxy.jsonl"),
                                       "--bodies", str(self.root / "proxy_bodies.jsonl")],
                                      stdout=out, stderr=subprocess.STDOUT)
        if not wait_port(host, int(port), 30):
            raise RuntimeError(f"the proxy does not listen on {PROXY_LISTEN}")
        self.log(f"proxy on {PROXY_LISTEN} (pid {self.proxy.pid})")

    def set_context(self, num_ctx: int) -> None:
        """The staging engine starts the model's context from num_ctx, as the proxy does for OpenHands."""
        response = httpx.post(f"{self.engine}/api/models/context", json={"model": MODEL, "context": num_ctx},
                              timeout=30)
        response.raise_for_status()
        self.log(f"staging context of {MODEL}: {num_ctx}")

    def start_container(self, projects: Path) -> None:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)       # a leftover of this campaign only
        projects.mkdir(parents=True, exist_ok=True)
        os.chmod(projects, 0o777)
        command = ["docker", "run", "-d", "--name", CONTAINER, "-p", f"127.0.0.1:{OH_PORT}:8000",
                   "-e", f"OH_SESSION_API_KEYS_0={self.key}", *(item for env in OPENHANDS_ENV for item in ("-e", env)),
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
            self.start_proxy(getattr(self, "num_ctx", DEFAULT_NUM_CTX))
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
        self.stop_staging()

    def restage(self, extra_sets: tuple[str, ...], num_ctx: int | None) -> None:
        """The staging copy with another CarlEgid arm's settings (frozen.carlegid_arms): stopped, started again with
        an empty data folder of its own, its context set as at the start."""
        if self.sets == tuple(extra_sets):
            return
        self.stop_staging()
        self.start_staging(extra_sets)
        if num_ctx:
            self.set_context(num_ctx)

    def stop_staging(self) -> None:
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
                  arms: tuple[str, ...] = ARMS, keep_measures: bool = True, suite: str = "v2") -> list[str]:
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
        return command + ["--model", MODEL, "--minimal", "--ollama", OLLAMA_URL, "--allow-busy-gpu",
                          "--work-root", str(root / "work_minimal")]
    if arm.startswith("carlegid"):
        lean = ["--coding-lean-mode", "on" if arm == LEAN_ARM else "off"] if LEAN_ARM in arms else []
        own = lean or sum(name.startswith("carlegid") for name in arms) > 1      # one working folder per arm
        return command + ["--model", MODEL, *staging.COMMON, *lean, "--engine", engine, "--allow-busy-gpu",
                          "--work-root", str(root / (f"work_{arm}" if own else "work")), "--grade-at-cap",
                          *(["--keep-measures"] if keep_measures else [])]
    return command + ["--compare-tool", str(projects), "--tool-name", TOOL_NAME, "--work-root", str(root / "grade")]


class State:
    def __init__(self, path: Path, **fields):
        self.path, self.data = path, {"pid": os.getpid(), "started": datetime.now().isoformat(timespec="seconds"),
                                      **fields}

    def update(self, **fields) -> None:
        self.data.update(fields, updated=datetime.now().isoformat(timespec="seconds"))
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


QUIET_WAIT_S = 600.0


def ollama_quiet(limit_s: float, log, poll_s: float = 10.0, probe=foreign_requests) -> bool:
    """No other program has a request in Ollama (live 2026-12-13: another application kept qwen3.5:4b busy and the
    staging copy, waiting its turn, spent each task's whole budget with no token, while OpenHands would not have
    waited). Waits up to `limit_s`; True when quiet or when it cannot be told."""
    started = time.monotonic()
    while True:
        clients = probe("http://127.0.0.1:11434")
        if not clients:
            return True
        if time.monotonic() - started >= limit_s:
            return False
        log(f"waiting: {', '.join(f'{c.name} (pid {c.pid})' for c in clients[:3])} is asking Ollama something")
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
    return {arm: reuse.arm_identity(plan, arm, commit=commit, local_config=local, live=facts) for arm in plan_arms(plan)}


def run_campaign(args, plan: dict, services: Services, log) -> int:
    root, run = args.root, args.run
    projects, meta_dir = root / "openhands" / "projects", root / "openhands" / "openhands_meta"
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
    state = State(root / "state.json", plan=plan_id, run=run, smoke=bool(args.smoke), blocks=plan_blocks,
                  reused=sorted(records))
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
    first = next((arm for arm in arm_order(0, live_arms) if arm in arm_sets), None)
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
    config_digests: dict[str, str] = {}
    for index, block in enumerate(plan_blocks):
        for arm in arm_order(index, live_arms):
            state.update(phase=f"block {index + 1}: {arm}", done=done)
            label = f"{run}-{arm}"
            if arm.startswith("carlegid") or arm == MINIMAL_ARM:
                if arm in arm_sets:                     # this arm's settings (frozen.carlegid_arms): a new copy
                    services.restage(arm_sets[arm], num_ctx)
                    config_digests[arm] = services.config_digest
                command = bench_command(block, arm, label, services.engine, root, projects, arms,
                                        keep_measures=plan["frozen"].get("keep_measures", True) is not False,
                                        suite=plan_suite(plan))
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

                tasks = load_tasks(plan_suite(plan), block)
                oh.run_tasks(tasks, api=api, projects=projects, meta_dir=meta_dir, model=MODEL, llm_base=llm_base,
                             container=CONTAINER, before_task=ready, log=log, budget_s=budget, grade_at_cap=True)
                command = bench_command(block, arm, label, "", root, projects, suite=plan_suite(plan))
                with (root / "grading.log").open("a", encoding="utf-8") as out:
                    graded = subprocess.run(command, cwd=ROOT, env=services.env, stdout=out, stderr=subprocess.STDOUT)
                log(f"OpenHands' answers graded (code {graded.returncode})")
        done += block
        rows = reuse.overlay(merged_rows(root / "bench" / "results.jsonl", run, meta_dir, arms, root / "proxy.jsonl"),
                             reused, arms)
        analysis = compare(rows, done, plans.look_confidence(plan), primary)
        if len(arms) > 2:
            analysis["pairs"] = other_pairs(rows, done, plans.look_confidence(plan), primary)
        at_look = args.smoke or len(done) in plan["stopping"]["looks"]      # a run stops only at a look
        log(f"{'look' if at_look else 'block (not a look: no stop)'} at {len(done)}: {json.dumps(analysis)}")
        state.update(phase=f"block {index + 1} analysed", done=done, analysis=analysis)
        if analysis["resolved"].get("stopped") and at_look:
            break
    rows = reuse.overlay(merged_rows(root / "bench" / "results.jsonl", run, meta_dir, arms, root / "proxy.jsonl"),
                         reused, arms)
    described = descriptive(rows, done)
    if args.smoke:
        state.update(phase="smoke done", analysis=analysis, descriptive=described)
        log(f"smoke: {json.dumps(described)}")
        return 0
    stopped_by = "rule" if analysis["resolved"].get("stopped") and len(done) in plan["stopping"]["looks"] \
        else "maximum"
    claims = bench_claims.claims_report({arm: {task: row for task, row in rows[arm].items() if task in done}
                                         for arm in arms})
    log(bench_claims.format_claims(claims))
    starved = slow_decode(rows, done)
    if any(starved["tasks"].values()):
        log(f"FAIRNESS: tasks written below half the median speed ({starved['median_tokens_per_s']} tokens/s), their "
            f"outcome is not a measure of the harness: {json.dumps(starved['tasks'])}")
    summary = {"comparisons": analysis, "descriptive": described, "claims": claims,
               "thresholds_met": thresholds_met(plan, analysis, described),
               "per_task": {task: {arm: bool((rows[arm].get(task) or {}).get("passed")) for arm in arms}
                            for task in done},
               "staging_config_digest": services.config_digest,
               "fairness": {"num_ctx_start": num_ctx or None, "proxy_num_ctx": num_ctx or DEFAULT_NUM_CTX,
                            "grade_at_cap": True, "budget_s": budget, "slow_decode": slow_decode(rows, done)},
               "arm_identity": identity,
               "_run": {"runs_planned": plan["sample"]["n"], "runs_done": len(done), "stopped_by": stopped_by,
                        # complete only when every task run so far has a graded row on both arms
                        "complete": analysis["resolved"].get("n") == len(done)}}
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
    except ValueError as exc:
        return [str(exc)]
    return [f"unknown arm {arm!r} (known: {', '.join(KNOWN_ARMS)}, or carlegid_<name> in frozen.carlegid_arms)"
            for arm in plan_arms(plan) if arm not in KNOWN_ARMS and arm not in sets]


def dry_run(plan: dict, records: dict, max_tasks: int | None) -> str:
    """The plan's length with the arms it reuses left out (what fits the owner's limit when it does not), and for
    each reused arm whose record is given, its identity checked now (Ollama's version and the machine: at the start)."""
    cut = first_tasks(plan, max_tasks)
    found = estimate(cut, reused=tuple(records))
    if found["longest_s"] > OWNER_LIMIT_S:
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
    args = parser.parse_args(argv)
    if args.dry_run:
        plan = plans.load(args.plan)
        if plan_problems(plan):
            print(plan_problems(plan))
            return 0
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
