"""
A small budgeted hyperparameter search of a LoRA run on the validation loss (I213 E3; train_lora.py --train
--search TRIALS).

  - Only with validation examples: without them there is nothing to compare, the defaults are used and the plan
    says so (`search_refusal`).
  - A few trials (2..MAX_TRIALS) around the plan: rank x {1, 1/2, 2} and learning rate x {1, 1/2, 2}, the plan's
    own values first, in a fixed order (reproducible; the same seed in every trial, recorded).
  - The budget of D113 is the whole search's: each trial gets its share of training_max_hours / energy, and every
    trial runs under its own supervisor (heat, GPU lease, disk, caps) like any run.
  - Early stop: after each epoch the worker appends the validation loss to metrics/eval_curve.jsonl; a trial whose
    loss at an epoch is worse than the best finished trial's at the same epoch by more than PRUNE_MARGIN stops
    there (`should_prune`, the median-stopping idea with the best curve as the reference).
  - A trial that pauses or fails ends the search (resume that trial with --resume, then search again): nothing is
    retried by itself.
  - The trials go to the ML registry (<training dir>/mlruns, experiment "finetune-search") and search.json names
    the winner: the lowest last-epoch validation loss among the trials that finished.
"""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

MAX_TRIALS = 6
PRUNE_MARGIN = 0.02
CURVE_FILE = "eval_curve.jsonl"
PRUNED = "pruned by the hyperparameter search"
EXPERIMENT = "finetune-search"
FACTORS = ((1, 1), (1, 0.5), (1, 2), (0.5, 1), (2, 1), (0.5, 0.5), (2, 2), (0.5, 2), (2, 0.5))
MIN_RANK = 4


@dataclass
class Trial:
    name: str
    rank: int
    learning_rate: float


def search_refusal(validation_examples: int, trials: int) -> str:
    """'' when a search can run, else why not."""
    if validation_examples <= 0:
        return "no validation examples: no search, the plan's defaults are used"
    if trials < 2:
        return "a search needs at least 2 trials"
    return ""


def trial_grid(rank: int, learning_rate: float, trials: int) -> list[Trial]:
    """Up to `trials` (capped at MAX_TRIALS) distinct (rank, learning rate) pairs, the plan's own first."""
    seen, grid = set(), []
    for rank_factor, rate_factor in FACTORS:
        pair = (max(MIN_RANK, int(round(rank * rank_factor))), float(learning_rate) * rate_factor)
        if pair in seen:
            continue
        seen.add(pair)
        grid.append(Trial(f"trial-{len(grid) + 1}-r{pair[0]}-lr{pair[1]:.0e}", pair[0], pair[1]))
        if len(grid) >= min(trials, MAX_TRIALS):
            break
    return grid


def should_prune(curve: list[float], best: list[float], margin: float = PRUNE_MARGIN) -> bool:
    """The latest validation loss is worse than the best trial's at the same epoch by more than `margin`."""
    if not curve or not best or len(curve) > len(best):
        return False
    return curve[-1] > best[len(curve) - 1] * (1 + margin)


def read_curve(run_dir: Path) -> list[float]:
    path = Path(run_dir) / "metrics" / CURVE_FILE
    if not path.is_file():
        return []
    values = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            values.append(float(json.loads(line)["eval_loss"]))
        except (ValueError, KeyError, TypeError):
            continue
    return values


def curve_step(run_dir: Path, search: dict | None, eval_loss: float) -> bool:
    """The worker's epoch end: the validation loss appended to metrics/eval_curve.jsonl; True when the search prunes
    this trial (moved here from lora_worker.py, which still exports it)."""
    path = Path(run_dir) / "metrics" / CURVE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"eval_loss": float(eval_loss)}) + "\n")
    if not search:
        return False
    return should_prune(read_curve(run_dir), list(search.get("best_curve") or []), float(search.get("margin") or 0.02))


def _exit_reason(run_dir: Path) -> str:
    try:
        return str(json.loads((Path(run_dir) / "progress.json").read_text(encoding="utf-8")).get("exit", {})
                   .get("reason") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def trial_job(job: dict, trial: Trial, run_dir: Path, best: list[float], trials: int) -> dict:
    """The job of one trial: the plan with the trial's rank / rate, its share of the caps, the pruning reference."""
    out = copy.deepcopy(job)
    out["plan"].update(lora_rank=trial.rank, lora_alpha=2 * trial.rank, learning_rate=trial.learning_rate)
    out["out_dir"] = str(run_dir)
    limits = out.setdefault("limits", {})
    for cap in ("max_wall_s", "max_energy_wh"):
        if limits.get(cap):
            limits[cap] = float(limits[cap]) / max(1, trials)
    out["search"] = {"trial": trial.name, "best_curve": list(best), "margin": PRUNE_MARGIN}
    return out


def _record(store: Path | None, folder: Path, trial: Trial, row: dict, seed: int) -> None:
    if store is None or not row["curve"]:
        return
    try:
        from engine.domains.science.mlresearch import registry
        registry.log_run(store, EXPERIMENT, trial.name, config={"rank": trial.rank, "learning_rate": trial.learning_rate},
                         metrics={"eval_loss": row["curve"]}, seed=seed,
                         tags={"carlegid.search": folder.name, "carlegid.pruned": str(row["pruned"]).lower()},
                         status="KILLED" if row["pruned"] else "FINISHED")
    except Exception as exc:                        # the search result stays in search.json
        row["registry_error"] = str(exc)


def run_search(folder: Path, job: dict, trials: list[Trial], start: Callable[[Path, dict], int],
               store: Path | None = None, log: Callable[[str], None] = print) -> dict:
    """Runs the trials one after the other through `start(run_dir, job)`; returns (and writes) search.json."""
    folder = Path(folder)
    best: list[float] = []
    rows, stopped = [], ""
    for trial in trials:
        run_dir = folder / trial.name
        run_dir.mkdir(parents=True, exist_ok=True)
        log(f"Search {trial.name}: rank {trial.rank}, learning rate {trial.learning_rate:g}")
        code = start(run_dir, trial_job(job, trial, run_dir, best, len(trials)))
        curve = read_curve(run_dir)
        pruned = _exit_reason(run_dir) == PRUNED
        row = {**asdict(trial), "exit_code": code, "curve": curve, "pruned": pruned,
               "final_eval_loss": curve[-1] if curve and code == 0 else None}
        _record(store, folder, trial, row, int(job.get("seed", 0)))
        rows.append(row)
        if code != 0 and not pruned:
            stopped = f"{trial.name} ended with exit code {code}: the search stops (resume it with --resume)"
            break
        if row["final_eval_loss"] is not None and (not best or curve[-1] < best[-1]):
            best = curve
    finished = [row for row in rows if row["final_eval_loss"] is not None]
    winner = min(finished, key=lambda row: row["final_eval_loss"]) if finished else None
    result = {"trials": rows, "winner": winner["name"] if winner else None, "stopped": stopped,
              "adapter": str(folder / winner["name"] / "adapter") if winner else None,
              "seed": job.get("seed"), "prune_margin": PRUNE_MARGIN}
    (folder / "search.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    log(f"Search done: {result['winner'] or 'no finished trial'}" + (f" ({stopped})" if stopped else ""))
    return result
