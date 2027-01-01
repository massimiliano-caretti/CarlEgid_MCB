"""
Running the harness and reading its result (agent.test_evidence): no model call, never raises.

    table = await observe(root, ["wallet/ledger.py"], executor, python="python3", node="node")
    table.modules            # per module: its API and the rows the harness recorded
    table.not_run            # why nothing ran ("" when something did)

The executor is injectable, as for the runtime probes (async (command, cwd, timeout_s, env) -> (code, output)): the
turn passes the chat's sandbox (network off, the project read-only, only the job folder writable); tests pass a
plain subprocess. One process per language, bounded by the plan's budget plus a margin.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.assist.test_evidence.api import ModuleApi, read_module
from engine.coding.assist.test_evidence.js_harness import JS_HARNESS
from engine.coding.assist.test_evidence.plan import module_plan
from engine.coding.assist.test_evidence.values import JS, PY

Executor = Callable[[list[str], Path, float, dict], Awaitable[tuple[int, str]]]
HARNESS_PY = Path(__file__).with_name("py_harness.py")
DEFAULT_BUDGET_S = 8.0
PROCESS_MARGIN_S = 4.0
MAX_FILES = 3


@dataclass
class ObservedModule:
    api: ModuleApi
    plan: dict
    result: dict = field(default_factory=dict)        # the harness's entry for the module (rows, setup, error)


@dataclass
class ObservedTable:
    modules: list[ObservedModule] = field(default_factory=list)
    not_run: str = ""
    seconds: float = 0.0

    @property
    def rows(self) -> int:
        return sum(len(t.get("rows", [])) for m in self.modules for t in m.result.get("targets", []))


async def _run_language(language: str, modules: list[ObservedModule], root: Path, folder: Path, executor: Executor,
                        python: str, node: str, budget_s: float, per_call_s: float) -> str:
    plan = {"root": str(root), "max_seconds": budget_s, "per_call_timeout_s": per_call_s,
            "modules": [m.plan for m in modules]}
    (folder / f"plan_{language}.json").write_text(json.dumps(plan), encoding="utf-8")
    result_path = folder / f"result_{language}.json"
    if language == PY:
        shutil.copyfile(HARNESS_PY, folder / "py_harness.py")
        # -B: no bytecode written into the project (-I ignores PYTHONDONTWRITEBYTECODE)
        command = [python, "-I", "-B", str(folder / "py_harness.py"), str(folder / f"plan_{language}.json"),
                   str(result_path)]
        env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
    else:
        (folder / "js_harness.mjs").write_text(JS_HARNESS, encoding="utf-8")
        command = [node, str(folder / "js_harness.mjs"), str(folder / f"plan_{language}.json"), str(result_path)]
        env = {"NODE_NO_WARNINGS": "1"}
    code, output = await executor(command, root, budget_s + PROCESS_MARGIN_S, env)
    try:
        data = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tail = " ".join((output or "").split())[-300:]
        return f"the {language} harness wrote no result (exit code {code})" + (f": {tail}" if tail else "")
    for module, entry in zip(modules, data.get("modules") or []):
        module.result = entry
        _merge_walks(module)
    return ""


def _merge_walks(module: ObservedModule) -> None:
    """The calls a walk added become part of the plan (so a replay on a changed copy makes them too); no walk is
    made again."""
    results = {t["name"]: t for t in module.result.get("targets") or []}
    for target in module.plan["targets"]:
        result = results.get(target.get("key") or target["name"]) or {}
        added = result.get("added") or {}
        entries = target["methods"] if target["kind"] == "class" else [target]
        for entry in entries:
            cases, varied = added.get(entry["name"], [[], []])
            if cases:
                entry["cases"] = entry["cases"] + cases
                entry["varied"] = entry["varied"] + varied
                entry["edges"] = list(entry.get("edges") or []) + [False] * len(cases)
                entry["walked"] = list(entry.get("walked") or []) + list(range(len(entry["cases"]) - len(cases),
                                                                               len(entry["cases"])))
            entry["explore"] = []


async def observe(root: Path, files: list[str], executor: Executor, folder: Path, *, python: str = "python3",
                  node: str = "node", budget_s: float = DEFAULT_BUDGET_S, per_call_s: float = 1.0,
                  same_calls: ObservedTable | None = None) -> ObservedTable:
    """The observed-behaviour table of up to MAX_FILES source files (Python and JavaScript). same_calls: make the
    calls of that earlier table again (its plans), e.g. on a mutant of the code, so the rows compare one to one."""
    import time

    started = time.monotonic()
    table = ObservedTable()
    root = Path(root).resolve()
    try:
        if same_calls is not None:
            table.modules = [ObservedModule(m.api, json.loads(json.dumps(m.plan))) for m in same_calls.modules]
        for rel in files[:MAX_FILES] if same_calls is None else []:
            api = read_module(Path(root), rel)
            if api is None or not api.names:
                continue
            table.modules.append(ObservedModule(api, module_plan(api, Path(root))))
        if not table.modules:
            table.not_run = "no Python or JavaScript module with a public function or class"
            return table
        problems = []
        for language in (PY, JS):
            mine = [m for m in table.modules if m.api.language == language and m.plan["targets"]]
            if not mine:
                continue
            if language == JS and not shutil.which(node):
                problems.append("node is not installed")
                continue
            problem = await _run_language(language, mine, Path(root), folder, executor, python, node, budget_s,
                                          per_call_s)
            if problem:
                problems.append(problem)
        problems += [f"{m.api.path}: {m.result['error']}" for m in table.modules if m.result.get("error")]
        if not table.rows:
            table.not_run = "; ".join(problems) or "no call could be made"

    except Exception as exc:                                  # a help: never breaks the turn
        table.not_run = f"{type(exc).__name__}: {exc}"[:300]
    table.seconds = round(time.monotonic() - started, 2)
    return table


__all__ = ["DEFAULT_BUDGET_S", "Executor", "ObservedModule", "ObservedTable", "observe"]
