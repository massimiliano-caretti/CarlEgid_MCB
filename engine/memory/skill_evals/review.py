"""
What the Skill Creator page shows (the routes call these; engine/api/routes/knowledge/skill_evals.py):

  overview(...)        the skill, its cases (with their errors), the iterations with their pass rates, the trigger
                       queries and the last description loop, the job, the models and the settings
  iteration_view(...)  one iteration for the review: per case the prompt, the expected outcome, the graders, and per
                       configuration each run's answer, files (text shown, images served by file_path), grades with
                       evidence and timing; the benchmark, the owner's notes, the improvement draft, the comparisons
  file_path(...)       one output file of a run (never outside the run's working folder)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.memory.skill_evals import cases as case_files
from engine.memory.skill_evals import graders, jobs, optimize, workspace
from engine.memory.skill_evals.executor import OUTPUTS
from engine.memory.skill_evals.target import Target

MAX_RESPONSE_CHARS = 20_000
MAX_PREVIEW_CHARS = 12_000
MAX_PREVIEWS = 8


def settings_of(settings: Any) -> dict[str, Any]:
    agent = getattr(settings, "agent", None)
    return {"enabled": bool(getattr(agent, "skill_evals", True)),
            "repetitions": int(getattr(agent, "skill_evals_repetitions", 1) or 1),
            "max_repetitions": 5, "grader_model": str(getattr(agent, "skill_evals_grader_model", "") or ""),
            "max_steps": int(getattr(agent, "skill_evals_max_steps", 30) or 30),
            "run_timeout_s": int(getattr(agent, "skill_evals_run_timeout_s", 900) or 900),
            "computer_access": bool(getattr(agent, "skill_evals_computer_access", True)),
            "rounds": optimize.MAX_ROUNDS}


def _iteration_row(root: Path, number: int) -> dict[str, Any]:
    folder = workspace.iteration_dir(root, number)
    bench = workspace.read_json(folder / "benchmark.json", {}) or {}
    summary = bench.get("run_summary") or {}
    rates = {config: (row.get("pass_rate") or {}).get("mean") for config, row in summary.items()
             if config != "delta" and isinstance(row, dict)}
    plan = workspace.read_json(folder / "plan.json", {}) or {}
    return {"number": number, "ran": bool(plan), "configs": plan.get("configs") or [], "model": plan.get("model", ""),
            "pass_rates": rates, "delta": (summary.get("delta") or {}).get("pass_rate"),
            "improved": bool(workspace.skill_text(folder, previous=True)),
            "has_draft": (folder / "improve.json").is_file()}


def overview(target: Target, root: Path, settings: Any, models: list[str], default_model: str) -> dict[str, Any]:
    loaded = case_files.load_cases(target.folder, target.name)
    last = workspace.read_json(root / optimize.RESULT_FILE)
    loop = None
    if isinstance(last, dict) and last.get("best"):
        loop = {"before": _attempt(last["before"]), "best": _attempt(last["best"]), "improved": last.get("improved"),
                "criterion": last.get("criterion"), "created_at": last.get("created_at"), "notes": last.get("notes"),
                "attempts": [_attempt(a) for a in last.get("attempts") or []]}
    return {"skill": target.describe(), "cases": loaded["cases"], "case_errors": loaded["errors"],
            "iterations": [_iteration_row(root, n) for n in workspace.iterations(root)],
            "queries": optimize.load_queries(root), "optimization": loop, "job": jobs.state(),
            "models": models, "default_model": default_model, "settings": settings_of(settings),
            "workspace": str(root)}


def _attempt(attempt: dict) -> dict:
    return {"round": attempt.get("round"), "description": attempt.get("description", ""),
            "train_accuracy": attempt.get("train_accuracy"), "test_accuracy": attempt.get("test_accuracy"),
            "rows": list(attempt.get("train") or []) + list(attempt.get("test") or [])}


def _run_view(run: Path, number: int) -> dict[str, Any]:
    metrics = workspace.read_json(run / "metrics.json", {}) or {}
    inputs = set(metrics.get("inputs") or [])
    response = (run / "response.md").read_text(encoding="utf-8", errors="replace") if (run / "response.md").is_file() \
        else ""
    files = graders.output_files(run / OUTPUTS, inputs)
    shown = 0
    for item in files:
        if item["kind"] == "text" and not item["input"] and shown < MAX_PREVIEWS:
            text = graders.read_text(run / OUTPUTS / item["name"])
            if text is not None:
                item["preview"] = text[:MAX_PREVIEW_CHARS]
                shown += 1
    return {"run": number, "folder": run.name, "response": response[:MAX_RESPONSE_CHARS],
            "timing": workspace.read_json(run / "timing.json", {}) or {},
            "grading": workspace.read_json(run / "grading.json"), "files": files}


def iteration_view(target: Target, root: Path, number: int) -> dict[str, Any] | None:
    folder = workspace.iteration_dir(root, number)
    if not folder.is_dir():
        return None
    plan = workspace.read_json(folder / "plan.json", {}) or {}
    known = {case["name"]: case for case in case_files.load_cases(target.folder, target.name)["cases"]}
    configs = list(plan.get("configs") or [])
    rows = []
    for name in plan.get("cases") or []:
        case = known.get(name, {"name": name, "prompt": "", "expected_outcome": "", "graders": []})
        runs = {config: [_run_view(run, index) for index, run in enumerate(workspace.run_dirs(folder, name, config), 1)]
                for config in configs}
        comparisons = []
        for path in sorted((folder / name).glob("comparison-*.json")) if (folder / name).is_dir() else []:
            number_of = path.stem.split("-")[-1]
            comparisons.append({"number": number_of, "comparison": workspace.read_json(path),
                                "analysis": workspace.read_json(folder / name / f"analysis-{number_of}.json")})
        rows.append({"name": name, "prompt": case.get("prompt", ""), "expected_outcome": case.get("expected_outcome", ""),
                     "graders": [{"statement": g.get("statement"), "type": g.get("type")} for g in case.get("graders", [])],
                     "runs": runs, "comparisons": comparisons})
    return {"iteration": number, "plan": plan, "configs": configs, "skill_text": workspace.skill_text(folder),
            "previous_text": workspace.skill_text(folder, previous=True),
            "benchmark": workspace.read_json(folder / "benchmark.json"),
            "benchmark_md": (folder / "benchmark.md").read_text(encoding="utf-8") if (folder / "benchmark.md").is_file()
            else "", "feedback": workspace.feedback(folder), "improve": workspace.read_json(folder / "improve.json"),
            "cases": rows}


def file_path(root: Path, number: int, case: str, config: str, run: str, name: str) -> Path | None:
    """One file of a run's working folder; None when it is not one (or not inside it)."""
    folder = workspace.inside(root, f"iteration-{int(number)}", case, config)
    if folder is None or config not in workspace.CONFIGS:
        return None
    if run and run != config:
        folder = workspace.inside(folder, run)
        if folder is None:
            return None
    path = workspace.within(folder / OUTPUTS, name)
    return path if path is not None and path.is_file() else None
