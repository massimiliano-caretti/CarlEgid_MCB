"""
Rule-based "suggested next step" after a tool result, for small models (item 18: tool use).

A large model knows what usually comes after a tool result (a failing test -> look at the failing line; an edit
whose old_text was not found -> read the file again). A small model often repeats the same call or answers too
early. Here a few deterministic rules turn the facts of the loop into ONE short line appended to the tool result:

    Next step: the first failing test is test_parse (tests/unit/app/test_cli.py:42): read_file tests/unit/app/test_cli.py at line 30.

Known prerequisites (unread file, missing submodule/model, failed package install) always keep their specific recovery,
including on a repeated failure. Otherwise the first match wins; a hint equal to the previous one is skipped:
  - the same tool failed 2+ times in a row            -> a different approach (alternatives that are available), not
    for red tests after an edit: the failing test and its place say more;
  - run_tests / run_python / run_shell: No module named 'x' -> install_package (one interpreter), never read_file;
    a module of the project itself (deleted, moved, not written yet) -> its file (own_modules.py);
  - run_tests failed                                  -> first failing test + location, read_file / trace_execution;
  - edit_file / multi_edit: text not found            -> re-read the lines (nearest line), or replace_symbol;
    text ambiguous                                    -> add context lines;
  - run_python / run_shell traceback                  -> the failing line of the project code;
  - an edit succeeded and tests exist but were not run for N edits -> run_tests;
  - read_file of the same lines of an unchanged file  -> use what was read;
  - read_file on a large file not outlined yet        -> file_outline first;
  - search_code with no results                       -> find_related / a broader pattern / find_files.
Only tools in LoopFacts.tools_available are ever suggested.

LoopFacts is the small state the agent loop keeps per turn: `observe()` updates it from every finished call, then
`next_step_hint()` decides. `advise()` does both. Pure: no model calls, never raises.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.analysis import start_errors

logger = logging.getLogger(__name__)

PREFIX = "Next step: "
MAX_HINT_CHARS = 220
EDITING_TOOLS = frozenset({"edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch"})
# A read of more lines than this, of a file this long, deserves an outline first
LARGE_FILE_LINES = 400
REPEATED_FAILURES = 2
DEFAULT_EDITS_BEFORE_TEST_HINT = 2

READ_FOOTER = re.compile(r"\[lines (\d+)-(\d+) of (\d+)\]")
NOT_FOUND = re.compile(r"not found|no match|does not match|did not match|could not find", re.IGNORECASE)
AMBIGUOUS = re.compile(r"appears (\d+) times", re.IGNORECASE)
NEAREST_LINE = re.compile(r"^\s*(\d+)\s{2}", re.MULTILINE)
NEAREST_REGION = re.compile(r"(?:Closest (?:lines|region, lines)|Nearest lines:)\s*(\d+)", re.I)
UNREAD_FILE = re.compile(r"read the file first|only what has been read can be edited|file changed since it was last read", re.I)
MISSING_MODEL = re.compile(
    r"FileNotFoundError:[^\n]*['\"]([^'\"\n]+\.(?:pt|pth|onnx|tflite|safetensors|weights|caffemodel|h5))['\"]", re.I)
NO_RESULTS = re.compile(r"^\s*(no results|no matches|nothing found|0 matches)", re.IGNORECASE)
# Failing test of engine/coding/test_runner.format_summary ("[1] module::test_name") or of raw pytest output
NUMBERED_FAILURE = re.compile(r"^\[1\][ \t]*(\S.*)$", re.MULTILINE)
PYTEST_FAILED = re.compile(r"^(?:FAILED|ERROR)\s+(\S+?)(?:\s+-\s|$)", re.MULTILINE)
LOCATION = re.compile(r"([\w./\\-]+\.(?:py|[cm]?[jt]sx?|go|rs|rb|java|c|cpp|h)):(\d+)")
FRAME = re.compile(r'File "([^"]+)", line (\d+)')
LIBRARY_PATH = re.compile(r"(site-packages|dist-packages|/lib/python3\.\d+/|<frozen |importlib)")
EXCEPTION_LINE = re.compile(r"^(\w+(?:\.\w+)*(?:Error|Exception|Exit|Interrupt))\b", re.MULTILINE)
# A library missing from the interpreter: reading or rewriting the code never fixes it ("ModuleNotFoundError at
# script.py:1: read_file ..." and "run_tests failed 2 times: try read_file", 14 test runs and scripts later still "No
# module named 'torch'")
MISSING_MODULE = re.compile(r"(?:ModuleNotFoundError|ImportError): No module named '([\w.]+)'")
RUNNING_TOOLS = frozenset({"run_tests", "run_python", "run_shell", "python_session", "shell_session"})
UNTESTED_URGENT = 6                       # from this many untested edits the hint says NOW, before the next edit

# Alternatives for a tool that keeps failing, in order of preference (only the available ones are named)
ALTERNATIVES = {
    "edit_file": ("replace_symbol", "read_file", "write_file"),
    "multi_edit": ("edit_file", "replace_symbol", "read_file"),
    "apply_patch": ("edit_file", "replace_symbol", "read_file"),
    "run_python": ("trace_execution", "read_file", "run_shell"),
    "run_shell": ("run_python", "read_file"),
    "run_tests": ("trace_execution", "read_file", "run_python"),
    "search_code": ("find_related", "find_files", "file_outline"),
    "read_file": ("find_files", "list_directory"),
}


@dataclass
class LoopFacts:
    """Facts of the turn the hints are built from (kept by the agent loop; observe() keeps them current)."""
    tools_available: set[str] = field(default_factory=set)
    tests_known: bool = False                 # the project has tests (run_tests can verify the edits)
    edits_since_test: int = 0                 # successful edits since the last run_tests
    last_test_ok: bool | None = None
    edited_before_test: bool = False          # the last run_tests followed an edit: a new measure, not a repetition
    files_read: set[str] = field(default_factory=set)
    files_outlined: set[str] = field(default_factory=set)
    consecutive_failures: dict[str, int] = field(default_factory=dict)
    edits_before_test_hint: int = DEFAULT_EDITS_BEFORE_TEST_HINT
    last_hint: str = ""                       # generic hints do not repeat; known prerequisites keep their recovery
    reads: dict = field(default_factory=dict)  # (path, start, lines) -> reads with no edit of that file since
    root: Path | None = None                  # the project: a missing module may be its own (own_modules.py)
    request: str = ""                         # the request and the plan of the turn: the files they name

    def observe(self, tool_name: str, arguments: dict | None, ok: bool, output: str) -> None:
        """Updates the facts with a finished call (call it before next_step_hint for the same call)."""
        arguments = arguments if isinstance(arguments, dict) else {}
        path = str(arguments.get("path") or "")
        if tool_name == "update_todos" and ok:
            self.request = f"{self.request}\n{arguments}"      # the files the plan names are the project's, too
        self.consecutive_failures[tool_name] = 0 if ok else self.consecutive_failures.get(tool_name, 0) + 1
        if tool_name in EDITING_TOOLS and ok:
            self.edits_since_test += 1
            if path:                              # the file changed: reading it again is new information
                self.reads = {key: count for key, count in self.reads.items() if key[0] != path}
        elif tool_name == "run_tests":
            self.edited_before_test = self.edits_since_test > 0
            self.edits_since_test, self.last_test_ok, self.tests_known = 0, bool(ok), True
        elif tool_name == "read_file" and ok and path:
            self.files_read.add(path)
            key = (path, arguments.get("start_line") or 1, arguments.get("max_lines") or 0)
            self.reads[key] = self.reads.get(key, 0) + 1
        elif tool_name == "file_outline" and ok and path:
            self.files_outlined.add(path)


def advise(facts: LoopFacts, tool_name: str, arguments: dict | None, ok: bool, output: str) -> str:
    """observe() + next_step_hint(): the line to append to the tool result ("" = nothing to say)."""
    try:
        facts.observe(tool_name, arguments, ok, output)
    except Exception as exc:
        logger.debug("Next-step facts not updated: %s", exc)
    return next_step_hint(tool_name, arguments, ok, output, facts)


def next_step_hint(tool_name: str, arguments: dict | None, ok: bool, output: str, state: LoopFacts) -> str:
    """
    One short line "Next step: ..." for this tool result, or "". Updates state.last_hint (the only mutation):
    a hint equal to the previous one is never returned again in a row.
    """
    try:
        arguments = arguments if isinstance(arguments, dict) else {}
        recovery = _specific_failure_hint(tool_name, arguments, output or "", state.tools_available) if not ok else ""
        if recovery:                                    # a known prerequisite stays ahead of generic retry advice
            state.last_hint = _format(recovery)
            return state.last_hint
        for hint in _candidates(tool_name, arguments, ok, output or "", state):
            line = _format(hint)
            if line and line != state.last_hint:
                state.last_hint = line
                return line
    except Exception as exc:                          # a help: never a reason to fail the call
        logger.debug("Next-step hint skipped: %s", exc)
    state.last_hint = ""
    return ""


def _format(hint: str) -> str:
    text = " ".join((hint or "").split())
    if not text:
        return ""
    if len(text) > MAX_HINT_CHARS - len(PREFIX):
        text = text[:MAX_HINT_CHARS - len(PREFIX) - 3].rstrip() + "..."
    return PREFIX + text


def _specific_failure_hint(tool: str, arguments: dict, output: str, available: set[str]) -> str:
    """Recovery for an identified cause; repeating it never falls back to an unrelated alternative."""
    if tool in EDITING_TOOLS and UNREAD_FILE.search(output):
        path = str(arguments.get("path") or "the rejected file")
        action = f"read_file {path} first" if "read_file" in available else f"read {path} first"
        return f"The change was not applied: {action}, then edit that file using its actual content."
    if tool in ("edit_file", "multi_edit") and "only whitespace" in output.lower():
        path = str(arguments.get("path") or "the file")
        region = NEAREST_REGION.search(output)
        line = int(region.group(1)) if region else None
        action = _read_at(path, line, available) or f"read {path}"
        symbol = "; or replace the whole function with replace_symbol" if "replace_symbol" in available else ""
        return f"{action}; copy old_text exactly without the line-number display prefix{symbol}."
    if tool not in RUNNING_TOOLS:
        return ""
    missing = MISSING_MODULE.search(output)
    if missing and ("." in missing.group(1) or missing.group(1) in {"src", "tests"}):
        module = missing.group(1)
        action = "find_files" if "find_files" in available else "inspect the project files and the installed API"
        return (f"Missing module '{module}': check its parent package and import path with {action}; "
                "a missing submodule does not mean its distribution is missing.")
    model = MISSING_MODEL.search(output)
    if model:
        actions = _first_available(("find_files", "download_file"), available)
        route = " / ".join(actions) or "locate it or obtain it from its publisher"
        return (f"Missing model file '{model.group(1)}': {route}, then use its actual path. "
                "Installing a Python library does not supply these model weights.")
    if tool in ("run_shell", "shell_session"):
        from engine.tools.code.shell_outcome import install_route
        command = str(arguments.get("command") or "")
        route = install_route(command, output)
        if route and "install_package" in available:
            if "Timed out after" in output:
                return ("pip timeout: this does not establish a network block. Use install_package for these "
                        "Python dependencies; do not retry pip from run_shell.")
            return route
    return ""


def _candidates(tool: str, arguments: dict, ok: bool, output: str, state: LoopFacts):
    """The hints that apply, best first (a generator: later rules are computed only when needed)."""
    available = state.tools_available
    if tool in RUNNING_TOOLS and not ok:
        yield _missing_module_hint(output, available, state)
    red_after_edit = tool == "run_tests" and state.edited_before_test    # red tests are the news, not a failing tool
    if not ok and state.consecutive_failures.get(tool, 0) >= REPEATED_FAILURES and not red_after_edit:
        yield _different_approach(tool, state.consecutive_failures[tool], available)
    if tool == "run_tests" and not ok:
        yield _failing_test_hint(output, available)
    if tool in ("edit_file", "multi_edit") and not ok:
        yield _edit_failed_hint(arguments, output, available)
    if tool in ("run_python", "run_shell", "python_session", "shell_session") and not ok:
        yield _traceback_hint(output, available)
    if tool in EDITING_TOOLS and ok:
        yield _run_tests_hint(state)
    if tool == "read_file" and ok:
        yield _reread_hint(arguments, state)
        yield _outline_hint(arguments, output, state)
    if tool == "search_code" and ok and NO_RESULTS.match(output):
        yield _no_results_hint(arguments, available)


def _first_available(names, available: set[str]) -> list[str]:
    return [name for name in names if name in available]


def _different_approach(tool: str, count: int, available: set[str]) -> str:
    options = _first_available(ALTERNATIVES.get(tool, ()), available)[:2]
    route = f"try {' or '.join(options)} instead" if options else "re-read the error and take a different route"
    return f"{tool} failed {count} times in a row: do not repeat it with small variations; {route}."


def first_failing_test(output: str) -> tuple[str, str, int | None]:
    """(test name, file, line) of the first failing test in a run_tests output; ("", "", None) when not found."""
    name = ""
    match = NUMBERED_FAILURE.search(output) or PYTEST_FAILED.search(output)
    if match:
        name = match.group(1).strip().rstrip(":")
    block = output[match.start():] if match else output
    location = _project_location(block)
    if location is None:
        return name, "", None
    return name, location[0], location[1]


def _project_location(text: str) -> tuple[str, int] | None:
    """The first file:line of the text that is not library code."""
    for path, line in LOCATION.findall(text):
        if not LIBRARY_PATH.search(path):
            return path, int(line)
    return None


def _read_at(path: str, line: int | None, available: set[str]) -> str:
    if "read_file" not in available or not path:
        return ""
    start = max(1, (line or 1) - 10)
    return f"read_file {path} from start_line={start}"


def _failing_test_hint(output: str, available: set[str]) -> str:
    broken = start_errors.find(output)
    if broken is not None:                                # the code does not start: the file with the error, not the test
        action = _read_at(broken.path, broken.line, available) or f"look at line {broken.line}"
        return f"{broken.path}:{broken.line} does not load ({broken.message}): {action}, fix that first."
    name, path, line = first_failing_test(output)
    if not name and not path:
        return ""
    where = f" ({path}:{line})" if path else ""
    actions = [action for action in (_read_at(path, line, available),
                                     "trace_execution to see the values" if "trace_execution" in available else "")
               if action]
    todo = f": {' or '.join(actions)}" if actions else ": read the assertion and the code it tests"
    subject = f"the first failing test is {name.split('::')[-1]}" if name and name != start_errors.STOPPED else "a test fails"
    return f"{subject}{where}{todo}, fix that one first."


def _edit_failed_hint(arguments: dict, output: str, available: set[str]) -> str:
    path = str(arguments.get("path") or "the file")
    ambiguous = AMBIGUOUS.search(output)
    if ambiguous:
        return (f"old_text appears {ambiguous.group(1)} times in {path}: add 1-2 unchanged lines around it so it "
                "is unique.")
    if not NOT_FOUND.search(output):
        return ""
    nearest = NEAREST_REGION.search(output)
    if nearest is None and "Nearest lines:" in output:
        nearest = NEAREST_LINE.search(output.split("Nearest lines:", 1)[1])
    line = int(nearest.group(1)) if nearest else None
    reread = _read_at(path, line, available)
    parts = [f"{reread} and copy old_text exactly (indentation included)" if reread else
             "copy old_text exactly from the file (indentation included)"]
    if "replace_symbol" in available:
        parts.append("or replace the whole function with replace_symbol")
    return " ".join(parts) + "."


def _traceback_hint(output: str, available: set[str]) -> str:
    frames = [(path, int(line)) for path, line in FRAME.findall(output) if not LIBRARY_PATH.search(path)]
    exception = EXCEPTION_LINE.findall(output)
    if not frames and not exception:
        return ""
    error = exception[-1] if exception else "the error"
    if not frames:
        return f"read the {error} message above and the code that raised it before changing anything."
    path, line = frames[-1]                               # innermost project frame: where it broke
    if path.startswith("<"):                              # inline code (<string>, <stdin>)
        return f"{error} at line {line} of your script: fix that line, then run it again."
    action = _read_at(path, line, available) or "look at that line"
    return f"{error} at {path}:{line}: {action} before editing."


def missing_module(output: str) -> str:
    """The top-level module of the first "No module named 'x'" of an output ("" = none)."""
    found = MISSING_MODULE.search(output or "")
    return found.group(1).split(".", 1)[0] if found else ""


def _missing_module_hint(output: str, available: set[str], state: LoopFacts) -> str:
    module = missing_module(output)
    if not module:
        return ""
    from engine.coding.assist.own_modules import find
    frames = [path for path, _ in FRAME.findall(output) if not LIBRARY_PATH.search(path)]
    own = find(module, state.root, importer=frames[-1] if frames else "", text=state.request)
    if own is not None:
        return own.fact()
    from engine.tools.code.install_check import package_for_module
    package = package_for_module(module)
    install = f"install_package ['{package}']" if "install_package" in available else f"ask the user to install {package}"
    return (f"'{module}' is not installed in the chat's one Python (run_tests, run_python, shell python/pip): "
            f"{install} or use an installed library; reading the code will not fix it.")


def _run_tests_hint(state: LoopFacts) -> str:
    if ("run_tests" not in state.tools_available or not state.tests_known
            or state.edits_since_test < max(1, state.edits_before_test_hint)):
        return ""
    if state.edits_since_test >= UNTESTED_URGENT:
        return (f"{state.edits_since_test} edits, no test run: run_tests NOW, before the next edit; failures of "
                "parts not written yet are fine, read them (e.g. a missing library).")
    return f"{state.edits_since_test} edits since the last test run: run_tests now to check them."


def _reread_hint(arguments: dict, state: LoopFacts) -> str:
    """The same lines of an unchanged file read again (measured: one file read 3 times in 11 minutes)."""
    path = str(arguments.get("path") or "")
    key = (path, arguments.get("start_line") or 1, arguments.get("max_lines") or 0)
    if not path or state.reads.get(key, 0) < 2:
        return ""
    return (f"you already read these lines of {path} and the file has not changed since: use what you read, and "
            "act on it (edit, run_tests) instead of reading it again.")


def _outline_hint(arguments: dict, output: str, state: LoopFacts) -> str:
    path = str(arguments.get("path") or "")
    footer = READ_FOOTER.search(output[-300:])
    if not path or not footer or "file_outline" not in state.tools_available or path in state.files_outlined:
        return ""
    start, last, total = (int(value) for value in footer.groups())
    if total <= LARGE_FILE_LINES or (start == 1 and last >= total):
        return ""
    return (f"{path} has {total} lines: file_outline {path} shows its functions and their lines, then read only "
            "the one you need.")


def _no_results_hint(arguments: dict, available: set[str]) -> str:
    pattern = str(arguments.get("pattern") or arguments.get("query") or "")
    options = []
    if "find_related" in available:
        options.append("find_related on the file you are working on")
    options.append("a shorter or broader pattern (one distinctive word, no regex syntax)")
    if "find_files" in available:
        options.append("find_files for file names")
    subject = f"nothing matches '{pattern[:40]}'" if pattern else "nothing matches"
    return f"{subject}: try {', or '.join(options)}."

