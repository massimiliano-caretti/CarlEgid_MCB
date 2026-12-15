"""
PC-1.1 (docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md), plan eval/plans/t55-finetune-200.yaml: CarlEgid's own fine-tuning engine
against Unsloth (a black box in its own Python) and peft (the loss reference), on the same fixed batches, in passes
of alternate order, with the plan's sequential stopping rule.

Each pass runs scripts/training/lora_backend_bench.py twice in the training Python (the cache-off arm, which needs
its own --kernels, and the other backends), every backend in a fresh process, inside the shared GPU lock. After each
pass the speed comparisons are analysed on every pass done; the run stops when the plan's rule says so, and the
result is recorded in the ledger: eval/results/t55-finetune-200/<run>.json (numbers only) and data/results/... (every
row with its losses and step times).

    python scripts/bench/finetune_vs_unsloth.py --model HF_FOLDER --work WORK --train-python TRAIN_PY \\
        --unsloth-python UNSLOTH_PY --lock GPU_LOCK --run RUN

WORK holds batches_1024x2.json (203 batches, built once with lora_bench_child.py --prepare; its sha256 must be the
plan's). The passes go to WORK/RUN/; --analyse-only records the passes already there (no GPU).
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine.maintenance.evaluation import ledger, plans  # noqa: E402

PLAN_ID = "t55-finetune-200"
BENCH = ROOT / "scripts" / "training" / "lora_backend_bench.py"
NOCACHE_KERNELS = "cross_entropy,rmsnorm,rope,swiglu,qlora_linear,qlora_mlp,qlora_qkv,qk_norm_rope,varlen,offload"
OWN, NOCACHE, BASE, REFERENCE = "carlegid_triton", "carlegid_triton_nocache", "unsloth", "peft"
COMPARED = (OWN, NOCACHE)
LOSS_STEPS = (50, 100, 150, 200)
RESAMPLES, SEED = 10_000, 42


# --------------------------------------------------------------------------- #
# The passes
# --------------------------------------------------------------------------- #

def pass_calls(number: int) -> list[tuple[str, list[str]]]:
    """(part, backends) of pass `number` in its order: odd passes A (cache-off arm first), even passes B (reverse);
    peft in pass 1 only."""
    main = [BASE] + ([REFERENCE] if number == 1 else []) + [OWN]
    calls = [("nocache", [OWN]), ("main", main)]
    if number % 2 == 0:
        calls = [("main", main[::-1]), ("nocache", [OWN])]
    return calls


def bench_command(args, part: str, backends: list[str], out: Path) -> list[str]:
    command = [args.train_python, str(BENCH), "--model", args.model, "--work", str(args.work),
               "--backends", ",".join(backends), "--unsloth-python", args.unsloth_python,
               "--warmup", str(args.warmup), "--steps", str(args.steps), "--cool-c", str(args.cool_c),
               "--timeout", "1500", "--out", str(out), "--rows", str(out.with_name(out.stem + "_rows.json"))]
    return command + (["--kernels", NOCACHE_KERNELS] if part == "nocache" else [])


def run_pass(args, number: int, folder: Path, log) -> None:
    for part, backends in pass_calls(number):
        out = folder / f"p{number}_{part}.json"
        log(f"pass {number} {part}: {','.join(backends)}")
        done = subprocess.run(bench_command(args, part, backends, out), cwd=str(ROOT), capture_output=True, text=True)
        (folder / f"p{number}_{part}.log").write_text(done.stdout + "\n--- stderr ---\n" + done.stderr[-20000:],
                                                       encoding="utf-8")
        if done.returncode != 0:
            raise RuntimeError(f"pass {number} {part}: the bench exited {done.returncode}")


def arm_of(row: dict) -> str:
    if row.get("backend") == OWN:
        return OWN if "dequant_cache" in (row.get("kernels") or []) else NOCACHE
    return str(row.get("backend"))


def read_pass(folder: Path, number: int) -> dict[str, dict]:
    """{arm: row} of one pass (rows with step times and losses); a failed backend keeps its error."""
    arms = {}
    for part in ("nocache", "main"):
        path = folder / f"p{number}_{part}_rows.json"
        if path.is_file():
            for row in json.loads(path.read_text(encoding="utf-8"))["rows"]:
                arms[arm_of(row)] = row
    return arms


def passes_done(folder: Path) -> list[dict[str, dict]]:
    found = []
    while (folder / f"p{len(found) + 1}_main_rows.json").is_file():
        found.append(read_pass(folder, len(found) + 1))
    return found


# --------------------------------------------------------------------------- #
# The analysis
# --------------------------------------------------------------------------- #

def step_tokens(batches: list, warmup: int, steps: int) -> np.ndarray:
    """Trained (labelled, shifted) tokens of each measured step: the same for every backend."""
    return np.array([sum(sum(1 for label in item["labels"][1:] if label != -100) for item in batch)
                     for batch in batches[warmup:warmup + steps]], dtype=float)


def speed_comparison(passes: list[dict], arm: str, tokens: np.ndarray, warmup: int, confidence: float,
                     tie: float) -> dict:
    """tokens/s of `arm` against Unsloth pooled over the passes, with a bootstrap interval of the difference and of
    the ratio (measured steps resampled within each pass, the same steps for both arms)."""
    usable = [p for p in passes if p.get(arm, {}).get("step_times") and p.get(BASE, {}).get("step_times")]
    if not usable:
        return {"error": "no pass with both arms"}
    own = [np.asarray(p[arm]["step_times"][warmup:warmup + len(tokens)], dtype=float) for p in usable]
    base = [np.asarray(p[BASE]["step_times"][warmup:warmup + len(tokens)], dtype=float) for p in usable]
    rng = np.random.default_rng(SEED)
    sums = np.zeros((3, RESAMPLES))
    for times_own, times_base in zip(own, base):
        index = rng.integers(0, len(tokens), size=(RESAMPLES, len(tokens)))
        sums += np.stack([tokens[index].sum(axis=1), times_own[index].sum(axis=1), times_base[index].sum(axis=1)])
    rate_own, rate_base = sums[0] / sums[1], sums[0] / sums[2]
    point_own = len(usable) * tokens.sum() / sum(times.sum() for times in own)
    point_base = len(usable) * tokens.sum() / sum(times.sum() for times in base)
    tail = (1 - confidence) / 2
    ci_diff = [float(np.quantile(rate_own - rate_base, q)) for q in (tail, 1 - tail)]
    ci_ratio = [float(np.quantile(rate_own / rate_base, q)) for q in (tail, 1 - tail)]
    ratio = point_own / point_base
    stopped = plans.excludes_zero(ci_diff) and abs(ratio - 1) > tie
    verdict = "tie"
    if ci_ratio[0] > 1 and ratio > 1 + tie:
        verdict = "faster"
    elif ci_ratio[1] < 1 and ratio < 1 - tie:
        verdict = "slower"
    return {"passes": len(usable), "tokens_per_s": round(point_own, 1), "unsloth_tokens_per_s": round(point_base, 1),
            "difference": round(point_own - point_base, 1), "ci_difference": [round(x, 1) for x in ci_diff],
            "ratio": round(ratio, 4), "ci_ratio": [round(x, 4) for x in ci_ratio], "confidence": round(confidence, 4),
            "stopped": bool(stopped), "verdict": verdict,
            "bootstrap": {"resamples": RESAMPLES, "seed": SEED, "within": "pass"}}


def loss_at_steps(losses: list[float], warmup: int) -> dict[str, float]:
    found = {}
    for step in LOSS_STEPS:
        window = losses[warmup + step - 10:warmup + step]
        if len(window) == 10:
            found[str(step)] = round(float(np.mean(window)), 4)
    return found


def loss_comparison(passes: list[dict], warmup: int, confidence: float) -> dict:
    """Loss at equal step for every arm (pass 1), the largest distance from peft's losses in any pass, and the mean
    per-step difference of each own arm from Unsloth's (pass 1) with a bootstrap interval over the steps."""
    first = passes[0]
    reference = (first.get(REFERENCE) or {}).get("losses") or []
    result: dict = {"loss_at_step": {arm: loss_at_steps(row["losses"], warmup)
                                     for arm, row in first.items() if row.get("losses")}}
    distances = {}
    for number, arms in enumerate(passes, 1):
        for arm, row in arms.items():
            if row.get("losses") and reference and arm != REFERENCE:
                gap = max(abs(a - b) for a, b in zip(row["losses"], reference))
                distances[arm] = max(distances.get(arm, 0.0), round(float(gap), 4))
    result["loss_max_diff_vs_peft"] = distances
    base = (first.get(BASE) or {}).get("losses") or []
    tail = (1 - confidence) / 2
    for arm in COMPARED:
        own = (first.get(arm) or {}).get("losses") or []
        if own and base and len(own) == len(base):
            diff = np.asarray(own) - np.asarray(base)
            index = np.random.default_rng(SEED).integers(0, diff.size, size=(RESAMPLES, diff.size))
            means = diff[index].mean(axis=1)
            result[f"loss_diff_{arm}_minus_unsloth"] = {
                "mean": round(float(diff.mean()), 5), "max_abs": round(float(np.abs(diff).max()), 5),
                "ci_mean": [round(float(np.quantile(means, q)), 5) for q in (tail, 1 - tail)]}
    return result


def memory_rows(passes: list[dict]) -> dict:
    rows = {}
    for number, arms in enumerate(passes, 1):
        for arm, row in arms.items():
            mhz = row.get("sm_clock_mhz") or 0
            rows.setdefault(arm, []).append({
                "pass": number, "tokens_per_s": row.get("tokens_per_s"), "sm_clock_mhz": mhz,
                "tokens_per_s_per_sm_mhz": round(row["tokens_per_s"] / mhz, 4) if mhz and row.get("tokens_per_s")
                else None, "torch_peak_mb": row.get("torch_peak_mb"), "smi_peak_mb": row.get("smi_peak_mb"),
                "median_step_s": row.get("step_s"), "max_temp_c": row.get("max_temp_c"), "error": row.get("error")})
    return rows


def analyse(plan: dict, passes: list[dict], tokens: np.ndarray, warmup: int) -> dict:
    confidence = plans.look_confidence(plan)
    tie = float(plan["thresholds"]["tie_band_speed"])
    speed = {arm: speed_comparison(passes, arm, tokens, warmup, confidence, tie) for arm in COMPARED}
    looks = plan["stopping"]["looks"]
    stop = all(item.get("stopped") for item in speed.values())
    stop_reason = "rule" if stop else ("maximum" if len(passes) >= looks[-1] else "")
    runs = memory_rows(passes)
    loss = loss_comparison(passes, warmup, confidence)
    return {"speed": speed, "runs": runs, "loss": loss, "stop": bool(stop_reason), "stopped_by": stop_reason,
            "thresholds": thresholds_met(plan, speed, runs, loss)}


def thresholds_met(plan: dict, speed: dict, runs: dict, loss: dict) -> dict:
    limits = plan["thresholds"]
    met = {"min_speed_ratio_vs_unsloth": speed[OWN].get("verdict") in ("faster", "tie")}
    for key, field in (("max_torch_peak_ratio_vs_unsloth", "torch_peak_mb"),
                       ("max_smi_peak_ratio_vs_unsloth", "smi_peak_mb")):
        pairs = [(own[field], base[field]) for own, base in zip(runs.get(NOCACHE, []), runs.get(BASE, []))
                 if own.get(field) and base.get(field)]
        met[key] = bool(pairs) and all(a / b <= limits[key] for a, b in pairs)
    distances = loss.get("loss_max_diff_vs_peft") or {}
    met["max_loss_diff_vs_peft"] = bool(distances) and all(v <= limits["max_loss_diff_vs_peft"]
                                                           for v in distances.values())
    return met


# --------------------------------------------------------------------------- #
# Run and record
# --------------------------------------------------------------------------- #

def model_digest(folder: Path) -> str:
    files = [folder / "config.json", *sorted(folder.glob("*.safetensors")), folder / "tokenizer.json"]
    return ledger.digest_named((path.name, path.read_bytes()) for path in files)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summary_of(plan: dict, analysis: dict, passes: list[dict], dataset: str) -> dict:
    first = passes[0]
    versions = {arm: row.get("versions") for arm, row in first.items()}
    return {"speed": analysis["speed"], "runs": analysis["runs"], "loss": analysis["loss"],
            "thresholds_met": analysis["thresholds"], "versions": versions, "dataset_sha256": dataset[:16],
            "_run": {"runs_planned": plan["sample"]["n"], "runs_done": len(passes), "stopped_by": analysis["stopped_by"],
                     "complete": True}}


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs the GPU
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="the Qwen3-1.7B Hugging Face folder")
    parser.add_argument("--work", required=True, type=Path, help="holds batches_1024x2.json")
    parser.add_argument("--train-python", default=sys.executable)
    parser.add_argument("--unsloth-python", required=True)
    parser.add_argument("--lock", default="", help="the shared GPU lock file (flock), held for each pass")
    parser.add_argument("--run", required=True, help="the run id (a plain name)")
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--steps", type=int, default=200)
    parser.add_argument("--cool-c", type=int, default=68)
    parser.add_argument("--analyse-only", action="store_true", help="record the passes already in WORK/RUN")
    args = parser.parse_args(argv)
    plan = plans.load(PLAN_ID)
    folder = args.work / args.run
    folder.mkdir(parents=True, exist_ok=True)
    log_path = folder / "progress.log"

    def log(text: str) -> None:
        line = f"{time.strftime('%F %T')} {text}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    data = args.work / "batches_1024x2.json"
    dataset = file_sha256(data)
    if not dataset.startswith(str(plan["frozen"]["dataset_sha256"])):
        log(f"REFUSED: the batches file is not the plan's ({dataset[:16]})")
        return 2
    digest = model_digest(Path(args.model))
    if digest != plan["frozen"]["model_digest"]:
        log(f"REFUSED: the model folder is not the plan's ({digest})")
        return 2
    if (args.warmup, args.steps, args.cool_c) != (plan["thresholds"]["warmup_steps"],
                                                  plan["thresholds"]["measured_steps"],
                                                  plan["thresholds"]["start_temperature_c"]):
        log("REFUSED: warm-up, steps and start temperature are the plan's")
        return 2
    tokens = step_tokens(json.loads(data.read_text(encoding="utf-8"))["batches"], args.warmup, args.steps)
    passes = passes_done(folder)
    analysis = analyse(plan, passes, tokens, args.warmup) if passes else {"stop": False}
    while not args.analyse_only and not analysis["stop"]:
        number = len(passes) + 1
        with open(args.lock or folder / "local.lock", "a") as lock:
            log(f"pass {number}: waiting for the GPU lock")
            fcntl.flock(lock, fcntl.LOCK_EX)
            log(f"pass {number}: GPU lock taken")
            run_pass(args, number, folder, log)
        passes = passes_done(folder)
        analysis = analyse(plan, passes, tokens, args.warmup)
        log(f"pass {number} analysed: " + json.dumps({arm: {k: item.get(k) for k in ("ratio", "ci_ratio", "verdict",
                                                                                     "stopped")}
                                                      for arm, item in analysis["speed"].items()}))
    if not passes:
        log("nothing to record")
        return 1
    if not analysis.get("stopped_by"):
        log(f"{len(passes)} pass(es) done, the rule has not stopped: not recorded (rerun without --analyse-only)")
        return 1
    summary = summary_of(plan, analysis, passes, dataset)
    results = {**summary, "passes": passes}
    origin = ledger.record(PLAN_ID, args.run, results, summary, {"Qwen3-1.7B": digest})
    log(f"recorded {PLAN_ID}/{args.run} at commit {origin['commit']}: thresholds {analysis['thresholds']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
