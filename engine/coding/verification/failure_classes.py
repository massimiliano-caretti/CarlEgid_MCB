"""
Deterministic classification of a failing test.

A small model that reads "3 tests failed" often "fixes" the code when the real problem is the environment: a
package that is not installed, a program missing on the computer, a port in use, the network. The classes below
are decided from the failure text alone (no model call) and drive the repair note: each kind carries the hint of
what to do, so the agent reports a missing dependency instead of rewriting the code around it, checks its own
new test before the code when the assertion lives there, and so on.

  syntax       a SyntaxError / IndentationError / parse error in the code
  import       an import inside the project fails (moved or renamed symbol or module)
  dependency   a package of the environment is missing (not a module of the project)
  environment  a program, file, service, port, permission or the network is missing
  api          a call does not match a signature (wrong arguments, missing attribute)
  timeout      the test timed out
  assertion    the behaviour differs from what the test expects
  bad_test     the failing assertion is inside a test the agent wrote or changed this turn
  unknown      none of the above

A missing file (FileNotFoundError, ENOENT) inside an assertion (the failure is an assertion, or the file error was
raised while an assert was evaluated) is an assertion failure: the code under test looked for the wrong file or the
test checks that a file exists. Outside an assertion (a fixture, the setup) it stays an environment problem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SYNTAX, IMPORT, DEPENDENCY, ENVIRONMENT, API = "syntax", "import", "dependency", "environment", "api"
TIMEOUT, ASSERTION, BAD_TEST, UNKNOWN = "timeout", "assertion", "bad_test", "unknown"

HINTS = {
    SYNTAX: "a syntax error in the code: fix the file at the line shown, nothing else",
    IMPORT: "an import inside the project fails (a moved or renamed module or symbol): fix the import or the definition",
    DEPENDENCY: "a package is not installed in the environment: do not rewrite the code around it; use install_package "
                "or tell the user what to install",
    ENVIRONMENT: "the environment lacks something (a program, a file, a service, a port, the network, a permission): "
                 "report it to the user instead of changing the code",
    API: "a call does not match the function's signature or attributes: check the definition you changed, or the "
         "library's API, before anything else",
    TIMEOUT: "the test timed out: look for a blocking call or an endless loop in the changed code",
    ASSERTION: "the behaviour differs from what the test expects: fix the code (or the test only if the test is wrong)",
    BAD_TEST: "the failing assertion is in a test you wrote or changed this turn: check the test itself before the code",
}

SYNTAX_PATTERN = re.compile(r"SyntaxError|IndentationError|TabError|Unexpected token|unterminated string|error TS1\d{3}|"
                            r"expected ';'|Parse error|ParseError", re.IGNORECASE)
MODULE_PATTERN = re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'|"
                            r"ImportError: cannot import name '(\w+)' from '([\w.]+)'|"
                            r"Cannot find module '([^']+)'|Cannot find package '([^']+)'|"
                            r"No module named ([\w.]+)")
ENVIRONMENT_PATTERN = re.compile(r"command not found|PermissionError|EACCES|Permission denied|Connection refused|ECONNREFUSED|"
                                 r"Network is unreachable|Name or service not known|Temporary failure in name resolution|"
                                 r"Address already in use|EADDRINUSE|could not connect|FileNotFoundError|ENOENT|"
                                 r"No such file or directory|unable to open database|is not installed|not available on this|"
                                 r"executable file not found|No display|(?-i:\bDISPLAY\b)", re.IGNORECASE)
API_PATTERN = re.compile(r"TypeError: .*(unexpected keyword argument|positional argument|takes \d+ positional|"
                         r"missing \d+ required|not callable|is not a function|is not iterable|object is not subscriptable)|"
                         r"AttributeError: .*has no attribute|NameError: name '.*' is not defined|"
                         r"TypeError: Cannot read propert", re.IGNORECASE)
# The environment evidence that is only a missing file (see the module docstring)
FILE_MISSING_PATTERN = re.compile(r"FileNotFoundError|ENOENT|No such file or directory", re.IGNORECASE)
TIMEOUT_PATTERN = re.compile(r"TimeoutError|timed out|Timeout of \d+|exceeded timeout", re.IGNORECASE)
ASSERTION_PATTERN = re.compile(r"AssertionError|\bassert\b|Expected .* Received|expect\(|AssertionFailed|"
                               r"assertion failed|FAIL:|toEqual|toBe\(", re.IGNORECASE)
# Python tracebacks, JS stacks, and pytest's own "path.py:N: Error" / "path.py:N: in test" lines (review 2026-10-29)
FRAME_PATTERN = re.compile(r'File "([^"]+)", line (\d+)|\(([^()]+\.(?:js|ts|jsx|tsx|mjs)):(\d+):\d+\)|^\s+at .*\(([^()]+):\d+:\d+\)'
                           r'|^([^\s:"()]+\.py):(\d+): ', re.MULTILINE)


@dataclass(frozen=True)
class FailureClass:
    kind: str
    detail: str = ""                 # what was missing / where the assertion is

    @property
    def hint(self) -> str:
        return HINTS.get(self.kind, "")


def project_modules(root: Path) -> set[str]:
    """Top-level names importable from the project: packages, modules and the ones under src/."""
    names: set[str] = set()
    for base in (root, root / "src", root / "lib"):
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith((".", "_")) or entry.name in ("node_modules", "venv", "tests", "test"):
                continue
            if entry.is_dir() and ((entry / "__init__.py").exists() or (entry / "package.json").exists()):
                names.add(entry.name)
            elif entry.suffix in (".py", ".js", ".ts", ".mjs"):
                names.add(entry.stem)
    return names


def _last_frame(text: str) -> str:
    """Path of the innermost frame of a traceback ("" when there is none)."""
    frames = [next(group for group in match.groups() if group) for match in FRAME_PATTERN.finditer(text)
              if any(match.groups())]
    paths = [frame for frame in frames if not frame.isdigit()]
    return paths[-1] if paths else ""


def _in_changed_tests(frame: str, changed_tests: set[str]) -> bool:
    if not frame or not changed_tests:
        return False
    normalized = frame.replace("\\", "/")
    return any(normalized == test or normalized.endswith("/" + test) or test.endswith("/" + normalized) for test in changed_tests)


def _assertion_failure(text: str) -> bool:
    """The failure is an assertion (AssertionError, a failed `assert`, an expectation of a JS runner, DID NOT RAISE)."""
    return bool(ASSERTION_PATTERN.search(text)) or "DID NOT RAISE" in text


def classify_failure(text: str, *, modules: set[str] | None = None, changed_tests: set[str] | None = None) -> FailureClass:
    """The class of one failure from its text (traceback, assertion message, runner output)."""
    text = text or ""
    if SYNTAX_PATTERN.search(text):
        return FailureClass(SYNTAX)
    module_match = MODULE_PATTERN.search(text)
    if module_match:
        missing, symbol, symbol_module, node_module, node_package, bare = module_match.groups()
        name = missing or symbol_module or node_module or node_package or bare or ""
        top = name.split(".")[0].split("/")[0]
        detail = f"{symbol} from {name}" if symbol else name
        if top in (modules or set()) or name.startswith("."):
            return FailureClass(IMPORT, detail)
        return FailureClass(DEPENDENCY, detail)
    environment = [match.group(0) for match in ENVIRONMENT_PATTERN.finditer(text)]
    file_only = bool(environment) and all(FILE_MISSING_PATTERN.fullmatch(found) for found in environment)
    if environment and not (file_only and _assertion_failure(text)):
        return FailureClass(ENVIRONMENT, environment[0])
    if TIMEOUT_PATTERN.search(text):
        return FailureClass(TIMEOUT)
    frame = _last_frame(text)
    if API_PATTERN.search(text):
        return FailureClass(BAD_TEST if _in_changed_tests(frame, changed_tests or set()) else API, frame)
    if _assertion_failure(text):
        return FailureClass(BAD_TEST if _in_changed_tests(frame, changed_tests or set()) else ASSERTION, frame)
    if _in_changed_tests(frame, changed_tests or set()):
        return FailureClass(BAD_TEST, frame)
    return FailureClass(UNKNOWN)


def classify_failures(texts: dict[str, str], *, modules: set[str] | None = None,
                      changed_tests: set[str] | None = None) -> dict[str, FailureClass]:
    """test id -> class, for the failures of one run."""
    return {test_id: classify_failure(text, modules=modules, changed_tests=changed_tests) for test_id, text in texts.items()}


def classification_note(classes: dict[str, FailureClass]) -> str:
    """Lines for the repair note: one per kind found, with the tests and the hint ("" when nothing is known)."""
    by_kind: dict[str, list[str]] = {}
    details: dict[str, set[str]] = {}
    for test_id, cls in classes.items():
        if cls.kind == UNKNOWN:
            continue
        by_kind.setdefault(cls.kind, []).append(test_id)
        if cls.detail and cls.kind in (DEPENDENCY, IMPORT, ENVIRONMENT):
            details.setdefault(cls.kind, set()).add(cls.detail)
    if not by_kind:
        return ""
    lines = ["Why the tests fail (classified from the failure text):"]
    for kind, tests in by_kind.items():
        shown = ", ".join(tests[:5]) + (f" (+{len(tests) - 5} more)" if len(tests) > 5 else "")
        extra = f" [{', '.join(sorted(details[kind]))}]" if kind in details else ""
        lines.append(f"- {kind}{extra}: {HINTS[kind]} — {shown}")
    return "\n".join(lines)
