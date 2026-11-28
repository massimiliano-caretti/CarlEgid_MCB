"""
Spectrum-based fault localization (SBFL, Ochiai): an extra signal of engine/coding/analysis/localization/.

When the failing tests of a bug are known (ids in the request or the recent messages), the failing tests' files and
a few related test files are run ONCE with per-test line coverage; a line executed by many failing tests and few
passing ones is suspicious:

    ochiai(line) = failed(line) / sqrt(total_failed * (failed(line) + passed(line)))

Lines are folded into functions (the best line of each function) and files (the best function), and merged into the
file ranking and the deterministic symbol picks of the localization.

Coverage collection (Python / pytest only; anything else is skipped):
  - a small pytest plugin (written to the work folder, loaded with -p) records the lines of the project's files that
    each test executes: with coverage.py's engine when the project's interpreter has it (fast C tracer), else with
    sys.settrace (slower, still bounded);
  - the run goes through the executor it is given (the agent passes the same sandbox as run_tests) with a time
    budget; the plugin stops the session when the budget is used, so a slow suite yields a partial spectrum or none.
Nothing is installed; without failing tests, pytest, or any failing test reproduced, the signal is simply absent.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

Executor = Callable[[list[str], Path, float, dict], Awaitable[tuple[int, str]]]

PLUGIN_MODULE = "carlegid_sbfl_plugin"
RESULT_FILE = "sbfl.json"
MAX_TEST_FILES = 6               # failing tests' files + related test files run at most
MAX_SUSPICIOUS = 8               # functions kept in the result
MIN_SCORE = 0.3                  # below this a function is not reported
DEFAULT_BUDGET_S = 40.0
MIN_BUDGET_S = 5.0

PLUGIN_SOURCE = r'''
"""CarlEgid fault localization: per-test line coverage of the project's files (written by engine/coding/spectrum.py)."""
import json
import os
import sys
import threading
import time

import pytest

_ROOT = os.path.realpath(os.environ.get("CARLEGID_SBFL_ROOT", "."))
_OUT = os.environ.get("CARLEGID_SBFL_OUT", "sbfl.json")
_DEADLINE = time.monotonic() + float(os.environ.get("CARLEGID_SBFL_BUDGET", "60"))
_SKIP = ("site-packages", "dist-packages", "/.venv/", "/venv/", "/node_modules/", "/.tox/", "/.git/")
_HERE = os.path.realpath(__file__)
_keep_cache = {}
_tests = {}
_tracer = "settrace"
_stopped = ""

try:
    import coverage as _coverage
except Exception:
    _coverage = None


def _keep(filename):
    keep = _keep_cache.get(filename)
    if keep is None:
        real = os.path.realpath(filename) if filename and not filename.startswith("<") else ""
        keep = bool(real) and real.startswith(_ROOT + os.sep) and real != _HERE and not any(s in real for s in _SKIP)
        _keep_cache[filename] = keep
    return keep


class _Settrace:
    def __init__(self):
        self.lines = {}

    def _local(self, frame, event, arg):
        if event == "line":
            self.lines.setdefault(frame.f_code.co_filename, set()).add(frame.f_lineno)
        return self._local

    def _global(self, frame, event, arg):
        if _keep(frame.f_code.co_filename):
            self.lines.setdefault(frame.f_code.co_filename, set()).add(frame.f_lineno)
            return self._local
        return None

    def start(self):
        self.lines = {}
        threading.settrace(self._global)
        sys.settrace(self._global)

    def stop(self):
        sys.settrace(None)
        threading.settrace(None)
        return self.lines


class _Coverage:
    def __init__(self):
        self.cov = _coverage.Coverage(data_file=None, config_file=False, include=[_ROOT + os.sep + "*"])

    def start(self):
        self.cov.erase()
        self.cov.start()

    def stop(self):
        self.cov.stop()
        data = self.cov.get_data()
        return {name: set(data.lines(name) or ()) for name in data.measured_files()}


_engine = None


def _make_engine():
    global _engine, _tracer
    if _engine is None:
        if _coverage is not None:
            try:
                _engine = _Coverage()
                _tracer = "coverage"
            except Exception:
                _engine = None
        if _engine is None:
            _engine = _Settrace()
            _tracer = "settrace"
    return _engine


def _relative(name):
    real = os.path.realpath(name)
    return os.path.relpath(real, _ROOT).replace(os.sep, "/")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global _stopped
    if time.monotonic() > _DEADLINE:
        _stopped = "budget"
        item.session.shouldstop = "CarlEgid spectrum: time budget used"
        _tests[item.nodeid] = {"failed": False, "lines": {}, "skipped": True}     # not traced: left out
        yield
        return
    engine = _make_engine()
    entry = _tests.setdefault(item.nodeid, {"failed": False, "lines": {}})
    engine.start()
    try:
        yield
    finally:
        lines = engine.stop()
        entry["lines"] = {_relative(name): sorted(numbers) for name, numbers in lines.items() if _keep(name) and numbers}


def pytest_runtest_logreport(report):
    entry = _tests.setdefault(report.nodeid, {"failed": False, "lines": {}})
    if report.failed:
        entry["failed"] = True
    if report.when == "call" and report.skipped:
        entry["skipped"] = True


def pytest_sessionfinish(session, exitstatus):
    try:
        with open(_OUT, "w", encoding="utf-8") as handle:
            json.dump({"tracer": _tracer, "stopped": _stopped, "tests": _tests}, handle)
    except OSError:
        pass
'''


@dataclass
class CaseSpectrum:
    test_id: str
    failed: bool
    lines: dict[str, set[int]] = field(default_factory=dict)      # project-relative path -> executed lines


@dataclass
class Suspicious:
    path: str
    name: str                    # qualified function name ("" = module level)
    start: int
    end: int
    line: int                    # most suspicious line
    score: float


@dataclass
class SpectrumResult:
    failed: int = 0
    passed: int = 0
    tracer: str = ""
    elapsed_s: float = 0.0
    partial: bool = False
    lines: dict[tuple[str, int], float] = field(default_factory=dict)
    functions: list[Suspicious] = field(default_factory=list)
    files: dict[str, float] = field(default_factory=dict)
    skipped: str = ""            # why there is no spectrum ("" = there is one)

    @property
    def usable(self) -> bool:
        return not self.skipped and self.failed > 0 and bool(self.functions or self.files)

    def note_line(self, limit: int = 4) -> str:
        if not self.usable:
            return ""
        items = [f"{s.path}:{s.line}" + (f" ({s.name})" if s.name else "") + f" {s.score:.2f}"
                 for s in self.functions[:limit]]
        return (f"Spectrum (Ochiai over {self.failed} failing / {self.passed} passing tests): " + "; ".join(items))


# --------------------------------------------------------------------------- #
# Scoring (pure)
# --------------------------------------------------------------------------- #

def ochiai(failed_covering: int, passed_covering: int, total_failed: int) -> float:
    """Ochiai suspiciousness of an element executed by failed_covering failing and passed_covering passing tests."""
    if failed_covering <= 0 or total_failed <= 0:
        return 0.0
    return failed_covering / math.sqrt(total_failed * (failed_covering + passed_covering))


def score_lines(spectra: list[CaseSpectrum], exclude=None) -> tuple[dict[tuple[str, int], float], int, int]:
    """({(path, line): ochiai}, failing tests, passing tests). exclude(path) -> True drops a file (e.g. test files)."""
    failed_count: dict[tuple[str, int], int] = {}
    passed_count: dict[tuple[str, int], int] = {}
    total_failed = sum(1 for s in spectra if s.failed)
    total_passed = len(spectra) - total_failed
    for spectrum in spectra:
        counts = failed_count if spectrum.failed else passed_count
        for path, lines in spectrum.lines.items():
            if exclude is not None and exclude(path):
                continue
            for line in lines:
                counts[(path, line)] = counts.get((path, line), 0) + 1
    scores = {key: ochiai(count, passed_count.get(key, 0), total_failed) for key, count in failed_count.items()}
    return scores, total_failed, total_passed


def fold(scores: dict[tuple[str, int], float], symbols_of: Callable[[str], list]) -> tuple[list[Suspicious], dict[str, float]]:
    """
    Functions (best line inside the innermost function) and files (best function) from line scores. symbols_of(path)
    returns SymbolInfo-like objects (path, name, kind, start, end).
    """
    by_file: dict[str, list[tuple[int, float]]] = {}
    for (path, line), score in scores.items():
        if score > 0:
            by_file.setdefault(path, []).append((line, score))
    functions: dict[tuple[str, str], Suspicious] = {}
    files: dict[str, float] = {}
    for path, lines in by_file.items():
        try:
            symbols = [s for s in symbols_of(path) if s.kind not in ("class", "interface", "struct", "module")]
        except Exception:
            symbols = []
        for line, score in lines:
            inside = [s for s in symbols if s.start <= line <= max(s.end, s.start)]
            symbol = min(inside, key=lambda s: s.end - s.start) if inside else None
            key = (path, symbol.name if symbol else "")
            current = functions.get(key)
            if current is None or score > current.score or (score == current.score and line < current.line):
                functions[key] = Suspicious(path, symbol.name if symbol else "", symbol.start if symbol else line,
                                            symbol.end if symbol else line, line, score)
            files[path] = max(files.get(path, 0.0), score)
    # Module-level lines (imports, definitions) run for every test: they rank only when nothing better exists
    ranked = sorted(functions.values(), key=lambda s: (-s.score, s.name == "", s.path, s.line))
    return ranked, files


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def selection(failing: list[str], related_tests: list[str], max_files: int = MAX_TEST_FILES) -> list[str]:
    """Test files to run: those of the failing pytest ids first, then related test files."""
    files: list[str] = []

    def inside(path: str) -> bool:                         # never an option ("-p...") nor a path out of the project
        parts = path.replace("\\", "/").split("/")       # (review 2026-10-29)
        return path.endswith(".py") and not path.startswith(("-", "/")) and ".." not in parts and ":" not in parts[0]

    for test_id in failing:
        file = test_id.split("::", 1)[0]
        if inside(file) and file not in files:
            files.append(file)
    for path in related_tests:
        if inside(path) and path not in files:
            files.append(path)
    return files[:max_files]


def parse_result(path: Path) -> tuple[list[CaseSpectrum], str, bool]:
    """(spectra, tracer, stopped by the budget) of the plugin's JSON."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], "", False
    spectra = []
    for test_id, entry in (data.get("tests") or {}).items():
        if not isinstance(entry, dict) or entry.get("skipped"):
            continue
        lines = {str(name): {int(n) for n in numbers} for name, numbers in (entry.get("lines") or {}).items()}
        if not lines and not entry.get("failed"):
            continue                                       # never ran (stopped by the budget)
        spectra.append(CaseSpectrum(str(test_id), bool(entry.get("failed")), lines))
    return spectra, str(data.get("tracer") or ""), bool(data.get("stopped"))


async def collect(root: Path, python: str, test_files: list[str], executor: Executor, work_dir: Path,
                  budget_s: float) -> tuple[list[CaseSpectrum], str, bool, str]:
    """(spectra, tracer, partial, problem) of one sandboxed pytest run of the test files."""
    from engine.coding.verification.frameworks import NO_COLOR_ENV, python_env

    work_dir.mkdir(parents=True, exist_ok=True)
    plugin_dir = work_dir / "sbfl_plugin"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / f"{PLUGIN_MODULE}.py").write_text(PLUGIN_SOURCE, encoding="utf-8")
    output = work_dir / RESULT_FILE
    output.unlink(missing_ok=True)
    env = dict(NO_COLOR_ENV)
    env.update(python_env(root))
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(plugin_dir), env.get("PYTHONPATH", "")) if part)
    env.update({"CARLEGID_SBFL_ROOT": str(root), "CARLEGID_SBFL_OUT": str(output),
                "CARLEGID_SBFL_BUDGET": f"{max(1.0, budget_s - 3.0):.1f}"})
    command = [python, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "-p", "no:cov",
               "-p", "no:randomly", "-p", "no:xdist", "-p", PLUGIN_MODULE, *test_files]
    try:
        code, text = await executor(command, root, budget_s, env)
    except Exception as exc:
        return [], "", False, f"run failed: {type(exc).__name__}: {exc}"
    spectra, tracer, stopped = parse_result(output)
    if not spectra:
        return [], tracer, stopped, "no per-test coverage collected" + (f" (exit {code})" if code else "")
    return spectra, tracer, stopped, ""


async def spectrum(root: Path, failing: list[str], related_tests: list[str], symbols_of: Callable[[str], list],
                   executor: Executor | None, work_dir: Path, python: str, budget_s: float = DEFAULT_BUDGET_S,
                   exclude=None) -> SpectrumResult:
    """The SBFL signal of a turn (never raises; `skipped` says why there is none)."""
    started = time.monotonic()
    result = SpectrumResult()
    try:
        files = selection(failing, related_tests)
        if not files:
            result.skipped = "no failing pytest test known"
            return result
        if executor is None:
            result.skipped = "no executor"
            return result
        if budget_s < MIN_BUDGET_S:
            result.skipped = "no time left"
            return result
        spectra, result.tracer, result.partial, problem = await collect(Path(root), python, files, executor,
                                                                        Path(work_dir), budget_s)
        if problem:
            result.skipped = problem
            return result
        scores, result.failed, result.passed = score_lines(spectra, exclude)
        if not result.failed:
            result.skipped = "the failing tests did not fail in the coverage run"
            return result
        result.lines = scores
        functions, result.files = fold(scores, symbols_of)
        result.functions = [s for s in functions if s.score >= MIN_SCORE][:MAX_SUSPICIOUS]
    except Exception as exc:                                  # a help: never a reason to fail the localization
        logger.warning("Spectrum-based localization skipped: %s", exc, exc_info=True)
        result.skipped = f"{type(exc).__name__}: {exc}"
    finally:
        result.elapsed_s = time.monotonic() - started
    return result


def pytest_python(root: Path, python: str) -> str | None:
    """The interpreter of a pytest project (None: not a pytest project, the spectrum is skipped)."""
    try:
        from engine.coding.verification.frameworks import detect_framework
        framework = detect_framework(Path(root), python)
    except Exception as exc:
        logger.debug("Test framework not detected for the spectrum: %s", exc)
        return None
    if framework is None or framework.name != "pytest":
        return None
    return framework.python or python
