"""
DESK-12: an extra model for a desktop role is used only when a DESK-BENCH record shows its gain INCLUDING its costs
(RAM, VRAM, load time). Read by role_models.py (behind desktop_agent.role_models, OFF) and written by
scripts/bench/desktop_roles_bench.py; pure (reads JSONL files only), never imported at start-up.

  record     eval/results/desk-12/<run>.jsonl: a header line {"bench": "desk-12", "model_kind": "real" | "fake",
             "tasks_sha256", ...}, one line per task run, and a summary line {"summary": {"baseline": {...},
             "arms": {name: {"assignment": {role: spec}, "succeeded", "tasks", "steps", "wait_total_ms",
             "done_correct", "ram_mb", "vram_mb", "load_ms", ...}}}}
  admitted() the newest REAL record (a fake model's never counts) on today's task set whose arm assigns exactly this
             model to this role; its gain is recomputed here from the raw numbers (never a stored verdict)
  gain()     no task lost, the costs within the owner's limits (desktop_agent.role_max_ram_mb, role_max_vram_mb,
             role_max_load_s), and a benefit: more tasks succeeded, or (no more cards for the owner and) more correct
             "done" decisions, or fewer steps, or a total waiting time lower even after the model's load time
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RECORDS = ROOT / "eval" / "results" / "desk-12"
TASKS = ROOT / "eval" / "desktop" / "tasks.json"
BENCH = "desk-12"
REAL, FAKE = "real", "fake"
COSTS = ("ram_mb", "vram_mb", "load_ms")


@dataclass(frozen=True)
class Limits:
    ram_mb: float = 2048.0
    vram_mb: float = 0.0                 # 0: a role model never takes VRAM (the main model keeps the GPU)
    load_s: float = 30.0

    @classmethod
    def of(cls, section) -> "Limits":
        return cls(float(getattr(section, "role_max_ram_mb", 2048) or 0),
                   float(getattr(section, "role_max_vram_mb", 0) or 0),
                   float(getattr(section, "role_max_load_s", 30) or 0))


def tasks_sha(path: Path = TASKS) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def gain(baseline: dict, arm: dict, limits: Limits) -> tuple[bool, str]:
    """(the arm is worth its model, why): the benefit over the rules-only baseline net of RAM, VRAM and load time."""
    missing = [name for name in COSTS if not isinstance(arm.get(name), (int, float))]
    if missing:
        return False, f"the record does not measure {', '.join(missing)}"
    if arm["ram_mb"] > limits.ram_mb:
        return False, f"it takes {arm['ram_mb']:g} MB of RAM (limit desktop_agent.role_max_ram_mb {limits.ram_mb:g})"
    if arm["vram_mb"] > limits.vram_mb:
        return False, (f"it takes {arm['vram_mb']:g} MB of VRAM (limit desktop_agent.role_max_vram_mb "
                       f"{limits.vram_mb:g}: the main model keeps the GPU)")
    if arm["load_ms"] > limits.load_s * 1000:
        return False, f"it loads in {arm['load_ms'] / 1000:g} s (limit desktop_agent.role_max_load_s {limits.load_s:g})"
    if arm.get("tasks") != baseline.get("tasks") or not baseline.get("tasks"):
        return False, "the arm and the baseline did not run the same tasks"
    won, lost = arm.get("succeeded", 0), baseline.get("succeeded", 0)
    if won < lost:
        return False, f"fewer tasks succeeded ({won} against {lost} with the rules)"
    if won > lost:
        return True, f"{won - lost} more task(s) succeeded ({won} against {lost})"
    if arm.get("cards", 0) > baseline.get("cards", 0):
        return False, (f"it asks the owner {arm['cards'] - baseline.get('cards', 0)} more confirmation(s) for the same "
                       "tasks")
    if arm.get("done_correct", 0) > baseline.get("done_correct", 0):
        return True, f"more correct \"done\" decisions ({arm['done_correct']} against {baseline['done_correct']})"
    if arm.get("steps", 0) < baseline.get("steps", 0):
        return True, f"fewer steps ({arm['steps']} against {baseline['steps']})"
    waited = float(arm.get("wait_total_ms", 0.0)) + float(arm["load_ms"])
    if waited < float(baseline.get("wait_total_ms", 0.0)):
        return True, f"the owner waits {baseline['wait_total_ms'] - waited:.0f} ms less, its load time included"
    return False, ("no gain over the rules: same tasks, same \"done\" decisions, same steps, and no shorter wait once "
                   f"its {arm['load_ms']:g} ms load time is counted")


def _read(path: Path) -> tuple[dict, dict] | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        header, last = json.loads(lines[0]), json.loads(lines[-1])
    except (OSError, ValueError, IndexError):
        return None
    if not isinstance(header, dict) or header.get("bench") != BENCH or "summary" not in last:
        return None
    return header, last["summary"]


def admitted(role: str, spec: str, limits: Limits, folder: Path = RECORDS, sha: str | None = None
             ) -> tuple[bool, str]:
    """(may this model serve this role, why): the newest real record of this exact assignment decides."""
    sha = tasks_sha() if sha is None else sha
    fake_only = False
    files = sorted(folder.glob("*.jsonl"), reverse=True) if folder.is_dir() else []
    for path in files:
        found = _read(path)
        if found is None:
            continue
        header, summary = found
        for name, arm in (summary.get("arms") or {}).items():
            if (arm.get("assignment") or {}).get(role) != spec:
                continue
            if header.get("model_kind") != REAL:
                fake_only = True
                continue
            if header.get("tasks_sha256") != sha:
                continue
            ok, why = gain(summary.get("baseline") or {}, arm, limits)
            return ok, f"{path.name} arm {name}: {why}"
    if fake_only:
        return False, (f"only a fake-model DESK-BENCH record assigns {spec} to {role}: a real run is needed "
                       "(docs/DESKTOP_MODE.md, DESK-12)")
    return False, (f"no DESK-BENCH record measures {spec} as the {role} role on today's task set: run "
                   f"scripts/bench/desktop_roles_bench.py --assign {role}={spec} (it loads the model: the owner's go)")


__all__ = ["BENCH", "FAKE", "Limits", "REAL", "RECORDS", "admitted", "gain", "tasks_sha"]
