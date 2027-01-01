"""
The coding model CarlEgid PROPOSES on Settings > Models and engines (the "coding" row, router.agent_model): another
model that the coding bench measured on THIS computer and that clearly beats the current one. A proposal is only a
record; nothing changes until the owner accepts it (router.agent_model written through the page's guarded path, a
backup of settings.local.yaml first); a dismissed proposal stays hidden until new bench results arrive.

Source: data/bench/results.jsonl, the rows of scripts/bench/run_coding_bench.py, read only when the page asks (never
at start-up) and parsed again only when the file changed (its size and mtime). No results: no proposal, nothing else
read. What counts:
  - a COMPLETE run of the v2 suite: a row for every task of bench/suite_v2 (a filtered or interrupted run does not
    count; a task skipped for a missing toolchain is a row), CarlEgid's own harness (mode "carlegid": not --raw,
    --minimal or another tool's answers), not a block of an A/B plan, one model, one machine;
  - measured on this computer: the rows' hardware (CPU model, threads, RAM, architecture, OS, and the GPU memory when
    the memory planner sees a GPU) is this machine's;
  - per model (resolved_model, else model; ":latest" ignored), its latest such run.

Clearly better (RULE), on the tasks both runs GRADED (paired: not skipped, not invalid, hidden tests run, no engine
error; a --repeat task passes only when every attempt passed, as the bench's gate says):
  - at least MIN_TASKS paired tasks, the same setup (effort, verification, A/B switches) and the same time budget;
  - at least MIN_GAIN more tasks passed, and no more false "done" claims (claimed done, hidden tests failed);
  - the gain is not noise: one-sided exact McNemar (sign) test on the tasks only one of the two passed, p <= ALPHA
    (5 tasks to 0 gives p = 0.031; 6 to 1 gives 0.0625, not enough);
  - its median seconds per task at most MAX_SLOWDOWN times the current one's;
  - the two runs at most MAX_RUN_GAP_DAYS apart (about the same harness on both).
The rows' "gpu_busy" flag does not exclude a task: the bench sets it for any other GPU process, CarlEgid's own
llama-server included, and a busy GPU can only make a model slower, never pass a task it failed.

The candidate must be installed (an Ollama model or a llamacpp.local_models GGUF) and fit this machine: the memory
planner's estimate of its weights + the KV cache of the coding context (the model guide's 32k tokens) within the GPU
memory plus the RAM the planner leaves usable (split between GPU and RAM is allowed, as the model guide's
"too_big" rule; how fast it ran here is the measured median).

    data/coding_model_proposal.json   {"version": 1, "decisions": {"<id>": {"status": "accepted" | "dismissed",
                                       "model", "current", "runs", "at", "by"}}}
The id hashes the two models and their runs, so a new run of either is a new proposal. Versions: no file or an
unreadable one = no decision (rewritten at the next one); a NEWER version is ignored as a whole and never
rewritten; the previous CarlEgid never reads it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import platform
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

KEY = "router.agent_model"              # the setting an accepted proposal writes
SUITE = "v2"
MIN_TASKS = 20
MIN_GAIN = 5
ALPHA = 0.05
MAX_SLOWDOWN = 2.0
MAX_RUN_GAP_DAYS = 30
CODING_CONTEXT = 32768                  # engine/llm/catalogue/model_catalogue.USES["coding"]["min_context"]
LOCAL_SOURCES = ("ollama", "llamacpp")  # installed on this computer (not a remote endpoint, not an importable file)
FILE_NAME = "coding_model_proposal.json"
VERSION = 1
ACCEPTED, DISMISSED = "accepted", "dismissed"
KEEP_DECISIONS = 50
# What a run was measured WITH: two runs compare only when all of these are the same
SETUP = ("effort", "verification", "freeze_memory", "constrained_recovery", "harness_profile", "blueprints",
         "scenario", "switches", "tool_extras", "best_of_n", "best_of_n_budget", "stop_margin_s")
# What a row keeps once read (the rest of a row, its traces and environment, is never held)
KEPT = ("passed", "false_done", "seconds", "time_budget_s", "skipped", "invalid", "check_not_run", "stop_reason",
        "peak_vram_mb", "peak_ram_mb")
INFRA_STOPS = ("error", "read_timeout")
SUITE_DIR = Path(__file__).resolve().parents[2] / "bench" / "suite_v2"

_runs_cache: dict[str, tuple[tuple[int, int], dict[str, "Run"]]] = {}
_suite_cache: dict[str, tuple[int, frozenset[str]]] = {}


# --------------------------------------------------------------------------- #
# The bench's runs
# --------------------------------------------------------------------------- #

@dataclass
class Outcome:
    passed: bool
    false_done: bool
    seconds: float
    budget: Any = None


@dataclass
class Run:
    run: str
    label: str = ""
    model: str = ""
    hardware: dict = field(default_factory=dict)
    setup: tuple = ()
    tasks: dict[str, list[dict]] = field(default_factory=dict)     # task -> its rows (skipped ones included)
    usable: bool = True                  # one model, one machine, one setup, CarlEgid's harness, no A/B plan

    @property
    def when(self) -> datetime | None:
        try:
            return datetime.strptime(self.run[:15], "%Y%m%d_%H%M%S")
        except ValueError:
            return None

    def outcomes(self) -> dict[str, Outcome]:
        """The graded tasks: passed only when every graded attempt passed; false done when any attempt was."""
        found = {}
        for task, rows in self.tasks.items():
            graded = [row for row in rows if graded_row(row)]
            if graded:
                found[task] = Outcome(all(bool(row.get("passed")) for row in graded),
                                      any(bool(row.get("false_done")) for row in graded),
                                      float(statistics.median(float(row.get("seconds") or 0) for row in graded)),
                                      graded[0].get("time_budget_s"))
        return found


def graded_row(row: dict) -> bool:
    """A row that measures the model (scripts/bench/paired_stats.graded_row, the busy-GPU flag aside: docstring)."""
    return not (row.get("skipped") or row.get("invalid") or row.get("check_not_run")
                or row.get("stop_reason") in INFRA_STOPS)


def model_name(name: Any) -> str:
    text = str(name or "").strip()
    return text[:-len(":latest")] if text.endswith(":latest") else text


def _add(runs: dict[str, Run], row: dict) -> None:
    key = str(row.get("run") or "")
    if not key or row.get("suite") != SUITE:
        return
    run = runs.setdefault(key, Run(key, label=str(row.get("label") or "")))
    run.tasks.setdefault(str(row.get("task") or ""), []).append({name: row[name] for name in KEPT if name in row})
    if (row.get("mode") or "carlegid") != "carlegid" or row.get("plan"):
        run.usable = False
    if row.get("skipped"):
        return
    name = model_name(row.get("resolved_model") or row.get("model"))
    hardware = row.get("hardware") if isinstance(row.get("hardware"), dict) else {}
    setup = tuple(json.dumps(row.get(setting), sort_keys=True) for setting in SETUP)
    if not run.model:
        run.model, run.hardware, run.setup = name, hardware, setup
    elif name != run.model or hardware.get("id") != run.hardware.get("id") or setup != run.setup:
        run.usable = False                                 # not one measurement


def read_runs(path: Path) -> dict[str, Run]:
    """The v2 runs of a results.jsonl (cached until the file changes); {} when there is none."""
    try:
        stat = path.stat()
    except OSError:
        return {}
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _runs_cache.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    runs: dict[str, Run] = {}
    marker = f'"{SUITE}"'
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if marker not in line:                     # cheap: only the v2 rows are parsed
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    _add(runs, row)
    except OSError as exc:
        logger.warning("Coding bench results not read (%s): %s", path, exc)
        return {}
    _runs_cache.clear()
    _runs_cache[str(path)] = (stamp, runs)
    return runs


def suite_tasks(folder: Path | None = None) -> frozenset[str]:
    """The v2 suite as this installation ships it ("v2/<id>" of bench/suite_v2/<id>/task.yaml); empty without it."""
    folder = folder or SUITE_DIR
    try:
        stamp = folder.stat().st_mtime_ns
    except OSError:
        return frozenset()
    cached = _suite_cache.get(str(folder))
    if cached and cached[0] == stamp:
        return cached[1]
    tasks = frozenset(f"{SUITE}/{entry.name}" for entry in folder.iterdir() if (entry / "task.yaml").is_file())
    _suite_cache[str(folder)] = (stamp, tasks)
    return tasks


# --------------------------------------------------------------------------- #
# This computer
# --------------------------------------------------------------------------- #

def _cpu_model() -> str:
    """As scripts/bench/bench_identity._cpu_model (the rows' "cpu")."""
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return " ".join(line.split(":", 1)[1].split())
    except OSError:
        pass
    return platform.processor() or platform.machine()


def machine() -> dict[str, Any]:
    """This computer as the bench's hardware fingerprint describes it (the GPU apart: the planner's)."""
    from engine.llm.residency.gpu_memory import query_ram_memory

    total = int(query_ram_memory().get("total_mb") or 0)
    return {"cpu": _cpu_model(), "threads": os.cpu_count(), "ram_gb": round(total / 1024) if total else None,
            "arch": platform.machine(), "os": platform.system()}


def same_machine(hardware: dict, here: dict) -> bool:
    if not isinstance(hardware, dict) or not hardware.get("id"):
        return False                                      # an older row without a fingerprint: not known
    if any(hardware.get(key) != here.get(key) for key in ("cpu", "threads", "arch", "os")):
        return False
    ram, mine = hardware.get("ram_gb"), here.get("ram_gb")
    return isinstance(ram, (int, float)) and isinstance(mine, (int, float)) and abs(ram - mine) <= 1


def same_gpu(hardware: dict, gpu: Any) -> bool:
    """The rows' GPU memory is this one's (not checked when the planner sees no GPU: no NVIDIA tool here)."""
    if gpu is None or not getattr(gpu, "available", False):
        return True
    listed = sum(int(item.get("memory_mb") or 0) for item in hardware.get("gpus") or [] if isinstance(item, dict))
    total = int(getattr(gpu, "total_mb", 0) or 0)
    return abs(listed - total) <= max(256, total * 0.02)


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def sign_test(only_candidate: int, only_current: int) -> float:
    """One-sided exact McNemar test: P(X >= only_candidate), X ~ Binomial(discordant, 1/2); 1.0 without any."""
    total = only_candidate + only_current
    if total == 0:
        return 1.0
    return sum(math.comb(total, k) for k in range(only_candidate, total + 1)) / 2 ** total


def _side(run: Run, outcomes: list[Outcome]) -> dict[str, Any]:
    when = run.when
    peaks = {name: max((int(row.get(name) or 0) for rows in run.tasks.values() for row in rows), default=0) or None
             for name in ("peak_vram_mb", "peak_ram_mb")}
    return {"model": run.model, "run": run.run, "label": run.label,
            "measured_at": when.strftime("%Y-%m-%d") if when else "", "tasks": len(outcomes),
            "passed": sum(item.passed for item in outcomes), "false_done": sum(item.false_done for item in outcomes),
            "median_s": round(statistics.median(item.seconds for item in outcomes), 1), **peaks}


def compare(current: Run, candidate: Run) -> dict[str, Any] | None:
    """The candidate's comparison with the current model when it is clearly better (RULE above), else None."""
    if current.setup != candidate.setup or current.when is None or candidate.when is None:
        return None
    if abs((candidate.when - current.when).total_seconds()) > MAX_RUN_GAP_DAYS * 86400:
        return None
    mine, theirs = current.outcomes(), candidate.outcomes()
    paired = sorted(set(mine) & set(theirs))
    if len(paired) < MIN_TASKS or any(mine[task].budget != theirs[task].budget for task in paired):
        return None
    before, after = _side(current, [mine[t] for t in paired]), _side(candidate, [theirs[t] for t in paired])
    only_candidate = sum(1 for t in paired if theirs[t].passed and not mine[t].passed)
    only_current = sum(1 for t in paired if mine[t].passed and not theirs[t].passed)
    p_value = sign_test(only_candidate, only_current)
    if after["passed"] - before["passed"] < MIN_GAIN or after["false_done"] > before["false_done"] or p_value > ALPHA:
        return None
    if before["median_s"] > 0 and after["median_s"] > before["median_s"] * MAX_SLOWDOWN:
        return None
    return {"suite": SUITE, "tasks": len(paired), "only_candidate": only_candidate, "only_current": only_current,
            "p_value": round(p_value, 6), "current": before, "candidate": after}


def proposal_id(current: Run, candidate: Run) -> str:
    text = "|".join((current.model, current.run, candidate.model, candidate.run))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def candidates(runs: dict[str, Run], current: str, installed: set[str], suite: frozenset[str],
               here: dict) -> list[tuple[Run, Run, dict]]:
    """(current run, candidate run, comparison) of every installed model clearly better, best first."""
    if not suite:
        return []
    latest: dict[str, Run] = {}
    for run in runs.values():
        if run.usable and run.model and run.when and suite <= set(run.tasks) and same_machine(run.hardware, here):
            if run.model not in latest or run.when > latest[run.model].when:
                latest[run.model] = run
    mine = latest.get(model_name(current))
    if mine is None:
        return []
    found = []
    for name, run in latest.items():
        if name == mine.model or name not in installed:
            continue
        compared = compare(mine, run)
        if compared is not None:
            found.append((mine, run, compared))
    found.sort(key=lambda item: (-item[2]["candidate"]["passed"], item[2]["candidate"]["false_done"],
                                 item[2]["candidate"]["median_s"]))
    return found


# --------------------------------------------------------------------------- #
# Fit, and the proposal of the page
# --------------------------------------------------------------------------- #

async def fit_here(services: ModelAccess, info: Any) -> dict[str, Any] | None:
    """Where the model would run on this computer (gpu / split / cpu, "" = not estimated); None = too big."""
    from engine.llm.residency.gpu_memory import query_ram_memory
    from engine.llm.residency.memory_planner import RAM_RESERVE_MB, RAM_RESERVE_RATIO

    planner = getattr(services, "memory_planner", None)
    gpu = await planner.gpu() if planner is not None else None
    gpu_mb = int(gpu.total_mb) if gpu is not None and gpu.available else 0
    ram = int(query_ram_memory().get("total_mb") or 0)
    ram_mb = int(max(0.0, ram - max(RAM_RESERVE_MB, ram * RAM_RESERVE_RATIO)))
    needed = 0
    if planner is not None and getattr(info, "size_bytes", None):
        try:
            needed = int((await planner.fit_estimate(info, CODING_CONTEXT)).get("needed_mb") or 0)
        except Exception as exc:                          # an estimate: the run on this computer already says it ran
            logger.debug("Fit of %s not estimated: %s", getattr(info, "name", info), exc)
    if needed and ram and needed > gpu_mb + ram_mb:
        return None
    where = "" if not needed else ("gpu" if gpu_mb and needed <= gpu_mb else ("split" if gpu_mb else "cpu"))
    return {"where": where, "needed_mb": needed, "gpu_mb": gpu_mb, "ram_mb": ram_mb}


def results_file(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "bench" / "results.jsonl"


async def proposal(services: ModelAccess, installed: dict[str, Any] | None, coding: str) -> dict[str, Any] | None:
    """The page's coding model proposal (None: none, or not knowable now). `installed`: the registry's models by
    name (None = the list was not read); `coding`: the coding row's model."""
    settings = services.settings
    router = getattr(settings, "router", None)
    if router is None or not router.enabled or not coding or coding != str(router.agent_model or ""):
        return None                                      # the coding row is not router.agent_model
    path = results_file(settings)
    if installed is None or not path.is_file():
        return None
    local = {model_name(name): (name, info) for name, info in installed.items()
             if getattr(info, "source", "ollama") in LOCAL_SOURCES}
    found = await asyncio.to_thread(lambda: candidates(read_runs(path), coding, set(local), suite_tasks(), machine()))
    if not found:
        return None
    planner = getattr(services, "memory_planner", None)
    gpu = await planner.gpu() if planner is not None else None
    decided = await asyncio.to_thread(decisions, settings.paths.data_dir)
    for mine, run, compared in found:
        ident = proposal_id(mine, run)
        if ident in decided or not same_gpu(mine.hardware, gpu) or not same_gpu(run.hardware, gpu):
            continue
        name, info = local[run.model]
        fit = await fit_here(services, info)
        if fit is None:
            continue
        return {"id": ident, "key": KEY, "model": name, **compared, "fit": fit}
    return None


# --------------------------------------------------------------------------- #
# The owner's answers
# --------------------------------------------------------------------------- #

def _load(data_dir: Path | str) -> tuple[dict[str, Any], bool]:
    """(the file in the current shape, whether this version may write it)."""
    empty = {"version": VERSION, "decisions": {}}
    path = Path(data_dir) / FILE_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty, True
    except (OSError, ValueError) as exc:
        logger.warning("%s not read: %s", path, exc)
        return empty, True
    if not isinstance(raw, dict):
        return empty, True
    version = raw.get("version")
    if isinstance(version, int) and version > VERSION:
        return empty, False                              # a newer CarlEgid's file: ignored, never rewritten
    kept = raw.get("decisions") if isinstance(raw.get("decisions"), dict) else {}
    decided = {str(key): value for key, value in kept.items()
               if isinstance(value, dict) and value.get("status") in (ACCEPTED, DISMISSED)}
    return {**raw, "version": VERSION, "decisions": decided}, True


def decisions(data_dir: Path | str) -> set[str]:
    """The ids of the proposals the owner answered (accepted or dismissed)."""
    return set(_load(data_dir)[0]["decisions"])


def decide(data_dir: Path | str, found: dict[str, Any], status: str, user: str) -> bool:
    """Records the owner's answer to a proposal; False when this version may not (or could not) write the file."""
    from engine.core.atomic_write import atomic_write

    data, writable = _load(data_dir)
    if not writable or status not in (ACCEPTED, DISMISSED):
        return False
    data["decisions"][found["id"]] = {"status": status, "model": found["model"], "current": found["current"]["model"],
                                      "runs": [found["current"]["run"], found["candidate"]["run"]],
                                      "at": time.time(), "by": user}
    newest = sorted(data["decisions"].items(), key=lambda item: item[1].get("at") or 0)[-KEEP_DECISIONS:]
    data["decisions"] = dict(newest)
    path = Path(data_dir) / FILE_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
    except OSError as exc:                                # an accepted model stays accepted: only the record is lost
        logger.warning("%s not written: %s", path, exc)
        return False
    return True


__all__ = ["ACCEPTED", "DISMISSED", "KEY", "Run", "candidates", "compare", "decide", "decisions", "fit_here",
           "proposal", "read_runs", "same_machine", "sign_test", "suite_tasks"]
