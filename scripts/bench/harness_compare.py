"""
A reproducible comparison of the harness profiles minimal / lean / full on the coding benchmark: paired tasks and
seeds, a recorded environment, a held-out split kept away from tuning, and explicit statistical uncertainty. The
same protocol compares the agent switches of I220 (arms ledger_off / evidence_ledger / task_ledger / debug_gate: the
full profile with agent.evidence_ledger / task_ledger / debug_experiment_gate set by each turn's request, so the
settings, their hash and the frozen manifest stay the same for every arm).

  plan     python scripts/bench/harness_compare.py plan --name hc1 --suite micro --model qwen3-coder:30b --seeds 3
           splits the tasks into dev (for tuning) and held-out (for the decision) by category, deterministically
           from --split-seed (a stratified split: each category's tasks ordered by a hash of seed + task, the first
           --heldout-share of them held out), fixes the arms, the seeds and the block order (every seed runs every
           arm on the SAME tasks; the order of the arms is a seeded permutation per seed, to spread cache and
           temperature effects) and prints the dev commands. Written to data/bench/compare/<name>/plan.json.
           --heldout-share 1: nothing is tuned (every task held out, no dev command: freeze at once). --control ARM:
           the report compares every other arm with it only (k - 1 pairs instead of k (k - 1) / 2, a lighter Holm).
           --engine URL / --results-dir DIR: every block talks to that engine (a staging copy) and writes there.
  power   python scripts/bench/harness_compare.py power --tasks 8,16,32 --seeds 1,2,3 --comparisons 3
           before a plan: per tasks x seeds, the smallest pass-rate difference the report can call significant
           (exact McNemar at the task level, Holm over --comparisons pairs, power --power) and the expected
           half-width of the pass-difference interval (the margin such a run can rule out), under the explicit
           model of scripts/bench/paired_stats.py (--base pass rate, --flip seed noise, --harm swapped tasks).
  freeze   python scripts/bench/harness_compare.py freeze --name hc1
           the end of tuning: records the environment manifest (harness hashes of the engine / settings /
           instruction packs / system prompt, git commit, model + Ollama digest, Ollama version, hardware, Python,
           OS) and prints the held-out commands. Held-out rows recorded before the freeze are "peeked" (listed,
           and the verdict is withheld while there are any). Freeze and run under the same CARLEGID_CONFIG (the
           settings hash of the manifest must be the one the blocks record).
  run      python scripts/bench/harness_compare.py run --name hc1 [--dry-run] [--max-minutes 200]
           the blocks of a frozen plan made with --engine (a staging copy) and --results-dir, one task per bench
           process in the plan's order: resumable (a unit with a graded row is never run again), it waits while the
           owner's CarlEgid has a chat turn (GET /api/chat-active/all, read only) and stops a task when one starts
           (the task runs again later); exit 0 done, 2 the bench refused (busy GPU, no engine), 3 a live chat lasted
           longer than --max-wait-s, 4 the time cap (the same command resumes). --dry-run: each block with --list.
  report   python scripts/bench/harness_compare.py report --name hc1 [--split heldout|dev] [--out FILE] [--json FILE]
           reads the plan's results.jsonl (the rows the blocks wrote with --plan), and per arm: pass rate with its
           Wilson interval, median / p90 seconds of every graded attempt (failures and timeouts included), cost per
           accepted solution (all seconds / passes) with a task-cluster bootstrap interval, tokens per accepted
           solution, false "done" claims, seconds per phase per accepted solution (rows with "phases"); per pair of
           arms: the paired bootstrap of the pass-rate difference, the time ratio and the cost ratio
           (scripts/bench/paired_stats.py), the exact McNemar test at the task level with Holm's correction, and
           a verdict that says "no significant difference" when the intervals include no effect. Decisions use
           Bonferroni-adjusted intervals (confidence 1 - alpha / pairs); a pass-rate difference is significant
           only when its interval excludes 0 AND the Holm-adjusted McNemar p is below alpha (0.05: owner decision
           2026-10-29). The dev split is reported as development numbers only (never a verdict). Per category:
           pass rates, descriptive only. I220 arms: the units where the switch acted, and the seed noise per arm
           (the --flip of the next power computation).

Rows: infrastructure failures (invalid run, hidden tests not run, engine error, other GPU jobs) and skipped tasks
are counted apart and left out of the pairs; a (task, seed) pairs only when every compared arm has a graded row.
The environment must be the same across the arms and equal to the frozen manifest, else the report says NOT
COMPARABLE and gives no verdict. The runs need the GPU; only `run` starts them, on the plan's staging engine.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import platform
import random
import shlex
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness_compare_power as hpower  # noqa: E402
import paired_stats as ps  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_DIR / "data" / "bench"
ARMS = ("minimal", "lean", "full", "ledger_off", "evidence_ledger", "task_ledger", "debug_gate")


def _switch_flags(evidence: str, task: str, gate: str) -> list[str]:
    """I220 arms: the full profile (the ledgers and the gate do nothing in a lean turn) with the three switches set
    explicitly in every request, whatever the settings say."""
    return ["--harness-profile", "full", "--evidence-ledger", evidence, "--task-ledger", task,
            "--debug-experiment-gate", gate]


ARM_FLAGS = {"minimal": ["--minimal"], "lean": ["--harness-profile", "lean"], "full": ["--harness-profile", "full"],
             "ledger_off": _switch_flags("off", "off", "off"), "evidence_ledger": _switch_flags("on", "off", "off"),
             "task_ledger": _switch_flags("off", "on", "off"), "debug_gate": _switch_flags("off", "off", "note")}
SPLITS = ("dev", "heldout")
INFRA_STOPS = {"error", "read_timeout"}
ENV_FIELDS = ("harness", "settings", "instruction_packs", "system_prompt", "git_commit", "model", "model_digest",
              "ollama_version", "hardware")
RUN_FORMAT = "%Y%m%d_%H%M%S"


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #

def _rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode("utf-8")).hexdigest()


def split_tasks(tasks: list[tuple[str, str]], share: float, seed: int) -> dict[str, list[str]]:
    """{dev, heldout} task keys: per category, ordered by hash(seed, key), the first ceil-free share held out (each
    category with two tasks or more gives at least one to each side)."""
    by_category: dict[str, list[str]] = {}
    for key, category in tasks:
        by_category.setdefault(category or "-", []).append(key)
    split: dict[str, list[str]] = {"dev": [], "heldout": []}
    if share >= 1:                                      # nothing tuned: every task is held out
        return {"dev": [], "heldout": sorted(key for keys in by_category.values() for key in keys)}
    for category in sorted(by_category):
        keys = sorted(by_category[category], key=lambda k: _rank(seed, k))
        held = round(len(keys) * share)
        if len(keys) >= 2:
            held = min(max(held, 1), len(keys) - 1)
        split["heldout"] += keys[:held]
        split["dev"] += keys[held:]
    return {name: sorted(keys) for name, keys in split.items()}


def block_order(arms: list[str], seeds: int, seed: int) -> list[dict]:
    """Every seed runs every arm; the arms of a seed in a seeded random order."""
    rng = random.Random(seed)
    blocks = []
    for number in range(1, seeds + 1):
        order = list(arms)
        rng.shuffle(order)
        blocks += [{"seed": number, "arm": arm} for arm in order]
    return blocks


def block_args(plan: dict, block: dict, tasks: list[str], split: str) -> list[str]:
    """The arguments of run_coding_bench.py for one block (arm x seed) on `tasks`."""
    bench = plan["bench"]
    args = ["--suite", bench["suite"]]
    for key in tasks:
        args += ["--task", key]
    args += ["--model", bench["model"], "--effort", bench["effort"]]
    if bench.get("verification"):
        args += ["--verification-level", bench["verification"]]
    if bench.get("timeout_scale") not in (None, 1.0):
        args += ["--timeout-scale", str(bench["timeout_scale"])]
    if bench.get("engine"):                             # a staging copy, never the owner's CarlEgid
        args += ["--engine", bench["engine"]]
    if bench.get("results_dir"):
        args += ["--results-dir", bench["results_dir"]]
    args += ARM_FLAGS[block["arm"]]
    args += ["--label", f"{plan['name']}-{split}-{block['arm']}", "--plan", plan["name"], "--plan-arm",
             block["arm"], "--plan-seed", str(block["seed"])]
    return args


def commands(plan: dict, split: str) -> list[str]:
    """The run_coding_bench.py command of every block of `split`, in order."""
    tasks = plan["tasks"][split]
    if not tasks:                                       # never a command without --task: it would run every task
        return []
    return [shlex.join(["python", "scripts/bench/run_coding_bench.py", *block_args(plan, block, tasks, split)])
            for block in plan["blocks"]]


def results_path(plan: dict, override: str | None = None) -> Path:
    """The results.jsonl the plan's blocks write (--results-dir of the plan, else data/bench)."""
    if override:
        return Path(override)
    folder = plan.get("bench", {}).get("results_dir")
    return (Path(folder) if folder else RESULTS_DIR) / "results.jsonl"


def make_plan(name: str, tasks: list[tuple[str, str]], arms: list[str], seeds: int, share: float, split_seed: int,
              bench: dict, control: str | None = None) -> dict:
    plan = {"name": name, "created": datetime.now().strftime(RUN_FORMAT), "arms": list(arms), "seeds": seeds,
            "split_seed": split_seed, "heldout_share": share, "tasks": split_tasks(tasks, share, split_seed),
            "blocks": block_order(arms, seeds, split_seed), "bench": bench, "frozen": None}
    if control:
        plan["control"] = control
    return plan


def compared_pairs(plan: dict) -> list[tuple[str, str]]:
    """Every pair of arms, or (control, arm) for every other arm when the plan names a control."""
    arms, control = plan["arms"], plan.get("control")
    if control in arms:
        return [(control, arm) for arm in arms if arm != control]
    return list(itertools.combinations(arms, 2))


# --------------------------------------------------------------------------- #
# Environment manifest
# --------------------------------------------------------------------------- #

def environment(model: str, harness: Callable[[], dict], hardware: Callable[[], dict],
                ollama: Callable[[str], dict]) -> dict:
    """The fixed environment of the evaluation (probes injectable: the tests pass fakes)."""
    version, machine, facts = harness() or {}, hardware() or {}, ollama(model) or {}
    return {"harness": version.get("hash"), "settings": version.get("settings"),
            "instruction_packs": version.get("instruction_packs"), "system_prompt": version.get("system_prompt"),
            "git_commit": version.get("git_commit"), "model": model, "model_digest": facts.get("model_digest"),
            "ollama_version": facts.get("ollama_version"), "hardware": machine.get("id"),
            "hardware_detail": machine, "python": platform.python_version(), "os": platform.platform(),
            "at": datetime.now().strftime(RUN_FORMAT)}


def live_environment(model: str) -> dict:
    """The real probes (no model call: hashes of files, nvidia-smi, Ollama's /api/version and /api/tags)."""
    from bench_identity import hardware_fingerprint
    from coding_bench_env import _ollama_url, harness_version, ollama_facts

    url = _ollama_url()
    return environment(model, harness_version, hardware_fingerprint, lambda m: ollama_facts(url, m))


def row_environment(row: dict) -> dict:
    harness = row.get("harness") if isinstance(row.get("harness"), dict) else {}
    hardware = row.get("hardware") if isinstance(row.get("hardware"), dict) else {}
    return {"harness": harness.get("hash"), "settings": harness.get("settings"),
            "instruction_packs": harness.get("instruction_packs"), "system_prompt": harness.get("system_prompt"),
            "git_commit": harness.get("git_commit"), "model": row.get("resolved_model") or row.get("model"),
            "model_digest": row.get("model_digest"), "ollama_version": row.get("ollama_version"),
            "hardware": hardware.get("id")}


def environment_problems(rows: list[dict], frozen: dict | None) -> list[str]:
    """Fields that differ between the rows, or from the frozen manifest (a field unknown on a side is skipped)."""
    problems = []
    for field in ENV_FIELDS:
        values = {row_environment(r)[field] for r in rows} - {None}
        if len(values) > 1:
            problems.append(f"{field} differs between the rows: {', '.join(sorted(map(str, values)))}")
        elif values and frozen and frozen.get(field) is not None and frozen[field] not in values:
            problems.append(f"{field} is {next(iter(values))}, the frozen manifest has {frozen[field]}")
    return problems


# --------------------------------------------------------------------------- #
# Rows -> units
# --------------------------------------------------------------------------- #

def classify(row: dict) -> str:
    """graded | infra | skipped."""
    if row.get("skipped"):
        return "skipped"
    if row.get("invalid") or row.get("check_not_run") or row.get("gpu_busy") or row.get("stop_reason") in INFRA_STOPS:
        return "infra"
    return "graded"


def plan_rows(rows: list[dict], plan: dict, split: str) -> list[dict]:
    tasks = set(plan["tasks"][split])
    return [r for r in rows if isinstance(r.get("plan"), dict) and r["plan"].get("id") == plan["name"]
            and r.get("task") in tasks and r["plan"].get("arm") in plan["arms"]]


def arm_units(rows: list[dict], arm: str) -> tuple[ps.Units, dict, list[dict]]:
    """The graded units of an arm (the latest row of a (task, seed) wins), the counts and the graded rows."""
    units: ps.Units = {}
    kept: dict[tuple[str, int], dict] = {}
    counts = {"graded": 0, "infra": 0, "skipped": 0, "duplicates": 0}
    for row in sorted((r for r in rows if r["plan"]["arm"] == arm), key=lambda r: str(r.get("run") or "")):
        kind = classify(row)
        counts[kind] += 1
        if kind != "graded":
            continue
        key = (row["task"], int(row["plan"].get("seed") or 0))
        counts["duplicates"] += key in kept
        kept[key] = row
        units[key] = {"passed": bool(row.get("passed")), "seconds": float(row.get("seconds") or 0.0)}
    return units, counts, list(kept.values())


def single_arm_cost_interval(units: ps.Units, samples: int, confidence: float, seed: int) -> tuple:
    keys = sorted(units)
    tasks: dict[str, list] = {}
    for key in keys:
        tasks.setdefault(key[0], []).append(key)
    names, rng, values = sorted(tasks), random.Random(seed), []
    for _ in range(max(200, samples) if names else 0):
        chosen = [k for name in (rng.choice(names) for _ in names) for k in tasks[name]]
        value = ps.cost_per_pass(units, chosen)
        if value is not None:
            values.append(value)
    values.sort()
    alpha = (1 - confidence) / 2
    return ps.percentile(values, alpha), ps.percentile(values, 1 - alpha)


def arm_summary(units: ps.Units, counts: dict, rows: list[dict], samples: int, confidence: float, seed: int) -> dict:
    keys = sorted(units)
    passes = sum(1 for k in keys if units[k]["passed"])
    seconds = sorted(units[k]["seconds"] for k in keys)
    lo, hi = ps.wilson(passes, len(keys))
    cost_lo, cost_hi = single_arm_cost_interval(units, samples, confidence, seed)
    tokens = sum(int(r.get("prompt_tokens") or 0) + int(r.get("output_tokens") or 0) for r in rows)
    phases: dict[str, float] = {}
    for row in rows:
        for name, value in ((row.get("phases") or {}).get("seconds") or {}).items():
            if isinstance(value, (int, float)):
                phases[name] = phases.get(name, 0.0) + float(value)
    return {**counts, "units": len(keys), "tasks": len({k[0] for k in keys}), "passes": passes,
            "pass_rate": passes / len(keys) if keys else None, "pass_lo": lo, "pass_hi": hi,
            "median_s": statistics.median(seconds) if seconds else None, "p90_s": ps.percentile(seconds, 0.9),
            "cost_per_accepted_s": ps.cost_per_pass(units, keys), "cost_lo": cost_lo, "cost_hi": cost_hi,
            "tokens_per_accepted": round(tokens / passes) if passes else None,
            "false_done": sum(1 for r in rows if r.get("false_done")),
            "switch_acted": sum(1 for r in rows if r.get("switch_activity")),
            "seed_flip": ps.seed_flip(units)[0],
            "phase_s_per_accepted": {k: round(v / passes, 1) for k, v in phases.items()} if passes and phases else {}}


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def compare(plan: dict, rows: list[dict], split: str = "heldout", samples: int = 4000, alpha: float = 0.05,
            margin: float = 0.10, seed: int = 0) -> dict:
    """Every number of the report (module docstring)."""
    selected = plan_rows(rows, plan, split)
    arms = plan["arms"]
    data = {arm: arm_units(selected, arm) for arm in arms}
    pairs = compared_pairs(plan)
    level = 1 - alpha / max(1, len(pairs))                      # Bonferroni-adjusted intervals for the decisions
    graded = [r for arm in arms for r in data[arm][2]]
    frozen = plan.get("frozen")
    problems = environment_problems(graded, frozen)
    peeked = []
    if split == "heldout":
        frozen_at = (frozen or {}).get("at")
        peeked = sorted({f"{r['task']} ({r.get('run')})" for r in selected
                         if not frozen_at or str(r.get("run") or "") < frozen_at})
    result = {"plan": plan["name"], "split": split, "alpha": alpha, "decision_confidence": round(level, 4),
              "margin": margin, "environment_problems": problems, "peeked": peeked if frozen else [],
              "frozen": bool(frozen), "arms": {}, "pairs": [], "categories": {}}
    for arm in arms:
        units, counts, kept = data[arm]
        result["arms"][arm] = arm_summary(units, counts, kept, samples, 0.95, seed)
    raw_p = []
    for a, b in pairs:
        units_a, units_b = data[a][0], data[b][0]
        boot = ps.paired_bootstrap(units_a, units_b, samples=samples, confidence=level, seed=seed)
        only_a, only_b = ps.discordant(units_a, units_b)
        p = ps.mcnemar_exact(only_a, only_b)
        raw_p.append(p)
        result["pairs"].append({"a": a, "b": b, **boot, "only_a": only_a, "only_b": only_b, "mcnemar_p": p})
    for pair, adjusted in zip(result["pairs"], ps.holm(raw_p)):
        pair["mcnemar_p_holm"] = adjusted
        pair.update(pair_verdicts(pair, alpha, margin))
    categories: dict[str, dict[str, list[bool]]] = {}
    for arm in arms:
        for row in data[arm][2]:
            categories.setdefault(row.get("category") or "-", {}).setdefault(arm, []).append(bool(row.get("passed")))
    result["categories"] = {c: {arm: (sum(v) / len(v), len(v)) for arm, v in per.items()}
                            for c, per in sorted(categories.items())}
    withheld = []
    if split != "heldout":
        withheld.append("development split: numbers for tuning, never a decision")
    elif not frozen:
        withheld.append("the plan is not frozen (python scripts/bench/harness_compare.py freeze)")
    if result["peeked"]:
        withheld.append("held-out rows recorded before the freeze")
    if problems:
        withheld.append("NOT COMPARABLE: the environment differs")
    result["withheld"] = withheld
    return result


def pair_verdicts(pair: dict, alpha: float, margin: float) -> dict:
    lo, hi = pair.get("pass_diff_lo"), pair.get("pass_diff_hi")
    interval = ps.verdict_of(lo, hi, 0.0)
    if interval != "no significant difference" and interval != "not enough data" and pair["mcnemar_p_holm"] >= alpha:
        interval = "no significant difference"                  # the two tests must agree
    if interval == "no significant difference" and lo is not None:
        interval += (f" (differences beyond ±{margin * 100:.0f} points ruled out)" if -margin <= lo and hi <= margin
                     else f" (inconclusive: from {lo * 100:+.0f} to {hi * 100:+.0f} points)")
    return {"pass_verdict": interval,
            "time_verdict": ps.verdict_of(pair.get("time_ratio_lo"), pair.get("time_ratio_hi"), 1.0, better_above=False),
            "cost_verdict": ps.verdict_of(pair.get("cost_ratio_lo"), pair.get("cost_ratio_hi"), 1.0, better_above=False)}


def _pct(value) -> str:
    return "-" if value is None else f"{value * 100:.0f}%"


def _num(value, digits: int = 0, suffix: str = "") -> str:
    return "-" if value is None else f"{value:.{digits}f}{suffix}"


def format_report(result: dict) -> str:
    lines = [f"# Harness comparison {result['plan']}: {result['split']} split", ""]
    if result["withheld"]:
        lines += ["**No verdict:** " + "; ".join(result["withheld"]) + ".", ""]
    for problem in result["environment_problems"]:
        lines.append(f"- environment: {problem}")
    for item in result["peeked"][:20]:
        lines.append(f"- peeked: {item}")
    lines += ["", "| Arm | Tasks | Units | Infra | Skipped | Pass rate (95% Wilson) | Median s | p90 s "
              "| s per accepted (95% CI) | Tokens per accepted | False done |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm, s in result["arms"].items():
        lines.append(f"| {arm} | {s['tasks']} | {s['units']} | {s['infra']} | {s['skipped']} | {_pct(s['pass_rate'])} "
                     f"[{_pct(s['pass_lo'])}, {_pct(s['pass_hi'])}] | {_num(s['median_s'])} | {_num(s['p90_s'])} | "
                     f"{_num(s['cost_per_accepted_s'])} [{_num(s['cost_lo'])}, {_num(s['cost_hi'])}] | "
                     f"{_num(s['tokens_per_accepted'])} | {s['false_done']} |")
    if any(s.get("switch_acted") for s in result["arms"].values()):     # I220 arms: did the switch act at all
        lines += ["", "Graded units where an agent switch acted (task ledger, debugging board, evidence claims): " +
                  ", ".join(f"{arm} {s.get('switch_acted', 0)}/{s['units']}" for arm, s in result["arms"].items())]
    flips = {arm: s["seed_flip"] for arm, s in result["arms"].items() if s.get("seed_flip") is not None}
    if flips:                                                           # the next plan's power: --flip
        lines += ["", "Seed noise (estimated chance a seed shows the other outcome; harness_compare.py power --flip): "
                  + ", ".join(f"{arm} {value:.2f}" for arm, value in flips.items())]
    phased = {arm: s["phase_s_per_accepted"] for arm, s in result["arms"].items() if s["phase_s_per_accepted"]}
    if phased:
        names = sorted({n for v in phased.values() for n in v})
        lines += ["", "Seconds per phase per accepted solution:", "", "| Arm | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        lines += [f"| {arm} | " + " | ".join(_num(v.get(n), 1) for n in names) + " |" for arm, v in phased.items()]
    level = f"{result['decision_confidence'] * 100:.1f}%"
    lines += ["", f"Pairs (b against a; intervals at {level}, Bonferroni; McNemar exact at the task level, Holm):", "",
              "| a | b | Tasks / units | Pass diff b-a [CI] | McNemar a-only / b-only, p (Holm) | Time ratio b/a [CI] "
              "| Cost ratio b/a [CI] |", "|---|---|---|---|---|---|---|"]
    for p in result["pairs"]:
        lines.append(f"| {p['a']} | {p['b']} | {p['tasks']} / {p['units']} | "
                     f"{_num(None if p['pass_diff'] is None else p['pass_diff'] * 100, 1, ' pt')} "
                     f"[{_num(None if p.get('pass_diff_lo') is None else p['pass_diff_lo'] * 100, 1)}, "
                     f"{_num(None if p.get('pass_diff_hi') is None else p['pass_diff_hi'] * 100, 1)}] | "
                     f"{p['only_a']} / {p['only_b']}, {p['mcnemar_p']:.3f} ({p['mcnemar_p_holm']:.3f}) | "
                     f"{_num(p['time_ratio'], 2)} [{_num(p.get('time_ratio_lo'), 2)}, {_num(p.get('time_ratio_hi'), 2)}] | "
                     f"{_num(p['cost_ratio'], 2)} [{_num(p.get('cost_ratio_lo'), 2)}, {_num(p.get('cost_ratio_hi'), 2)}] |")
    lines += [""]
    for p in result["pairs"]:
        prefix = "(not a decision) " if result["withheld"] else ""
        lines.append(f"- {prefix}{p['b']} vs {p['a']}: pass rate {p['pass_verdict']}; time {p['time_verdict']}; "
                     f"cost per accepted solution {p['cost_verdict']}")
    if result["categories"]:
        arms = list(result["arms"])
        lines += ["", "Per category (descriptive, not tested):", "", "| Category | " + " | ".join(arms) + " |",
                  "|---|" + "---|" * len(arms)]
        for category, per in result["categories"].items():
            lines.append(f"| {category} | " + " | ".join(
                f"{_pct(per[a][0])} (n={per[a][1]})" if a in per else "-" for a in arms) + " |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def plan_file(directory: Path, name: str) -> Path:
    return directory / name / "plan.json"


def save_plan(path: Path, plan: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_rows(path: Path) -> list[dict]:
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Paired comparison of the harness profiles", allow_abbrev=False)
    parser.add_argument("--dir", default=str(RESULTS_DIR / "compare"), help="folder of the plans")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="split the tasks, fix arms / seeds / order, print the dev commands")
    plan.add_argument("--name", required=True)
    plan.add_argument("--suite", default="micro", choices=("micro", "v2"))
    plan.add_argument("--task", action="append", default=[], help="task id prefix or key (repeatable; default all)")
    plan.add_argument("--category", action="append", default=[])
    plan.add_argument("--arms", default="minimal,lean,full",
                      help=f"comma-separated arms among {', '.join(ARMS)} (I220: ledger_off,evidence_ledger,"
                           "task_ledger,debug_gate)")
    plan.add_argument("--control", help="the arm every other one is compared with (default: every pair)")
    plan.add_argument("--seeds", type=int, default=3, help="repetitions of every arm on every task")
    plan.add_argument("--heldout-share", type=float, default=0.5, help="1 = nothing tuned: every task held out")
    plan.add_argument("--split-seed", type=int, default=0)
    plan.add_argument("--model", required=True, help="the one model of every arm (a name, never auto)")
    plan.add_argument("--effort", default="normal")
    plan.add_argument("--verification-level", dest="verification")
    plan.add_argument("--timeout-scale", type=float, default=1.0)
    plan.add_argument("--engine", help="engine URL of every block (a staging copy, e.g. http://127.0.0.1:8783)")
    plan.add_argument("--results-dir", help="results.jsonl and runs/ of every block (default data/bench; a staging "
                                            "run keeps them outside the live data folder)")
    freeze = sub.add_parser("freeze", help="record the environment, print the held-out commands")
    freeze.add_argument("--name", required=True)
    import harness_compare_run as hrun                  # here, not at the top: it imports this module
    hrun.add_parser(sub, SPLITS)
    report = sub.add_parser("report", help="the paired report of the recorded rows")
    report.add_argument("--name", required=True)
    report.add_argument("--split", choices=SPLITS, default="heldout")
    report.add_argument("--results", help="results.jsonl (default: the plan's --results-dir, else data/bench)")
    report.add_argument("--samples", type=int, default=4000)
    report.add_argument("--alpha", type=float, default=0.05)
    report.add_argument("--margin", type=float, default=0.10, help="pass-rate difference that matters (0-1)")
    report.add_argument("--out")
    report.add_argument("--json")
    hpower.add_parser(sub)
    return parser


def main(argv: list[str] | None = None, live: Callable[[str], dict] = live_environment) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "power":
        return hpower.command(parser, args)
    directory = Path(args.dir)
    path = plan_file(directory, args.name)
    if args.command == "plan":
        arms = [a.strip() for a in args.arms.split(",") if a.strip()]
        if not arms or any(a not in ARMS for a in arms) or len(set(arms)) != len(arms):
            parser.error(f"--arms: distinct names among {', '.join(ARMS)}")
        if args.model == "auto" or args.seeds < 1 or not 0 < args.heldout_share <= 1:
            parser.error("--model must name a model, --seeds >= 1, 0 < --heldout-share <= 1")
        if args.control and args.control not in arms:
            parser.error("--control must be one of --arms")
        if path.exists():
            parser.error(f"{path} exists: a plan is never rewritten (choose another --name)")
        from coding_bench_tasks import load_tasks
        tasks = [(t.key, t.category) for t in load_tasks(args.suite, args.task, args.category)]
        if not tasks:
            parser.error("no task selected")
        bench = {"suite": args.suite, "model": args.model, "effort": args.effort, "verification": args.verification,
                 "timeout_scale": args.timeout_scale}
        if args.engine:
            bench["engine"] = args.engine.rstrip("/")
        if args.results_dir:
            bench["results_dir"] = str(Path(args.results_dir).resolve())
        plan = make_plan(args.name, tasks, arms, args.seeds, args.heldout_share, args.split_seed, bench, args.control)
        save_plan(path, plan)
        print(f"Plan {path}: {len(plan['tasks']['dev'])} dev, {len(plan['tasks']['heldout'])} held-out tasks\n")
        dev = commands(plan, "dev")
        print("\n".join(dev) if dev else "Nothing to tune: freeze now (python scripts/bench/harness_compare.py "
                                          f"--dir {shlex.quote(str(directory))} freeze --name {args.name}); it prints "
                                          "the held-out commands.")
        return 0
    if not path.is_file():
        parser.error(f"no plan {path}")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if args.command == "freeze":
        if plan.get("frozen"):
            print(f"Already frozen at {plan['frozen'].get('at')}", file=sys.stderr)
        else:
            plan["frozen"] = live(plan["bench"]["model"])
            save_plan(path, plan)
        print("\n".join(commands(plan, "heldout")))
        return 0
    if args.command == "run":
        import harness_compare_run as hrun
        return hrun.command(parser, args, plan)
    results = results_path(plan, args.results)
    result = compare(plan, load_rows(results), args.split, args.samples, args.alpha, args.margin)
    text = format_report(result)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
