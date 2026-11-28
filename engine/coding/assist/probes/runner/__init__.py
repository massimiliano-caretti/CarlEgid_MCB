"""
Runtime probes of the functions changed in a turn: a small model cannot "simulate execution in its head", so the
changed code is EXECUTED on generated inputs and the facts come back as a compact note.

    report = await probe_changes(context, root, checkpoints.turn_changes(cid))       # end of a coding turn
    report = await probe_function(context, root, "calc.py:dedupe", ["complexity"])   # probe_function tool
    report.note(1500)          # text for the model ("" when nothing was probed)
    report.to_dict()           # card data

Pipeline (each step a separate module):
  1. selection (here)      Python files only; new functions or functions whose AST changed. Skipped: test files,
                           dunders, instance methods / properties (they need an instance; static and class methods
                           and module functions are probed), nested functions, functions whose body does I/O or
                           process / network work (open, subprocess, os.remove, socket, requests, sleep ... a
                           heuristic: the sandbox protects the project anyway), modules that run code at import,
                           required parameters whose type cannot be generated. Priority: public before _private,
                           then file order, up to max_functions.
  2. inputs.py             edge cases and the sized template from annotations / defaults / names
  3. probe_script.py       copied into a job folder of the chat's scratch area and run in the SANDBOX (purpose
                           "tests", network off, the project READ-ONLY, only the job folder writable) with the
                           project's Python; the old version of each changed file is written under
                           <job>/previous/<same relative path> for the differential mode
  4. edge_cases.py, complexity.py, differential.py   results -> findings; report.py renders them
Async functions are probed (asyncio.run in the script); generators are consumed (first 1000 items).
Bounded: budget_s for the whole process (watchdog in the script + sandbox timeout), max_functions, max_inputs per
function, a per-call timeout, sizes and repetitions of the complexity run, the note's character budget. Never
raises into the caller: any internal problem becomes `report.not_run`. No model call.

The execution is injectable (`executor`: async (command, cwd, timeout_s, env) -> (exit code, output)), so tests run
the script without the sandbox; the default is the chat's sandbox.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: selection, execution, entry_points. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import ast
import asyncio
import json
import logging
import shutil
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.complexity import (DEFAULT_FLAG_EXPONENT, DEFAULT_MAX_S, DEFAULT_TARGET_N,
                                                    complexity_findings)
from engine.coding.assist.probes.differential import behaviour_changes
from engine.coding.assist.probes.edge_cases import edge_findings
from engine.coding.assist.probes.report import ProbeReport

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.coding.assist.probes.runner.selection import (
    ALL_MODES, CLASS, COMPLEXITY, DIFFERENTIAL, EDGE, Executor, FUNCTION, HERE, INSTANCE_ONLY, KEEP_RUNS,
    PREVIOUS_TEXT, PROBE_FOLDER, PROBE_SCRIPT, PROCESS_MARGIN_S, ProbeOptions, ProbeTarget, SIDE_EFFECT_CALLS,
    SIDE_EFFECT_METHODS, SIDE_EFFECT_MODULES, STATIC, changed_functions, logger, module_name, module_runs_code,
    select_targets, side_effect, _decorators, _dotted, _functions, _skip_reason,
)
from engine.coding.assist.probes.runner.execution import (
    analyse, build_config, local_executor, run_probes, sandbox_executor, _environment, _job_folder,
)
from engine.coding.assist.probes.runner.entry_points import (
    parse_target, probe_changes, probe_function, _options, _probe, _python, _turn_original,
)
