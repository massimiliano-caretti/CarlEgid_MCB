"""
PC-5.3, the evaluation gate after training: the pre-registered rule that says whether a tuned model is BETTER than its
base, the record kept in the run folder and the export lock that follows from it (standard library and the project's
own statistics only: scripts/bench/paired_stats.py and scripts/training/keep_gate.py, reused, never copied).

Two legs, both on the SAME items for the base and the tuned model:

  arena      the held-out prompts answered by both, judged pairwise in both orders (the Arena's rule: a winner only
             when the two orders agree, otherwise a tie; an unreadable judgement leaves the pair out). Win rate = wins
             + half the ties over the judged pairs; the 95% Wilson interval of the tuned model's share of the decisive
             pairs; the exact two-sided sign test of wins against losses (ties dropped)
  benchmark  optional, one benchmark of the app's capability evaluation (eval/*.jsonl, graded by
             scripts/eval/eval_grading.py): passed / failed per case, compared by keep_gate.eval_leg (exact McNemar;
             a drop of WORSE_CASES cases counts as worse even below significance: a drop is caught sooner than a gain)

The verdict (decide()):
  better        the arena leg is better at p < ALPHA and the benchmark (when chosen) is measured and not worse
  not better    any leg worse, or enough decisive pairs and the tuned model won no more of them than the base
  inconclusive  too few decisive pairs (< MIN_DECISIVE), the chosen benchmark not measured, or ahead without
                significance

The record: <run>/eval_gate.json (a new file: the previous version of CarlEgid ignores it; nothing else changes).
The lock: export, Hub publishing and registration are offered only with a "better" record; the owner may still go on
("export anyway") after a confirmation, and the record of that choice is the request itself (never stored here).
"""

from __future__ import annotations

import importlib
import sys
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_files as files

GATE_FILE = "eval_gate.json"
VERSION = 1
BETTER, NOT_BETTER, INCONCLUSIVE = "better", "not better", "inconclusive"
VERDICTS = (BETTER, NOT_BETTER, INCONCLUSIVE)
ALPHA = 0.05
MIN_DECISIVE = 8                  # fewer decisive pairs measure nothing (a sign test needs 6 of 6 to reach p < 0.05)
TUNED, BASE, TIE = "tuned", "base", "tie"
LEG_BETTER, LEG_WORSE, LEG_SAME, LEG_MISSING = "better", "worse", "no significant difference", "not measured"
PROJECT_ROOT = Path(__file__).resolve().parents[5]
SCRIPT_FOLDERS = ("training", "bench", "eval")


def scripts_module(name: str) -> Any:
    """A module of scripts/training, scripts/bench or scripts/eval (their folders join sys.path once, at the end)."""
    for folder in SCRIPT_FOLDERS:
        path = str(PROJECT_ROOT / "scripts" / folder)
        if path not in sys.path:
            sys.path.append(path)
    return importlib.import_module(name)


# --------------------------------------------------------------------------- #
# The legs
# --------------------------------------------------------------------------- #

def arena_leg(winners: list[str | None]) -> dict:
    """winners: per judged prompt "tuned", "base", "tie" or None (the judge's answer could not be read)."""
    stats = scripts_module("paired_stats")
    won, lost = winners.count(TUNED), winners.count(BASE)
    ties, unjudged = winners.count(TIE), winners.count(None)
    judged, decisive = won + lost + ties, won + lost
    p = stats.mcnemar_exact(lost, won)
    low, high = stats.wilson(won, decisive)
    leg = {"pairs": len(winners), "judged": judged, "won": won, "lost": lost, "ties": ties, "unjudged": unjudged,
           "win_rate": round((won + ties / 2) / judged, 4) if judged else None,
           "decisive_share": round(won / decisive, 4) if decisive else None,
           "share_lo": round(low, 4) if low is not None else None,
           "share_hi": round(high, 4) if high is not None else None, "sign_p": round(p, 4)}
    if decisive < MIN_DECISIVE:
        return {**leg, "status": LEG_MISSING, "reason": f"{decisive} decisive pairs, {MIN_DECISIVE} needed"}
    status = LEG_BETTER if won > lost and p < ALPHA else LEG_WORSE if lost > won and p < ALPHA else LEG_SAME
    return {**leg, "status": status, "reason": f"{won} won, {lost} lost, {ties} ties (sign test p {p:.3f})"}


def benchmark_leg(name: str, base: list[dict], tuned: list[dict]) -> dict:
    """Two lists of {"id", "status"} of the same cases (eval_grading statuses), through keep_gate.eval_leg."""
    if not name:
        return {"status": LEG_MISSING, "name": "", "chosen": False, "reason": "no benchmark chosen"}
    keep_gate = scripts_module("keep_gate")
    leg = keep_gate.eval_leg({"results": base} if base else None, {"results": tuned} if tuned else None)
    status = {keep_gate.BETTER: LEG_BETTER, keep_gate.WORSE: LEG_WORSE,
              keep_gate.SAME: LEG_SAME}.get(leg["status"], LEG_MISSING)
    cases = leg.get("cases") or 0
    base_rate = leg["base_passed"] / cases if cases else None
    tuned_rate = leg["tuned_passed"] / cases if cases else None
    delta = round(100 * (tuned_rate - base_rate), 1) if cases else None
    return {**leg, "status": status, "name": name, "chosen": True, "delta_points": delta,
            "base_rate": round(base_rate, 4) if base_rate is not None else None,
            "tuned_rate": round(tuned_rate, 4) if tuned_rate is not None else None}


def decide(arena: dict, benchmark: dict) -> dict:
    """The verdict of the module docstring, with a reason code the page translates and the reason in words."""
    worse = [name for name, leg in (("arena", arena), ("benchmark", benchmark)) if leg["status"] == LEG_WORSE]
    if worse:
        code = "worse_arena" if worse[0] == "arena" else "worse_benchmark"
        return {"verdict": NOT_BETTER, "code": code, "why": f"worse on {' and '.join(worse)}"}
    if arena["status"] == LEG_MISSING:
        return {"verdict": INCONCLUSIVE, "code": "too_few", "why": f"arena: {arena.get('reason', '')}"}
    if benchmark.get("chosen") and benchmark["status"] == LEG_MISSING:
        return {"verdict": INCONCLUSIVE, "code": "benchmark_missing",
                "why": f"benchmark: {benchmark.get('reason', '')}"}
    if arena["status"] == LEG_BETTER:
        return {"verdict": BETTER, "code": "better", "why": f"arena better ({arena['reason']}), benchmark not worse"}
    if arena["won"] <= arena["lost"]:
        return {"verdict": NOT_BETTER, "code": "no_gain", "why": f"no gain in the arena ({arena['reason']})"}
    return {"verdict": INCONCLUSIVE, "code": "not_significant", "why": f"ahead, not significant ({arena['reason']})"}


def rule() -> dict:
    return {"alpha": ALPHA, "min_decisive": MIN_DECISIVE, "judge": "both orders, a winner only when they agree",
            "benchmark": "exact McNemar, worse also when it loses 2 cases more than it wins"}


# --------------------------------------------------------------------------- #
# The record and the lock
# --------------------------------------------------------------------------- #

def record_path(run_dir: Path) -> Path:
    return Path(run_dir) / GATE_FILE


def read_record(run_dir: Path) -> dict | None:
    """The run's gate record ({} unreadable or absent -> None)."""
    record = files.read_json(record_path(run_dir))
    return record or None


def write_record(run_dir: Path, record: dict) -> dict:
    record = {"version": VERSION, "written": time.time(), **record}
    files.write_json(record_path(run_dir), record)
    return record


def summary(record: dict | None) -> dict:
    """The few fields a run row shows (no samples)."""
    if not record:
        return {"verdict": None, "status": "none"}
    arena, bench = record.get("arena") or {}, record.get("benchmark") or {}
    return {"verdict": record.get("verdict"), "status": record.get("status", ""), "code": record.get("code", ""),
            "win_rate": arena.get("win_rate"), "sign_p": arena.get("sign_p"), "won": arena.get("won"),
            "lost": arena.get("lost"), "ties": arena.get("ties"), "benchmark": bench.get("name") or "",
            "delta_points": bench.get("delta_points"), "finished": record.get("finished"),
            "models": record.get("models") or {}}


def gated(run_dir: Path) -> bool:
    """A chat model's run (kind lora, vision and full fine-tuning included): the other kinds (an embedding model, a
    voice, an image model) answer no chat and keep their own checks."""
    return str(files.read_json(Path(run_dir) / files.PLAN).get("kind") or "lora") == "lora"


def export_lock(run_dir: Path) -> dict:
    """{"allowed", "verdict", "code"}: allowed only with a finished "better" record (or for a run of another kind)."""
    if not gated(run_dir):
        return {"allowed": True, "verdict": None, "code": "not_gated"}
    record = read_record(run_dir)
    verdict = record.get("verdict") if record and record.get("status") == "finished" else None
    if verdict == BETTER:
        return {"allowed": True, "verdict": verdict, "code": "better"}
    code = "no_gate" if verdict is None else (record or {}).get("code") or "not_better"
    return {"allowed": False, "verdict": verdict, "code": code}


def lock_text(lock: dict) -> str:
    """The refusal in words (the page shows its own translated text from the code)."""
    if lock["verdict"] is None:
        return "evaluation gate: this run has no gate result yet; run the gate, or export anyway"
    return f"evaluation gate: the tuned model is {lock['verdict']} ({lock['code']}); export anyway to go on"


def run_of_path(runs_root: Path, path: str | Path) -> Path | None:
    """The run folder a file of a run lies in (its adapter, a merged GGUF, an export), None outside the runs."""
    try:
        relative = Path(path).expanduser().resolve().relative_to(Path(runs_root).resolve())
    except (OSError, ValueError):
        return None
    return Path(runs_root) / relative.parts[0] if relative.parts else None
