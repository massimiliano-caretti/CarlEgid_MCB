"""The MlLogTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import (
    ERRORS,
    _args,
    _chart,
    _existing,
    _nested,
    _outputs,
    _path,
    _result,
    _store,
)
from engine.core.service_views import SettingsView


class MlLogTool(DomainTool):
    name = "ml_log"
    group = "science"
    read_only = False
    path_scope = "file_write"
    path_arguments = ("project",)
    description = (
        "Writes NEW runs into the project's experiment registry (<project>/mlruns by default, MLflow file-store "
        "layout; an existing run is never modified) and loss-curve charts: log (one run: config, metrics, seed, git "
        "commit + dirty flag, sha256 of the data files and artefacts, reproducibility report with the script's "
        "determinism scan), import_tensorboard (TensorBoard event file / folder as a run), import_wandb (an offline "
        "wandb run folder as a run), chart (one metric of every run as a NEW PNG in the chat's outputs folder). "
        "Reading and comparing runs: ml_runs; jobs started with ml_train are recorded by it. Each operation's "
        "arguments: find_tools 'ml_log <operation>'.")
    operations = specs.LOG_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_log", extra={
        "project": {"type": "string", "description": "Project folder (absent: the open project)"}})
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("project",))

    def permission_summary(self, arguments: dict) -> str:
        args = _args(arguments)
        return msg("Experiment registry: {operation} {name}", operation=str(arguments.get("operation") or ""),
                   name=str(args.get("run_name") or args.get("metric") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import formats, registry, repro, training_python

        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        args.setdefault("project", arguments.get("project"))
        project = _path(args.get("project"), context) or context.code_root
        store = _store(args, context)
        experiment = str(args.get("experiment") or project.name or "default")
        try:
            if operation == "log":
                git = await asyncio.to_thread(repro.git_state, project)
                tags = {}
                if "commit" in git:
                    tags = {"mlflow.source.git.commit": git["commit"], "mlflow.source.git.branch": git["branch"],
                            "carlegid.git.dirty": str(git["dirty"]).lower()}
                data_paths = [_existing(p, context) for p in args.get("data") or []]
                if data_paths:
                    tags["carlegid.data_sha256"] = await asyncio.to_thread(registry.data_hash, data_paths)
                    tags["carlegid.data_paths"] = json.dumps([str(p) for p in data_paths])
                seed = args.get("seed")
                script = _path(args.get("script"), context)
                services: SettingsView = context.services
                report = await asyncio.to_thread(repro.report, training_python(services.settings), project,
                                                 script, [int(seed)] if seed is not None else None)
                artifacts = [_existing(p, context) for p in args.get("artifacts") or []]
                data = await asyncio.to_thread(
                    registry.log_run, store, experiment, str(args.get("run_name") or "run"), args.get("config") or {},
                    args.get("metrics") or {}, int(seed) if seed is not None else None, tags, artifacts, report)
                if "commit" not in git:
                    data["warning"] = git["git"]
                elif git["dirty"]:
                    data["warning"] = "uncommitted changes: the commit alone does not reproduce this run"
                return _result("ml_log log", data)
            if operation == "import_tensorboard":
                events = await asyncio.to_thread(formats.read_tensorboard, _existing(args.get("path"), context))
                data = await asyncio.to_thread(registry.import_tensorboard, store, experiment,
                                               str(args.get("run_name") or Path(str(args.get("path"))).name), events)
                data["tags_imported"] = sorted(events["tags"])
                return _result("ml_log import_tensorboard", data)
            if operation == "import_wandb":
                folder = _existing(args.get("path"), context, "wandb run folder")
                data = await asyncio.to_thread(registry.import_wandb, store, experiment,
                                               str(args.get("run_name") or folder.name), folder)
                return _result("ml_log import_wandb", data)
            if operation == "chart":
                all_runs = await asyncio.to_thread(registry.runs, store, args.get("experiment"))
                series = registry.curves(all_runs, str(args["metric"]))
                path = await asyncio.to_thread(_chart, series, str(args["metric"]), _outputs(context),
                                               bool(args.get("log_y")))
                return _result("ml_log chart", {"runs": [s["label"] for s in series]}, [path])
            return ToolResult.failure("operation: log, import_tensorboard, import_wandb or chart")
        except ERRORS as exc:
            return ToolResult.failure(f"not done: {exc}")
