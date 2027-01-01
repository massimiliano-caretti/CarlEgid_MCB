"""The MlRunsTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import ERRORS, _args, _nested, _path, _result, _settings, _store
from engine.core.service_views import SettingsView


class MlRunsTool(DomainTool):
    name = "ml_runs"
    group = "science"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("project",)
    description = (
        "Reads the project's experiment registry (<project>/mlruns by default, setting mlresearch.registry_dir; "
        "MLflow file-store layout) and computes with CarlEgid's code (nothing written): list (runs with params, "
        "seed, git commit, final metrics), compare (every configuration over its seeds against a baseline: paired "
        "by seed when the seeds match, Holm-corrected), ablation (configurations differing from a base in ONE "
        "param and their effect), curves (per-run series of a metric), repro (reproducibility report: environment, "
        "package versions, git state, GPUs, the script's determinism flags). Recording runs and charts: ml_log; "
        "numbers not in the registry: ml_stats. Each operation's arguments: find_tools 'ml_runs <operation>'.")
    operations = specs.RUNS_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_runs", extra={
        "project": {"type": "string", "description": "Project folder (absent: the open project)"}})
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("project", "script"))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Experiment registry: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import registry, repro, training_python

        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        args.setdefault("project", arguments.get("project"))
        settings = _settings(context)
        try:
            if operation == "repro":
                project = _path(args.get("project"), context) or context.code_root
                script = _path(args.get("script"), context)
                services: SettingsView = context.services
                data = await asyncio.to_thread(repro.report, training_python(services.settings), project,
                                               script, args.get("seeds"))
                return _result("ml_runs repro", data)
            store = _store(args, context)
            all_runs = await asyncio.to_thread(registry.runs, store, args.get("experiment"))
            if not all_runs:
                return ToolResult(f"No run in {store} yet (ml_log log records one; ml_train records its jobs).")
            if operation == "list":
                rows = [{"run": r["run_name"] or r["run_id"][:8], "run_id": r["run_id"], "experiment": r["experiment"],
                         "seed": registry._seed(r), "commit": r["tags"].get("mlflow.source.git.commit", "")[:10],
                         "dirty": r["tags"].get("carlegid.git.dirty"), "metrics": r["metrics"],
                         "params": r["params"]} for r in all_runs]
                data = {"store": str(store), "runs": rows[:200], "total": len(rows)}
            elif operation == "compare":
                data = registry.compare(all_runs, str(args["metric"]), args.get("baseline"), args.get("group_by"),
                                        float(args.get("alpha", settings.alpha)),
                                        float(args.get("confidence", settings.confidence)),
                                        bool(args.get("higher_is_better", True)))
            elif operation == "ablation":
                data = registry.ablation(all_runs, str(args["metric"]), str(args["base"]),
                                         float(args.get("alpha", settings.alpha)))
            elif operation == "curves":
                series = registry.curves(all_runs, str(args["metric"]))
                data = [{"run": s["label"], "points": len(s["y"]), "first": s["y"][0], "last": s["y"][-1],
                         "min": min(s["y"]), "max": max(s["y"])} for s in series]
            else:
                return ToolResult.failure("operation: list, compare, ablation, curves or repro")
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        except registry.RegistryError as exc:                         # pragma: no cover (a ValueError)
            return ToolResult.failure(str(exc))
        return _result(f"ml_runs {operation}", data)
