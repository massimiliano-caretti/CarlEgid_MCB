"""
Failing-test pre-fetch: the failure and the code on its path, before the first step (agent.failing_test_prefetch).

When a coding request names failing pytest tests ("tests/test_x.py::test_y fails", "... fallisce"), the code runs
them ONCE in the run_tests sandbox before the model's first step and hands the model, as one step note:
  - the outcome and the essential part of the failure (native tracebacks: file, line and function of every frame)
  - the source of the functions on the failure path that belong to the project (the test first, then the code it
    reached, innermost last), with line numbers
Why: in the benchmark traces (scripts/bench/waste_report.py) the failing-test tasks spent most of their generated tokens
on exploratory print scripts and reads to discover what one test run plus the code on the traceback show, and every
tool call is a full model step. This is deterministic, bounded in time and characters, and never raises.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_TESTS = 3                     # test ids run (the first ones named)
DEFAULT_BUDGET_S = 60.0           # time budget of the run (agent.failing_test_prefetch_max_s)
OUTPUT_CHARS = 2500               # failure text shown
CODE_CHARS = 5000                 # source shown, all functions together
MAX_FUNCTIONS = 4
FUNCTION_MAX_LINES = 60
NOTE_TITLE = "## The failing test, run before you started"


@dataclass
class PathFunction:
    """A function of the project on the failure path and the line of the frame inside it."""
    path: str
    name: str
    start: int
    end: int
    line: int


def pytest_ids(text: str) -> list[str]:
    """pytest test ids (file.py::name) the text names as failing, at most MAX_TESTS."""
    from engine.coding.analysis.localization import failing_test_ids
    # an id starting with "-" would reach pytest as an option ("-pmod.py::x" loads a plugin): never passed on
    return [test_id for test_id in failing_test_ids(text)
            if ".py::" in test_id and not test_id.startswith("-")][:MAX_TESTS]


def wanted(loop, request_text: str) -> bool:
    """Main coding turn on an open project with computer access, not plan / fast, naming failing pytest tests."""
    config, context = loop._config, loop._ctx
    if not (config.coding and config.stream_to_user):
        return False
    if (not getattr(context, "project_root", None) or not getattr(context, "computer_access", False)
            or getattr(context, "restricted", False) or getattr(context, "plan_mode", False)
            or getattr(context, "effort", "normal") == "fast"):
        return False
    return bool(pytest_ids(request_text))


def enabled(settings, lean: bool = False) -> bool:
    """agent.failing_test_prefetch: on | off | auto (auto = lean harness turns only); the model's override wins."""
    from engine.agents.strategy.strategy_overrides import agent_of

    value = getattr(agent_of(settings), "failing_test_prefetch", "auto")
    mode = "off" if value is False else "on" if value is True else str(value or "auto").strip().lower()
    return mode == "on" or (mode == "auto" and lean)


def failure_text(output: str, limit: int = OUTPUT_CHARS, quiet: bool = False) -> str:
    """The essential part of a pytest -q --tb=native output: from the first failure section, the end kept. quiet
    (agent.prompt_diet): pytest's own frames and its warnings summary left out first (prompt_diet.drop_pytest_noise)."""
    text = (output or "").strip()
    if quiet:
        from engine.coding.assist.prompt_diet import drop_pytest_noise
        text = drop_pytest_noise(text)
    for marker in ("= FAILURES =", "= ERRORS =", "Traceback (most recent call last)"):
        position = text.find(marker)
        if position >= 0:
            text = text[text.rfind("\n", 0, position) + 1:]
            break
    if len(text) <= limit:
        return text
    head = limit // 3
    return f"{text[:head]}\n[...]\n{text[-(limit - head):]}"


def path_functions(output: str, facts) -> list[PathFunction]:
    """
    Functions of the project on the failure path, from the Python frames of the output: the test functions first
    (they state the expectation), then the code they reached in call order; one entry per function.
    """
    from engine.coding.analysis.localization import _by_name, is_test_path, map_to_repo, parse_stack_frames

    by_name = _by_name(facts.files)
    frames = [f for f in parse_stack_frames(output) if f.language == "python"]
    frames.sort(key=lambda f: -f.rank)                    # outermost first: test -> code under test
    found: list[PathFunction] = []
    seen: set[tuple[str, str]] = set()
    for frame in frames:
        path = map_to_repo(frame.file, facts.root, facts.files, by_name)
        if not path:
            continue
        symbols = [s for s in facts.symbols_of(path) if s.start <= frame.line <= s.end]
        if not symbols:
            continue
        symbol = min(symbols, key=lambda s: s.end - s.start)   # innermost definition containing the line
        key = (symbol.path, symbol.name)
        if key in seen:
            continue
        seen.add(key)
        found.append(PathFunction(symbol.path, symbol.name, symbol.start, symbol.end, frame.line))
    tests = [f for f in found if is_test_path(f.path)]
    code = [f for f in found if not is_test_path(f.path)]
    return (tests[:1] + code)[:MAX_FUNCTIONS] if code else tests[:MAX_FUNCTIONS]


def function_source(root: Path, function: PathFunction, max_lines: int = FUNCTION_MAX_LINES) -> str:
    """Numbered lines of the function (a long one is cut around the frame's line)."""
    try:
        lines = (Path(root) / function.path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    start, end = function.start, min(function.end, len(lines))
    if end - start + 1 > max_lines:
        start = max(function.start, function.line - max_lines // 2)
        end = min(end, start + max_lines - 1)
    marked = [f"{number:>5}{'>' if number == function.line else ' '} {lines[number - 1]}" for number in range(start, end + 1)]
    return "\n".join(marked)


def build_note(test_ids: list[str], code: int, output: str, root: Path, functions: list[PathFunction],
               quiet: bool = False) -> str:
    """The step note: outcome, failure, code on the path (within CODE_CHARS); quiet: see failure_text."""
    named = ", ".join(test_ids)
    if code == 0:
        return (f"{NOTE_TITLE}\n`pytest {' '.join(test_ids)}` PASSES on the current code (exit code 0): check the request "
                f"again before changing anything - maybe the failure needs another input or environment.")
    parts = [f"{NOTE_TITLE}\n`pytest {' '.join(test_ids)}` (exit code {code}), run once by the system before your first "
             f"step. Use it instead of re-running the test or writing scripts to explore: read the code below, "
             f"fix the root cause, then run_tests on {named}.",
             f"### Failure\n```\n{failure_text(output, quiet=quiet)}\n```"]
    used = 0
    blocks = []
    for function in functions:
        source = function_source(root, function)
        if not source or used + len(source) > CODE_CHARS:
            continue
        used += len(source)
        blocks.append(f"{function.path}:{function.start}-{function.end} ({function.name}; '>' = line of the frame)\n"
                      f"```\n{source}\n```")
    if blocks:
        parts.append("### Code on the failure path\n" + "\n".join(blocks))
    return "\n\n".join(parts)


async def run_tests(loop, test_ids: list[str], budget_s: float) -> tuple[int, str] | None:
    """The named tests in the run_tests sandbox (None: not a pytest project, or the run could not start)."""
    from engine.coding.analysis import spectrum
    from engine.coding.verification.frameworks import NO_COLOR_ENV, python_env
    from engine.coding.verification.loop_hooks import sandboxed_executor, verification_work_dir

    services, context = loop._services, loop._ctx
    root = Path(context.project_root)
    python = await asyncio.to_thread(spectrum.pytest_python, root, str(services.settings.agent.python_executable))
    if python is None:
        return None
    work_dir = verification_work_dir(services, context)      # a temporary chat: its own tmp/ folder
    env = {**NO_COLOR_ENV, **python_env(root)}
    command = [python, "-m", "pytest", "-q", "--tb=native", "--no-header", "-p", "no:cacheprovider", *test_ids]
    execute = sandboxed_executor(context, [root, work_dir])
    return await asyncio.wait_for(execute(command, root, budget_s, env), budget_s + 15)


async def prepare(loop, request_text: str, lean: bool = False) -> str:
    """
    Runs the named failing tests and adds the note; returns the test output ("" when nothing ran) so the
    localization can rank the files on its frames. Never raises.
    """
    try:
        services = loop._services
        if not enabled(services.settings, lean) or not wanted(loop, request_text):
            return ""
        from engine.coding.analysis import failing_test_reproduced
        from engine.coding.analysis.localization import project_facts
        from engine.core.i18n import msg

        test_ids = pytest_ids(request_text)
        from engine.agents.strategy import pre_step_budget
        budget = pre_step_budget.limited(loop, float(getattr(services.settings.agent, "failing_test_prefetch_max_s",
                                                             DEFAULT_BUDGET_S) or DEFAULT_BUDGET_S))
        await loop._ctx.status(msg("Running the failing test"))
        started = time.monotonic()
        outcome = await run_tests(loop, test_ids, budget)
        if outcome is None:
            return ""
        code, output = outcome
        root = Path(loop._ctx.project_root)
        facts = await asyncio.to_thread(project_facts, root, 1.0)
        functions = await asyncio.to_thread(path_functions, output, facts) if code else []
        from engine.coding.assist import prompt_diet       # agent.prompt_diet (off): without pytest's own frames
        loop.add_note(build_note(test_ids, code, output, root, functions, quiet=prompt_diet.on(loop)))
        if code and output and failing_test_reproduced.enabled(loop):
            failing_test_reproduced.mark(loop, test_ids, output, root, functions)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("failing_test_prefetch", f"{len(test_ids)} tests, exit {code}, {len(functions)} functions in "
                        f"{time.monotonic() - started:.1f} s", problem=False)
        return output
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: never a reason to fail the turn
        logger.warning("Failing-test pre-fetch skipped: %s", exc, exc_info=True)
        return ""
