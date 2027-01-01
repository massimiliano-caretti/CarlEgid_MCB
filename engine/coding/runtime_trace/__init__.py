"""
Runtime execution trace for debugging (trace_execution tool; LDB, ACL Findings 2024: block-level runtime values
help models locate bugs better than prints; Microsoft debug-gym).

    py_tracer.py   standalone Python tracer (sys.monitoring on 3.12+, sys.settrace before): project files only,
                   block granularity, loops collapsed, bounded summaries of big objects, exceptions with locals
    js_hook.js     Node.js best effort (`--require`): arguments / returns / exceptions of the exported functions
    targets.py     target parsing (pytest id, script + args, module:function(args)) and focus
    render.py      compact text within a character budget

run_trace() runs the tracer in the SANDBOX of the agent's code (engine/sandbox/core/, purpose "tests": task
profile, network off, resource limits) with the project's Python / node, from a per-call folder in the chat's
scratch area (the engine folder itself is hidden by the task profile). Bounded: max_events, max_seconds (watchdog
in the runner + process timeout), per-function detailed calls; deterministic (PYTHONHASHSEED=0, no clocks).
Languages other than Python and JavaScript/TypeScript get "not supported" with the alternative (temporary prints).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.runtime_trace.render import RenderedTrace, render_trace
from engine.coding.runtime_trace.targets import (JAVASCRIPT, PYTHON, UNSUPPORTED, Focus, TraceTarget, files_in_text,
                                                 parse_focus, parse_target)
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
PY_TRACER = HERE / "py_tracer.py"
JS_HOOK = HERE / "js_hook.js"
TRACE_FOLDER = "trace"
KEEP_RUNS = 3
PROCESS_MARGIN_S = 30                   # interpreter / pytest start-up and result writing beyond the trace budget
SAMPLE_ITERATIONS = 2                   # first and last iterations of a loop kept, the middle collapsed
CALLS_PER_FUNCTION = 4                  # detailed calls per function (later calls: only if they raise)
FULL_TRACE_CHARS = 200_000
JS_PRECISION = ("LOWER PRECISION (JavaScript best effort): only calls of exported functions, with arguments, "
                "return values and exceptions; no block-level values")

__all__ = ["TraceOutcome", "run_trace", "parse_target", "parse_focus", "render_trace", "TraceTarget", "Focus"]


@dataclass
class TraceOutcome:
    ok: bool                            # a trace was produced (the target itself may have failed)
    text: str
    failed: bool = False                # the traced target failed (test failed, exception, timeout)
    outcome: str = ""                   # the "Outcome: ..." line
    language: str = ""
    sandbox: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)
    full_path: str = ""


def settings_values(agent) -> tuple[int, int, float]:
    """(max_chars, max_events, max_seconds) from agent.trace_* (defaults when missing)."""
    def number(name, default, cast):
        try:
            value = cast(getattr(agent, name, default) or default)
            return value if value > 0 else default
        except (TypeError, ValueError):
            return default
    return number("trace_max_chars", 6000, int), number("trace_max_events", 400, int), number("trace_max_seconds", 60.0, float)


def output_budget(context: "ToolContext", setting: int) -> int:
    """The setting, never above the tool output cap, lowered on small context windows (~half the window in chars)."""
    services: SettingsView = context.services
    agent = services.settings.agent
    cap = min(int(setting), int(getattr(agent, "max_tool_output_chars", 12000) or 12000))
    try:
        from engine.tools.files.files import planned_context_tokens
        tokens = planned_context_tokens(context)
    except Exception:
        tokens = 0
    if tokens > 0:
        cap = min(cap, max(1500, tokens // 2))
    return max(cap, 800)


def default_focus(context: "ToolContext", root: Path) -> Focus:
    """Project files changed in the turn + files in the frames of the debugging reproduction's failure."""
    files: list[Path] = []
    checkpoints = getattr(context.services, "checkpoints", None)
    try:
        for path, _ in (checkpoints.turn_changes(context.conversation_id) if checkpoints is not None else []):
            resolved = Path(path).resolve()
            if resolved.suffix in (".py", ".js", ".cjs", ".ts") and resolved.is_file() and resolved.is_relative_to(root):
                files.append(resolved)
    except Exception as exc:
        logger.debug("Turn changes not available for the trace focus: %s", exc)
    try:
        from engine.agents.modes import debug_mode
        session = debug_mode.session_for(context)
        if session is not None and session.protocol.failure:
            files += files_in_text(session.protocol.failure, root)
    except Exception as exc:
        logger.debug("Debug failure not available for the trace focus: %s", exc)
    return Focus(list(dict.fromkeys(files)), [])


def _job_folder(context: "ToolContext") -> Path:
    from engine.coding.workspace.scratch import scratch_dir

    base = scratch_dir(context) / TRACE_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    runs = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in runs[:max(0, len(runs) - KEEP_RUNS + 1)]:
        shutil.rmtree(old, ignore_errors=True)
    folder = base / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{time.monotonic_ns() % 10**6:06d}"
    folder.mkdir(parents=True)
    return folder


def _python_command(target: TraceTarget, root: Path, folder: Path, focus: Focus, python: str, max_events: int,
                    max_seconds: float, backend: str) -> tuple[list[str], dict]:
    tracer = folder / "py_tracer.py"
    shutil.copyfile(PY_TRACER, tracer)
    config = {"root": str(root), "kind": target.kind, "label": target.label, "output": str(folder / "trace.json"),
              "focus_files": [str(p) for p in focus.files], "focus_functions": focus.functions,
              "max_events": max_events, "max_seconds": max_seconds, "sample_iterations": SAMPLE_ITERATIONS,
              "calls_per_function": CALLS_PER_FUNCTION, "backend": backend, "exclude": [str(folder)]}
    if target.kind == "pytest":
        config["pytest_args"] = ["-q", "--tb=short", "--no-header", "-p", "no:cacheprovider", *target.pytest_args]
    elif target.kind == "script":
        config["script"], config["argv"] = str(target.script), target.argv
    else:
        config["module"], config["call"] = target.module, target.call
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    pythonpath = os.pathsep.join(str(p) for p in (root, root / "src") if p.is_dir())   # ";" on Windows
    env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": pythonpath, "PYTHONUNBUFFERED": "1"}
    return [python, str(tracer), str(folder / "config.json")], env


def _node_command(target: TraceTarget, root: Path, folder: Path, focus: Focus, max_events: int,
                  max_seconds: float) -> tuple[list[str] | None, dict, str]:
    node = shutil.which("node")
    if node is None:
        return None, {}, ("node is not installed: the JavaScript trace is not available. Alternative: add temporary "
                          "console.log calls marked `// DEBUG` at the suspicious lines, run, and remove them after the fix.")
    hook = folder / "js_hook.js"
    shutil.copyfile(JS_HOOK, hook)
    config = {"root": str(root), "output_dir": str(folder), "focus_files": [str(p) for p in focus.files],
              "focus_functions": focus.functions, "max_events": max_events, "max_seconds": max_seconds,
              "calls_per_function": CALLS_PER_FUNCTION, "label": target.label, "kind": target.kind}
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    env = {"CARLEGID_TRACE_CONFIG": str(folder / "config.json")}
    loaders: list[str] = []
    source = Path(target.module or str(target.script or ""))
    if source.suffix in (".ts", ".cts", ".mts", ".tsx"):
        if (root / "node_modules" / "ts-node").is_dir():
            loaders = ["--require", "ts-node/register"]
        elif (root / "node_modules" / "tsx").is_dir():
            loaders = ["--require", "tsx/cjs"]
        else:
            return None, {}, ("TypeScript needs ts-node or tsx in the project's node_modules for the trace (best effort). "
                              "Alternative: temporary console.log calls marked `// DEBUG`, or trace the compiled JavaScript.")
    if target.kind == "call":
        import ast as _ast
        call_node = _ast.parse(target.call, mode="eval").body
        path_parts = []
        func = call_node.func
        while isinstance(func, _ast.Attribute):
            path_parts.insert(0, func.attr)
            func = func.value
        path_parts.insert(0, func.id)
        try:
            args = [_ast.literal_eval(a) for a in call_node.args]
            kwargs = {k.arg: _ast.literal_eval(k.value) for k in call_node.keywords}
            arguments = [json.dumps(a) for a in args] + ([json.dumps(kwargs)] if kwargs else [])
        except (TypeError, ValueError):
            return None, {}, "JavaScript call arguments must be JSON-compatible literals (numbers, strings, lists, dicts)"
        accessor = "".join(f"[{json.dumps(p)}]" for p in path_parts)
        script = (f"const m = require({json.dumps(target.module)});"
                  f"Promise.resolve().then(() => m{accessor}({', '.join(arguments)}))"
                  ".then((v) => { const s = require('util').inspect(v, {depth: 1, breakLength: Infinity}).slice(0, 200);"
                  " global.__carlegidTraceOutcome({kind: 'call', exit_code: 0, status: 'returned', value: s});"
                  " console.log(s); },"
                  " (e) => { global.__carlegidTraceOutcome({kind: 'call', exit_code: 1, status: 'raised',"
                  " exception: `${e && e.name}: ${e && e.message}`}); process.exitCode = 1; });")
        return [node, *loaders, "--require", str(hook), "-e", script], env, ""
    if target.kind == "node_test":
        env["NODE_OPTIONS"] = f'--require "{hook}"'          # the test runner starts a process per file
        return [node, *loaders, "--test", str(target.script), *target.argv], env, ""
    return [node, *loaders, "--require", str(hook), str(target.script), *target.argv], env, ""


def _merge_js(folder: Path) -> dict:
    merged: dict = {"calls": [], "dropped_calls": {}, "events": 0, "stopped": ""}
    outcome = None
    for file in sorted(folder.glob("js_trace_*.json")):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in ("runtime", "backend", "target", "format"):
            merged.setdefault(key, data.get(key))
        merged["calls"] += data.get("calls") or []
        for name, count in (data.get("dropped_calls") or {}).items():
            merged["dropped_calls"][name] = merged["dropped_calls"].get(name, 0) + count
        merged["events"] += int(data.get("events") or 0)
        merged["stopped"] = merged["stopped"] or data.get("stopped") or ""
        if data.get("calls") or outcome is None:
            outcome = data.get("outcome") or outcome
    merged["outcome"] = outcome or {}
    for index, call in enumerate(sorted(merged["calls"], key=lambda c: (c.get("id") or 0)), 1):
        call["id"] = index
    merged["calls"] = sorted(merged["calls"], key=lambda c: c["id"])
    return merged


async def run_trace(context: "ToolContext", target_text: str, focus_entries=None, max_events: int | None = None,
                    path: str = ".", backend: str = "auto") -> TraceOutcome:
    """Runs the target under the tracer in the sandbox and returns the compact trace."""
    from engine.coding.workspace.paths import resolve_code_path
    from engine.coding.strategies.test_runner import project_python
    from engine.sandbox import core as sandbox

    root = resolve_code_path(str(path or "."), context).resolve()
    path_note = ""
    if root.is_file():
        # Trial 2026-12-12 (task 12): path="planner/recurrence.py", meaning "trace this file", answered "folder not
        # found" and the step was lost. A file given as path is a focus entry; the trace runs from the project.
        traced_file = root
        project = resolve_code_path(".", context).resolve()
        root = project if project.is_dir() and _path_inside(traced_file, project) else traced_file.parent
        focus_entries = [*_entries(focus_entries), str(traced_file)]
        path_note = (f"(path is a file: traced from the project folder with {traced_file.name} in the focus; path is "
                     f"the project folder, focus the files or functions to watch.)")
    if not root.is_dir():
        return TraceOutcome(False, f"folder not found: {root} (path is the project folder; put files or functions "
                                   f"to watch in focus)")
    target = parse_target(target_text, root)
    if target.language == UNSUPPORTED:
        return TraceOutcome(False, target.error, language=UNSUPPORTED)
    services: SettingsView = context.services
    agent = services.settings.agent
    max_chars, default_events, max_seconds = settings_values(agent)
    try:
        events = max(10, min(int(max_events or default_events), 5000))
    except (TypeError, ValueError):
        events = default_events
    focus = parse_focus(focus_entries, root) if focus_entries else default_focus(context, root)
    automatic_focus = not focus_entries
    entry_only = all(p in target.entry_files for p in focus.files) and not focus.functions
    if focus.empty() or (automatic_focus and entry_only):
        focus = Focus()                                     # the test file alone would hide the code under test
    elif target.entry_files:
        focus.files = list(dict.fromkeys([*focus.files, *target.entry_files]))
    folder = _job_folder(context)
    if target.language == PYTHON:
        python = project_python(root, str(agent.python_executable))
        command, env = _python_command(target, root, folder, focus, python, events, max_seconds, backend)
        precision = ""
    else:
        command, env, problem = _node_command(target, root, folder, focus, events, max_seconds)
        if command is None:
            return TraceOutcome(False, problem, language=JAVASCRIPT)
        precision = JS_PRECISION
    timeout = max_seconds + PROCESS_MARGIN_S
    plan = sandbox.plan_for(context, purpose=sandbox.PURPOSE_TESTS, writable=[folder, root], cwd=root, network=False,
                            timeout_s=timeout)
    await context.status(f"Tracing {target.label[:80]}")
    run = await sandbox.run_sandboxed(plan, command, root, timeout, extra_env=env, workspace=context.workspace,
                                      label=f"trace_execution {target.label}"[:200])
    output = run.output or ""
    if target.language == PYTHON:
        try:
            data = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            note = run.note() if hasattr(run, "note") else ""
            return TraceOutcome(False, "The trace could not be produced (the tracer did not write its result).\n"
                                f"Exit code {run.code}. {note}\nOutput (tail):\n{output[-2000:]}",
                                language=PYTHON, sandbox=plan.describe())
        data["target"] = data.get("target") or target.label
    else:
        data = _merge_js(folder)
        data["target"] = target.label
        if not data.get("outcome"):
            data["outcome"] = {"kind": target.kind, "exit_code": run.code,
                               "status": "passed" if run.code == 0 else "FAILED"}
    if target.kind in ("pytest", "node_test") and data.get("outcome", {}).get("status") == "passed" and run.code not in (0, None):
        data["outcome"]["status"] = "FAILED" if run.code == 1 else "error"
    focus_names = focus.functions
    rendered: RenderedTrace = render_trace(data, max_chars=output_budget(context, max_chars), focus_functions=focus_names,
                                           output_tail=output[-6000:], precision_note=precision,
                                           full_path=_display(folder / "trace.txt", context))
    try:
        (folder / "trace.txt").write_text(rendered.full_text[:FULL_TRACE_CHARS], encoding="utf-8")
    except OSError:
        pass
    focus_line = f"Focus: {focus.describe(root)}" + (" (automatic)" if automatic_focus else "")
    text = rendered.text.replace("\n", f"\n{focus_line}\n", 1) if "\n" in rendered.text else rendered.text
    if not plan.isolated and plan.profile != "off":
        text += "\n(Sandbox: resource limits only, file system isolation not available on this machine.)"
    if path_note:
        text += "\n" + path_note
    return TraceOutcome(True, text, rendered.failed, rendered.outcome, target.language, plan.describe(), data,
                        str(folder / "trace.txt"))


def _path_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _entries(focus_entries) -> list:
    """The focus argument as a list (it may come as a comma separated string)."""
    if not focus_entries:
        return []
    if isinstance(focus_entries, str):
        return [part for part in focus_entries.replace("\n", ",").split(",") if part.strip()]
    return list(focus_entries)


def _display(path: Path, context: "ToolContext") -> str:
    try:
        from engine.coding.workspace.paths import display_path
        return str(display_path(path, context))
    except Exception:
        return str(path)
