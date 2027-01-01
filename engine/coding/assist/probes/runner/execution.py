"""Configuration of the probe script, analysis of its results and the execution (sandbox or local)."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.complexity import complexity_findings
from engine.coding.assist.probes.differential import behaviour_changes
from engine.coding.assist.probes.edge_cases import edge_findings
from engine.coding.assist.probes.report import ProbeReport

from engine.coding.assist.probes.runner.selection import (
    ALL_MODES, COMPLEXITY, DIFFERENTIAL, EDGE, Executor, KEEP_RUNS, PREVIOUS_TEXT, PROBE_FOLDER, PROBE_SCRIPT,
    PROCESS_MARGIN_S, ProbeOptions, ProbeTarget,
)

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext


# --------------------------------------------------------------------------- #
# Configuration of the probe script
# --------------------------------------------------------------------------- #

def build_config(root: Path, targets: list[ProbeTarget], folder: Path, options: ProbeOptions,
                 modes: tuple[str, ...] | list[str]) -> dict:
    """The script's JSON config; writes the old versions under <folder>/previous/<rel>."""
    entries = []
    for target in targets:
        wanted = [m for m in modes if m in ALL_MODES]
        if DIFFERENTIAL in wanted and not target.differential:
            wanted.remove(DIFFERENTIAL)
        display = target.qualname
        cases = inputs.edge_cases(target.signature, display, options.max_inputs) \
            if (EDGE in wanted or DIFFERENTIAL in wanted) else []
        if EDGE not in wanted and DIFFERENTIAL in wanted:
            cases = [c for c in cases if not c.heavy]
        if EDGE in wanted and options.extra_cases is not None and not target.signature.skip_reason:
            labels = {case.label for case in cases}                 # RSN-7: the structure's cases, same rules
            cases += [case for case in options.extra_cases(target.signature, display) if case.label not in labels]
        if options.record_inputs and DIFFERENTIAL in wanted:      # agent.kept_behaviour_check: colliding records
            from engine.coding.assist.probes import records
            keys = records.record_keys(target.old_text, target.file.read_text(encoding="utf-8", errors="replace"))
            labels = {case.label for case in cases}
            cases += [case for case in records.record_cases(target.signature, display, keys)
                      if case.label not in labels]
        entry = {"id": target.id, "file": str(target.file), "module": target.module, "qualname": target.qualname,
                 "kind": target.kind, "cases": [c.to_dict() for c in cases], "guessed": target.signature.guessed,
                 "complexity": None, "old_file": None}
        if COMPLEXITY in wanted:
            plan = inputs.sized_plan(target.signature, display)
            if plan is not None:
                entry["complexity"] = {**plan.template(), "sizes": list(options.sizes), "repeats": options.repeats,
                                       "time_cap_s": options.complexity_cap_s}
            else:
                wanted.remove(COMPLEXITY)
        if DIFFERENTIAL in wanted:
            old_file = folder / "previous" / target.rel
            old_file.parent.mkdir(parents=True, exist_ok=True)
            old_file.write_text(target.old_text or "", encoding="utf-8")
            entry["old_file"] = str(old_file)
        entry["modes"] = wanted
        entry["previous"] = "new" if target.old_node is None else ("same" if target.differential else "signature")
        entries.append(entry)
    return {"root": str(root), "output": str(folder / "result.json"), "max_seconds": options.budget_s,
            "per_call_timeout_s": options.call_timeout_s, "repr_chars": options.repr_chars, "targets": entries}


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def analyse(config: dict, data: dict, options: ProbeOptions, targets: list[ProbeTarget] | None = None) -> ProbeReport:
    """Findings of every probed target (pure: config + the script's JSON)."""
    report = ProbeReport(stopped=str(data.get("stopped") or ""))
    results = {entry.get("id"): entry for entry in data.get("targets") or []}
    notes = {t.id: t.note for t in targets or [] if t.note}
    for target in config.get("targets") or []:
        entry = results.get(target["id"])
        if entry is None:
            report.skipped.append(f"{target['id']}: not reached (time budget)")
            continue
        if entry.get("import_error"):
            report.skipped.append(f"{target['id']}: import failed ({entry['import_error'][:120]})")
            continue
        report.probed.append(target["id"])
        summaries = []
        if EDGE in target["modes"]:
            findings, summary = edge_findings(target, entry)
            report.findings += findings
            summaries.append(summary)
        if COMPLEXITY in target["modes"]:
            findings, summary = complexity_findings(target, entry.get("complexity"), target_n=options.target_n,
                                                    max_s=options.max_extrapolated_s,
                                                    flag_exponent=options.flag_exponent)
            report.findings += findings
            summaries.append(summary)
        if DIFFERENTIAL in target["modes"]:
            findings, summary = behaviour_changes(target, entry)
            report.findings += findings
            summaries.append(summary)
        elif target.get("previous") in PREVIOUS_TEXT:
            summaries.append(PREVIOUS_TEXT[target["previous"]])
        if notes.get(target["id"]):
            summaries.append(notes[target["id"]])
        report.summaries[target["id"]] = "; ".join(s for s in summaries if s)
    return report


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #

def _job_folder(context: "ToolContext") -> Path:
    from engine.coding.workspace.scratch import scratch_dir

    base = scratch_dir(context) / PROBE_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    runs = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in runs[:max(0, len(runs) - KEEP_RUNS + 1)]:
        shutil.rmtree(old, ignore_errors=True)
    folder = base / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{time.monotonic_ns() % 10**6:06d}"
    folder.mkdir(parents=True)
    return folder


def sandbox_executor(context: "ToolContext", folder: Path, root: Path, report: ProbeReport) -> Executor:
    """The chat's sandbox: purpose "tests", network off, the project read-only, only the job folder writable."""
    from engine.sandbox import core as sandbox

    async def run(command: list[str], cwd: Path, timeout_s: float, env: dict[str, str]) -> tuple[int, str]:
        plan = sandbox.plan_for(context, purpose=sandbox.PURPOSE_TESTS, writable=[folder], readable=[root], cwd=root,
                                network=False, timeout_s=timeout_s, include_project=False)
        report.sandbox = plan.describe()
        run_result = await sandbox.run_sandboxed(plan, command, cwd, timeout_s, extra_env=env,
                                                 workspace=context.workspace, label="probe changed functions")
        return run_result.code, (run_result.output or "") + ("\n" + run_result.note() if run_result.note() else "")
    return run


async def local_executor(command: list[str], cwd: Path, timeout_s: float, env: dict[str, str]) -> tuple[int, str]:
    """Plain subprocess WITHOUT the sandbox: tests and callers that already isolate the run."""
    import os

    from engine.core.platform import spawn

    process = await spawn.start(*command, cwd=str(cwd), env={**os.environ, **env},      # off the loop (PERF1)
                                stdin=asyncio.subprocess.DEVNULL,
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout_s)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return 124, "timeout"
    return process.returncode or 0, output.decode("utf-8", "replace")


def _environment(root: Path) -> dict[str, str]:
    import os

    pythonpath = os.pathsep.join(str(p) for p in (root, root / "src") if p.is_dir())
    return {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": pythonpath, "PYTHONUNBUFFERED": "1"}


async def run_probes(root: Path, targets: list[ProbeTarget], modes, options: ProbeOptions, folder: Path,
                     executor: Executor, python: str) -> ProbeReport:
    """Config -> script in the job folder -> executor -> analysis."""
    config = build_config(root, targets, folder, options, modes)
    shutil.copyfile(PROBE_SCRIPT, folder / "probe_script.py")
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    command = [python, str(folder / "probe_script.py"), str(folder / "config.json")]
    code, output = await executor(command, root, options.budget_s + PROCESS_MARGIN_S, _environment(root))
    try:
        data = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tail = (output or "")[-600:].strip()
        return ProbeReport(not_run=f"the probe process wrote no result (exit code {code})" + (f": {tail}" if tail else ""))
    report = analyse(config, data, options, targets)
    if code not in (0, None) and not data.get("done"):
        report.stopped = report.stopped or f"the probe process ended with exit code {code}"
    return report
