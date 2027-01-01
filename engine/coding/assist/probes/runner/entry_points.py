"""Public entry points: probe the functions changed in a turn, or one function by name."""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.assist.probes.report import ProbeReport

from engine.coding.assist.probes.runner.execution import run_probes, sandbox_executor, _job_folder
from engine.coding.assist.probes.runner.selection import ALL_MODES, Executor, ProbeOptions, logger, select_targets
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def _python(context: "ToolContext | None", root: Path, python: str | None) -> str:
    if python:
        return python
    if context is None:
        return sys.executable
    from engine.coding.strategies.test_runner import project_python
    services: SettingsView = context.services
    return project_python(root, str(getattr(services.settings.agent, "python_executable", "") or sys.executable))


def _options(context: "ToolContext | None", options: ProbeOptions | None, budget_s: float | None,
             max_functions: int | None) -> ProbeOptions:
    if options is None:
        agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
        options = ProbeOptions.from_settings(agent) if agent is not None else ProbeOptions()
    options = replace(options)                                        # the caller's object is never changed
    if budget_s:
        options.budget_s = float(budget_s)
    if max_functions:
        options.max_functions = int(max_functions)
    return options


async def _probe(context, root: Path, changes, modes, options: ProbeOptions, executor, work_dir, python,
                 only: str = "", require_isolation: bool = False) -> ProbeReport:
    started = time.monotonic()
    try:
        root = Path(root).resolve()
        targets, skipped = await asyncio.to_thread(select_targets, root, list(changes),
                                                   max_functions=options.max_functions, only=only)
        if not targets:
            return ProbeReport(skipped=skipped, not_run="no changed Python function can be probed")
        report_box = ProbeReport()
        folder = Path(work_dir) if work_dir else _job_folder(context)
        folder.mkdir(parents=True, exist_ok=True)
        if executor is None:
            if context is None:
                return ProbeReport(skipped=skipped, not_run="no sandbox available (no tool context)")
            if require_isolation:
                from engine.coding.assist.api_cards import sandbox_isolated
                if not await asyncio.to_thread(sandbox_isolated, context):
                    # automatic probes import the project's code: never on the host without a dialog
                    return ProbeReport(skipped=skipped, not_run="no isolated sandbox (bubblewrap unavailable or the "
                                                                "sandbox is off): the project's code is not run")
            executor = sandbox_executor(context, folder, root, report_box)
        if context is not None and hasattr(context, "status"):
            try:
                await context.status(f"Probing {len(targets)} changed function(s)")
            except Exception as exc:
                logger.debug("Probe status update failed: %s", exc)
        report = await run_probes(root, targets, tuple(modes), options, folder, executor, _python(context, root, python))
        report.skipped = skipped + report.skipped
        report.sandbox = report.sandbox or report_box.sandbox
        report.duration_s = time.monotonic() - started
        return report
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Runtime probes failed: %s", exc, exc_info=True)
        return ProbeReport(not_run=f"internal error: {type(exc).__name__}: {exc}", duration_s=time.monotonic() - started)


async def probe_changes(context: "ToolContext | None", root: Path, changes: list[tuple[Path, str | None]], *,
                        modes: tuple[str, ...] | list[str] = ALL_MODES, budget_s: float | None = None,
                        max_functions: int | None = None, options: ProbeOptions | None = None,
                        executor: Executor | None = None, work_dir: Path | None = None,
                        python: str | None = None, require_isolation: bool = True) -> ProbeReport:
    """
    Probes the functions changed in the turn (`changes`: checkpoints.turn_changes, (path, original text | None)).
    budget_s / max_functions override the settings (agent.probe_budget_s 40, agent.probe_max_functions 8).
    require_isolation (default): without an isolated sandbox nothing runs (these probes start without a dialog).
    """
    return await _probe(context, root, changes, modes, _options(context, options, budget_s, max_functions),
                        executor, work_dir, python, require_isolation=require_isolation)


def parse_target(target: str) -> tuple[str, str]:
    """"path/to/file.py:func" / "file.py::Class.method" -> (path, qualname); ("", "") when malformed."""
    text = (target or "").strip()
    path, separator, qualname = text.replace("::", ":").rpartition(":")
    qualname = qualname.strip().removesuffix("()")
    if not separator or not path.strip() or not qualname or not all(p.isidentifier() for p in qualname.split(".")):
        return "", ""
    return path.strip(), qualname


def _turn_original(context: "ToolContext | None", file: Path) -> tuple[bool, str | None]:
    """(changed in the turn, original text) of a file from the chat's checkpoints."""
    checkpoints = getattr(getattr(context, "services", None), "checkpoints", None)
    if checkpoints is None:
        return False, None
    try:
        for path, original in checkpoints.turn_changes(context.conversation_id):
            if Path(path).resolve() == file:
                return True, original
    except Exception as exc:
        logger.debug("Turn changes not available for the probe: %s", exc)
    return False, None


async def probe_function(context: "ToolContext | None", root: Path, target: str,
                         modes: tuple[str, ...] | list[str] = ALL_MODES, budget_s: float | None = None, *,
                         options: ProbeOptions | None = None, executor: Executor | None = None,
                         work_dir: Path | None = None, python: str | None = None,
                         original: str | None = None) -> ProbeReport:
    """
    Probes ONE function given as "path/to/file.py:function_name" (or Class.method for static / class methods),
    changed or not. The old version for the differential mode: `original` when given, else the file's original
    text in this turn's checkpoint (none when the file did not change in the turn).
    """
    path, qualname = parse_target(target)
    if not path:
        return ProbeReport(not_run="target must look like path/to/file.py:function_name")
    root = Path(root).resolve()
    file = (root / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
    if not file.is_file() or file.suffix != ".py":
        return ProbeReport(not_run=f"Python file not found: {path}")
    if original is None:
        _, original = _turn_original(context, file)
    options = _options(context, options, budget_s, 1)
    return await _probe(context, root, [(file, original)], modes, options, executor, work_dir, python, only=qualname)
