"""
Delta debugging: the smallest input that still triggers the SAME failure (minimize_failure tool).

Causal debugging becomes a data-driven search instead of the model's guesswork: given an input file that makes a
command fail, ddmin (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing Input", TSE 2002) removes
chunks of it while the failure persists, down to a 1-minimal input (removing any single unit makes the failure go
away). A 3-line reproduction from a 2,000-line log is something a small model can reason about.

    ddmin(units, test, max_tests=200, budget_s=120)   pure algorithm over a list of units (lines or characters);
                                                      test(candidate) -> "fail" | "pass" | "unresolved" (async)
    minimize_failure(context, root, input_path, command, granularity="lines", budget_s=120, max_tests=200)
                                                      the input is COPIED into a per-call job folder in the chat's
                                                      scratch area; every candidate is written to that copy and the
                                                      command (with an `{input}` placeholder, required) runs in the
                                                      SANDBOX (purpose "tests", network off), like trace_execution.
                                                      The user's original file is never modified.

"fail" means the SAME failure as the original input: same exit class (error / timeout / signal) and the same
normalised error signature (engine/coding/lessons.error_signature; the exact exit code when no error line is
recognised), so the search cannot drift to a different bug (e.g. a SyntaxError of a truncated file). A run that
passes is "pass"; a different failure is "unresolved" (ddmin treats it as "not the failure").

Bounded: max_tests runs and a wall-clock budget (the current smallest failing input is returned when a bound
stops the search, with `one_minimal=False`). Results are cached per candidate. Deterministic; never raises into
the caller (errors become a MinimizeResult with ok=False). The executor is injectable for tests.
"""

from __future__ import annotations

import asyncio
import logging
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable, Sequence

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

FAIL, PASS, UNRESOLVED = "fail", "pass", "unresolved"
LINES, CHARS = "lines", "chars"
PLACEHOLDER = "{input}"
MINIMIZE_FOLDER = "minimize"
KEEP_RUNS = 3
MAX_INPUT_BYTES = 2_000_000
BASELINE_TIMEOUT_S = 60.0
MIN_RUN_TIMEOUT_S = 5.0
RUN_TIMEOUT_FACTOR = 4.0               # a candidate gets this many times the original run's duration (+ margin)
SHOWN_CHARS = 2500                     # minimal input shown in the result text

Test = Callable[[list], Awaitable[str]]
# (command line, cwd, timeout seconds) -> (exit code, output); exit code -1 + "Timed out..." output = timeout
Executor = Callable[[str, Path, float], Awaitable[tuple[int, str]]]


# --------------------------------------------------------------------------- #
# ddmin
# --------------------------------------------------------------------------- #

@dataclass
class DDResult:
    minimal: list                      # the smallest failing input found (units)
    tests: int                         # test runs actually executed (cache hits excluded)
    one_minimal: bool                  # True: removing any single unit no longer fails
    stopped: str = ""                  # "" | "max_tests" | "budget" | "input_does_not_fail"
    original_size: int = 0
    kept: list[int] = field(default_factory=list)   # 0-based positions of the kept units: with repeated lines the
    #                                                  text alone cannot say which copy was kept (review 2026-10-29)


def _split(items: list[int], parts: int) -> list[list[int]]:
    size, extra = divmod(len(items), parts)
    chunks, start = [], 0
    for index in range(parts):
        end = start + size + (1 if index < extra else 0)
        if end > start:
            chunks.append(items[start:end])
        start = end
    return chunks


async def ddmin(units: Sequence, test: Test, *, max_tests: int = 200, budget_s: float = 120.0,
                check_input: bool = True, clock: Callable[[], float] = time.monotonic) -> DDResult:
    """
    Classic ddmin over `units`. `test` receives a candidate list of units and returns "fail" (the failure is
    still there), "pass" or "unresolved"; an exception counts as "unresolved". With check_input the whole input is
    tested first (a passing input returns stopped="input_does_not_fail").
    """
    units = list(units)
    deadline = clock() + max(0.0, float(budget_s))
    cache: dict[tuple[int, ...], str] = {}
    counter = {"tests": 0}

    class _Stop(Exception):
        def __init__(self, reason: str):
            self.reason = reason

    async def outcome(indices: list[int]) -> str:
        key = tuple(indices)
        if key in cache:
            return cache[key]
        if counter["tests"] >= max_tests:
            raise _Stop("max_tests")
        if clock() >= deadline:
            raise _Stop("budget")
        counter["tests"] += 1
        try:
            result = await test([units[i] for i in indices])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("ddmin test raised: %s", exc)
            result = UNRESOLVED
        result = result if result in (FAIL, PASS, UNRESOLVED) else UNRESOLVED
        cache[key] = result
        return result

    current = list(range(len(units)))
    if check_input:
        try:
            if await outcome(current) != FAIL:
                return DDResult(units, counter["tests"], False, "input_does_not_fail", len(units))
        except _Stop as stop:
            return DDResult(units, counter["tests"], False, stop.reason, len(units))
    granularity = 2
    try:
        while len(current) >= 2:
            granularity = min(granularity, len(current))
            subsets = _split(current, granularity)
            reduced = False
            for subset in subsets:                                  # reduce to a subset
                if await outcome(subset) == FAIL:
                    current, granularity, reduced = subset, 2, True
                    break
            if not reduced and granularity > 2:                     # (with 2 parts the complements are the subsets)
                for subset in subsets:                              # reduce to a complement
                    removed = set(subset)
                    complement = [i for i in current if i not in removed]
                    if await outcome(complement) == FAIL:
                        current, granularity, reduced = complement, max(granularity - 1, 2), True
                        break
            if not reduced:
                if granularity >= len(current):
                    break                                           # every single unit is needed: 1-minimal
                granularity = min(granularity * 2, len(current))
    except _Stop as stop:
        return DDResult([units[i] for i in current], counter["tests"], False, stop.reason, len(units), current)
    return DDResult([units[i] for i in current], counter["tests"], True, "", len(units), current)


# --------------------------------------------------------------------------- #
# Units and failure identity
# --------------------------------------------------------------------------- #

def split_units(text: str, granularity: str = LINES) -> tuple[list[str], str]:
    """(units, granularity used): lines (with their line ends), or characters for chars / a single-line input."""
    if granularity != CHARS:
        lines = text.splitlines(keepends=True)
        if len(lines) > 1:
            return lines, LINES
    return list(text), CHARS


def exit_class(code: int | None, output: str) -> str:
    """ok | timeout | signal:N | error (a normal non-zero exit)."""
    if code == 0:
        return "ok"
    if code == -1 and (output or "").startswith("Timed out"):
        return "timeout"
    if code is not None and code < 0:
        return f"signal:{-code}"
    if code is not None and 128 < code <= 192:
        return f"signal:{code - 128}"
    return "error"


@dataclass(frozen=True)
class FailureIdentity:
    exit_class: str
    signature: str | None
    code: int | None

    @classmethod
    def of(cls, code: int | None, output: str) -> "FailureIdentity":
        from engine.coding.turn.lessons import error_signature
        try:
            signature = error_signature(output or "")
        except Exception:
            signature = None
        return cls(exit_class(code, output), signature, code)

    def describe(self) -> str:
        what = self.signature or f"exit code {self.code}"
        return what if self.exit_class in ("error", "ok") else f"{self.exit_class} ({what})"


def classify_run(original: FailureIdentity, code: int | None, output: str) -> str:
    """fail = the SAME failure as the original; pass = success; unresolved = a different failure."""
    if code == 0:
        return PASS
    current = FailureIdentity.of(code, output)
    if current.exit_class != original.exit_class:
        return UNRESOLVED
    if original.exit_class == "timeout":
        return FAIL
    if original.signature is not None:
        return FAIL if current.signature == original.signature else UNRESOLVED
    return FAIL if current.code == original.code else UNRESOLVED


# --------------------------------------------------------------------------- #
# minimize_failure
# --------------------------------------------------------------------------- #

@dataclass
class MinimizeResult:
    ok: bool                            # a minimization ran (the failure was reproduced)
    text: str                           # compact summary for the model
    minimal_path: str = ""
    minimal: str = ""
    original_units: int = 0
    minimal_units: int = 0
    granularity: str = LINES
    tests: int = 0
    one_minimal: bool = False
    stopped: str = ""
    failure: str = ""                   # the failure kept during the search (signature or exit code)
    data: dict = field(default_factory=dict)


def _job_folder(context: "ToolContext | None", work_dir: Path | None) -> Path:
    if work_dir is not None:
        base = Path(work_dir)
    else:
        from engine.coding.workspace.scratch import scratch_dir
        base = scratch_dir(context) / MINIMIZE_FOLDER
    base.mkdir(parents=True, exist_ok=True)
    runs = sorted((p for p in base.iterdir() if p.is_dir() and p.name.startswith("run-")), key=lambda p: p.stat().st_mtime)
    for old in runs[:max(0, len(runs) - KEEP_RUNS + 1)]:
        shutil.rmtree(old, ignore_errors=True)
    folder = base / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{time.monotonic_ns() % 10**6:06d}"
    folder.mkdir(parents=True)
    return folder


def _sandbox_executor(context: "ToolContext", root: Path, folder: Path) -> Executor:
    from engine.sandbox import core as sandbox

    async def run(command: str, cwd: Path, timeout_s: float) -> tuple[int, str]:
        plan = sandbox.plan_for(context, purpose=sandbox.PURPOSE_TESTS, writable=[folder], cwd=root, network=False,
                                timeout_s=timeout_s)
        result = await sandbox.run_sandboxed(plan, command, cwd, timeout_s, workspace=context.workspace,
                                             label=f"minimize_failure {command}"[:200])
        return result.code, result.output or ""
    return run


def _write(path: Path, text: str) -> None:
    """Exactly these characters (no newline translation: a CRLF input stays CRLF)."""
    path.write_text(text, encoding="utf-8", newline="")


def _ranges(numbers: list[int]) -> str:
    parts: list[list[int]] = []
    for number in numbers:
        if parts and number == parts[-1][1] + 1:
            parts[-1][1] = number
        else:
            parts.append([number, number])
    return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in parts)


def _kept_lines(original: list[str], minimal: list[str]) -> list[int]:
    """1-based numbers of the original lines kept (minimal is a subsequence of original)."""
    kept, position = [], 0
    for index, line in enumerate(original):
        if position < len(minimal) and line == minimal[position]:
            kept.append(index + 1)
            position += 1
    return kept


def _display(path: Path, context) -> str:
    try:
        from engine.coding.workspace.paths import display_path
        return str(display_path(path, context))
    except Exception:
        return str(path)


async def minimize_failure(context: "ToolContext | None", root: Path | str, input_path: str, command: str,
                           granularity: str = LINES, budget_s: float = 120.0, max_tests: int = 200, *,
                           executor: Executor | None = None, work_dir: Path | None = None) -> MinimizeResult:
    """
    Minimizes `input_path` (relative to root, or absolute) for `command` (must contain `{input}`, replaced by the
    shell-quoted path of the candidate copy). Never modifies the original; never raises.
    """
    try:
        return await _minimize(context, Path(root), input_path, command, granularity, budget_s, max_tests,
                               executor, work_dir)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("minimize_failure failed: %s", exc, exc_info=True)
        return MinimizeResult(False, f"minimize_failure failed: {type(exc).__name__}: {exc}")


async def _minimize(context, root: Path, input_path: str, command: str, granularity: str, budget_s: float,
                    max_tests: int, executor: Executor | None, work_dir: Path | None) -> MinimizeResult:
    command = str(command or "").strip()
    if PLACEHOLDER not in command:
        return MinimizeResult(False, "command must contain the {input} placeholder where the input file path goes "
                                     "(e.g. \"python parse.py {input}\")")
    root = root.resolve()
    source = Path(str(input_path or "")).expanduser()
    source = (source if source.is_absolute() else root / source).resolve()
    if not source.is_file():
        return MinimizeResult(False, f"input file not found: {input_path}")
    if source.stat().st_size > MAX_INPUT_BYTES:
        return MinimizeResult(False, f"input too large to minimize ({source.stat().st_size} bytes, at most "
                                     f"{MAX_INPUT_BYTES})")
    try:
        text = source.read_bytes().decode("utf-8")        # line ends kept as they are (CRLF stays CRLF)
    except UnicodeDecodeError:
        return MinimizeResult(False, "the input is not UTF-8 text: only text inputs can be minimized")
    granularity = CHARS if str(granularity or "").lower().startswith("char") else LINES
    units, granularity = split_units(text, granularity)
    budget_s = max(5.0, float(budget_s or 120.0))
    max_tests = max(2, int(max_tests or 200))
    folder = _job_folder(context, work_dir)
    candidate_path = folder / "work" / source.name
    candidate_path.parent.mkdir(parents=True, exist_ok=True)
    run = executor or _sandbox_executor(context, root, folder)
    line = command.replace(PLACEHOLDER, shlex.quote(str(candidate_path)))
    started = time.monotonic()

    _write(candidate_path, text)
    code, output = await run(line, root, min(BASELINE_TIMEOUT_S, budget_s))
    baseline_seconds = time.monotonic() - started
    if code == 0:
        return MinimizeResult(False, "The command does not fail on the original input (exit code 0): nothing to "
                                     f"minimize.\nOutput (tail):\n{(output or '')[-1500:]}", granularity=granularity,
                              tests=1, original_units=len(units))
    original = FailureIdentity.of(code, output)
    run_timeout = max(MIN_RUN_TIMEOUT_S, baseline_seconds * RUN_TIMEOUT_FACTOR + 2.0)
    if original.exit_class == "timeout":
        run_timeout = max(run_timeout, min(BASELINE_TIMEOUT_S, budget_s))
    if context is not None and hasattr(context, "status"):
        try:
            await context.status(f"Minimizing {source.name} ({len(units)} {granularity})")
        except Exception as exc:
            logger.debug("Minimize status update failed: %s", exc)

    async def test(candidate: list[str]) -> str:
        _write(candidate_path, "".join(candidate))
        remaining = budget_s - (time.monotonic() - started)
        result_code, result_output = await run(line, root, max(1.0, min(run_timeout, remaining)))
        return classify_run(original, result_code, result_output)

    remaining = max(0.0, budget_s - (time.monotonic() - started))
    result = await ddmin(units, test, max_tests=max_tests - 1, budget_s=remaining, check_input=False)
    minimal_text = "".join(result.minimal)
    minimal_path = folder / f"minimal-{source.name}"
    _write(minimal_path, minimal_text)
    try:
        _write(candidate_path, minimal_text)
    except OSError:
        pass
    tests = result.tests + 1
    unit_name = "lines" if granularity == LINES else "characters"
    head = (f"Minimal failing input: {len(result.minimal)} of {len(units)} {unit_name} "
            f"({tests} runs, {time.monotonic() - started:.0f} s). Failure kept: {original.describe()}.")
    if result.one_minimal:
        head += " 1-minimal: removing any single remaining unit makes this failure go away."
    else:
        reason = {"max_tests": "the run limit", "budget": "the time budget"}.get(result.stopped, result.stopped)
        head += f" Stopped by {reason}: smaller inputs may still fail (run again on the minimal file to continue)."
    lines = [head]
    if granularity == LINES:
        kept = [index + 1 for index in result.kept] or _kept_lines(units, result.minimal)
        lines.append(f"Kept lines of the original: {_ranges(kept)}")
    shown = minimal_text if len(minimal_text) <= SHOWN_CHARS else minimal_text[:SHOWN_CHARS] + "\n[... truncated]"
    lines.append(f"Saved to {_display(minimal_path, context)} (original untouched). Minimal input:\n```\n{shown}\n```")
    lines.append("Next: explain why exactly these parts trigger the failure, write a test with this input, then fix.")
    return MinimizeResult(True, "\n".join(lines), str(minimal_path), minimal_text, len(units), len(result.minimal),
                          granularity, tests, result.one_minimal, result.stopped, original.describe(),
                          {"command": line, "folder": str(folder)})
