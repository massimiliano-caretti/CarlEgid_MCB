"""
PC-5.3, what the Training page needs of the evaluation gate besides the run itself (gate_job.py):

  settings(settings)            mlresearch.training_gate_* with their defaults (auto off, judge "", 24 prompts, smoke)
  defaults(services, run_dir, models)
                                the models the gate proposes for a run: the tuned model = the run's adapter in the
                                PyTorch worker's list ("Chat with it") or its finished Ollama export; the base = that
                                export's Ollama base or the run's base folder in the worker's list; the judge = the
                                setting, else the Arena's critic model, else the chat's model, never one of the two
  view(services, run_dir, models)   the run's record, its export lock, the defaults, the prompt sources
  summaries(settings)           {handle: summary} of every run with a record (the run rows' badges)
  auto_candidate(settings, services, models)
                                with training_gate_auto on: the newest finished run with no record whose three models
                                are known (started by the page's poll of GET /api/training/gates; never otherwise)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.domains.science.mlresearch.training import gate_rule as rule
from engine.domains.science.mlresearch.training import gate_samples as samples
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

DEFAULTS = {"auto": False, "judge": "", "prompts": 24, "benchmark": "smoke"}


def settings_of(settings: Any) -> dict:
    from engine.domains.science.mlresearch import ml_settings

    ml = ml_settings(settings)
    benchmark = str(getattr(ml, "training_gate_benchmark", DEFAULTS["benchmark"]) or "")
    return {"auto": bool(getattr(ml, "training_gate_auto", DEFAULTS["auto"])),
            "judge": str(getattr(ml, "training_gate_judge_model", "") or ""),
            "prompts": max(1, min(int(getattr(ml, "training_gate_prompts", DEFAULTS["prompts"]) or 24),
                                  samples.MAX_LIMIT)),
            "benchmark": benchmark if benchmark in samples.BENCHMARKS else ""}


def _same_path(left: str, right: Path | str) -> bool:
    try:
        return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()
    except (OSError, ValueError):
        return False


def _steered(services: "ModelAccess") -> list[Any]:
    backend = getattr(services, "steering", None)
    try:
        return list(backend.models()) if backend is not None else []
    except Exception:                              # the worker's list unreadable: nothing proposed from it
        return []


def defaults(services: "ModelAccess", run_dir: Path, models: list[Any]) -> dict:
    """{"base", "tuned", "judge"} proposed for this run ("" when nothing fits)."""
    names = {m.name for m in models}
    steered = _steered(services)
    plan = files.read_json(Path(run_dir) / files.PLAN)
    export = files.read_json(Path(run_dir) / "export" / "export.json")
    adapter = Path(run_dir) / files.ADAPTER
    tuned = next((m.name for m in steered if m.name in names and _same_path(m.path, adapter)), "")
    if not tuned and export.get("status") == "finished" and export.get("name") in names:
        tuned = export["name"]
    base = export.get("ollama_base") if export.get("ollama_base") in names else ""
    if not base and plan.get("base_model"):
        base = next((m.name for m in steered if m.name in names and not getattr(m, "direction", "")
                     and _same_path(m.path, plan["base_model"])), "")
    chosen = settings_of(services.settings)["judge"]
    critic = str(getattr(getattr(services.settings, "agent", None), "arena_critic_model", "") or "")
    chat = str(getattr(getattr(services.settings, "ollama", None), "default_model", "") or "")
    judge = next((name for name in (chosen, critic, chat) if name and name in names and name not in (base, tuned)), "")
    return {"base": base, "tuned": tuned, "judge": judge}


def model_rows(models: list[Any]) -> list[dict]:
    return sorted(({"name": m.name, "source": m.source, "parameter_size": getattr(m, "parameter_size", None)}
                   for m in models), key=lambda row: row["name"])


def run_dir_of(settings: Any, handle: str) -> tuple[Path | None, str]:
    """(the run folder, "") or (None, why the handle names nothing), as the tools resolve it."""
    from engine.domains.science.mlresearch.training import job_handles

    run_dir, reason = job_handles.resolve(run_record.runs_root(settings), handle)
    return (run_dir, "") if run_dir is not None else (None, job_handles.refusal(handle, reason))


def view(services: "ModelAccess", run_dir: Path, models: list[Any]) -> dict:
    """The run's gate as the page shows it (the record with its samples, the lock, what a new gate would use)."""
    return {"run": Path(run_dir).name, "record": rule.read_record(run_dir), "lock": rule.export_lock(run_dir),
            "defaults": defaults(services, run_dir, models),
            "sources": samples.source_counts(services.settings, run_dir),
            "has_adapter": (Path(run_dir) / files.ADAPTER).is_dir(), "adapter_path": str(Path(run_dir) / files.ADAPTER),
            "base_folder": str(files.read_json(Path(run_dir) / files.PLAN).get("base_model") or "")}


def summaries(settings: Any) -> dict[str, dict]:
    root = run_record.runs_root(settings)
    if not root.is_dir():
        return {}
    found = {}
    for path in sorted(root.glob(f"*/{rule.GATE_FILE}")):
        found[path.parent.name] = rule.summary(rule.read_record(path.parent))
    return found


def auto_candidate(services: "ModelAccess", models: list[Any]) -> tuple[Path, dict] | None:
    """(run folder, defaults) of the newest finished run without a record whose three models are known; None."""
    if not settings_of(services.settings)["auto"]:
        return None
    root = run_record.runs_root(services.settings)
    if not root.is_dir():
        return None
    for run in run_record.runs(root):
        run_dir = Path(run["run_dir"])
        if run.get("status") != files.FINISHED or not rule.gated(run_dir):
            continue
        if rule.read_record(run_dir) is not None:
            return None                            # the newest finished run already has its gate: nothing more
        chosen = defaults(services, run_dir, models)
        return (run_dir, chosen) if all(chosen.values()) else None
    return None
