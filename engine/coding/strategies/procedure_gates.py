"""
Procedure gates of a coding turn: three rules a note alone did not make a small model follow.

The case (qwen3.5:9b then qwen3-coder:30b, 75 steps, 0 of 29 tests passing):
  - the difficulty estimate said "plan_suggested" (deep effort, a whole modular program): no plan was written, the files
    came one by one, and the turn ran out of steps with two parts half done;
  - the API cards of the first files said "module '<name>' is NOT INSTALLED": 20 more files were written on those
    imports before anything ran;
  - "N edits since the last test run: run_tests now" was appended 26 times (3 to 28 edits) before the first run_tests,
    whose first line was the missing library.

    plan        a turn the estimate marks for a plan (agent.plan_gate): no file is written before update_todos holds the
                plan (modules and files, libraries and whether they are installed, how each part is tested)
    library     a write whose API card found a library NOT INSTALLED (agent.missing_library_gate): the next write to
                ANOTHER file is refused until install_package succeeds, a run shows the import works, or the importing
                file is changed (dropping the library is allowed). A write that gives the module is never refused, and
                a module of the project itself is no library (assist/own_modules.py)
    tests       a project with tests (agent.untested_edits_limit): that many edits without run_tests and the next edit
                is refused until run_tests runs (failures of parts not written yet are fine: they show what is missing);
                never while the project has no test to run

Each gate refuses at most MAX_REFUSALS times in a row and then lets the call through with the refusal as a note, so a
model that cannot comply is slowed, never locked. A refused call is not run and changes nothing. Off = the turn as
before (the gates are not built).

request_notes(user_text, tools) adds the step notes of a request that asks for agents or the network (both were
asked once: no delegate_task, no web_search in 75 steps).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_REFUSALS = 2
WRITING = frozenset({"write_file", "edit_file", "multi_edit", "apply_patch", "replace_symbol", "refactor",
                     "edit_notebook", "create_file"})
RUNS = frozenset({"run_tests", "run_python", "run_shell", "python_session", "shell_session"})
NOT_INSTALLED = re.compile(r"module '([\w.]+)' is NOT INSTALLED")

PLAN_NOTE = ("[Plan first: this is a large multi-file task] Before writing any file, call update_todos with the plan, "
             "one item each: the folders and modules with their file names; the libraries the code needs and, for "
             "each, whether it is installed in the chat's Python (check: run_python with importlib.util.find_spec) and "
             "the lighter installed alternative if it is not; how each part will be tested. Then follow it, marking "
             "items done.")
PLAN_REFUSAL = ("NOT WRITTEN: this task needs the plan first. Call update_todos with the modules and files, the "
                "libraries (installed or not) and how each part is tested; then write the files.")
LIBRARY_REFUSAL = ("NOT WRITTEN: {files} import {modules}, NOT INSTALLED in the chat's Python, so none of it can run or "
                   "be tested. First install_package {packages} (or change those imports to a library that is "
                   "installed); then go on with the other files.")
LIBRARY_NOTE = ("STOP: {modules} NOT INSTALLED in the chat's Python ({python}). The code cannot run or be tested until it "
                "is: install_package {packages} now, or switch to an installed library, before writing more files.")
TESTS_REFUSAL = ("NOT WRITTEN: {count} edits since the last run_tests. Call run_tests now (with a target for the part "
                 "you changed if the suite is large): failures of parts not written yet are expected, read what they "
                 "say (a missing library, a wrong import) and fix that first. Then edit again.")
LET_THROUGH = "[Gate let through after {count} refusals: {reason}]"

# The owner asks for sub-agents or the network (multilingual user-input data: keep Italian and English)
AGENTS_ASKED = re.compile(
    r"\b(?:usa(?:re)?|utilizza(?:re)?|use|using)\b[^.\n]{0,30}\b(?:agent[ie]?s?|sub-?agent[ie]?s?|sotto-?agent[ie])\b"
    r"|\b(?:in parallelo|parallel(?:ly)?|delega(?:re)?|delegate)\b", re.IGNORECASE)
NETWORK_ASKED = re.compile(
    r"\b(?:vai|andare|anda[rt]e?|cerca(?:re)?|go|search|look)\b[^.\n]{0,25}\b(?:in rete|su internet|in internet|"
    r"online|on the web|the web|the internet|sul web|nel web)\b|\b(?:web_?search|ricerca (?:in|su) (?:rete|internet))\b",
    re.IGNORECASE)
AGENTS_NOTE = ("[The user asked you to use sub-agents] Split the independent parts of the work (e.g. engine, web "
               "interface, MCP server) and give them to {tools} with a precise brief each (files, interfaces, how to "
               "test); keep the shared interfaces yourself and check every result.")
NETWORK_NOTE = ("[The user allowed the network] Before choosing libraries, models or APIs, search with {tools} for "
                "the current recommended option and its install size; prefer one that is already installed or light.")


def setting(settings: Any, name: str, default: Any) -> Any:
    from engine.agents.strategy.strategy_overrides import agent_of
    return getattr(agent_of(settings), name, default)


class ProcedureGates:
    """The gates of one coding turn (on the loop as `procedure`)."""

    def __init__(self, *, plan_required: bool, tests_limit: int, library_gate: bool, python: str = ""):
        self.plan_required = plan_required
        self.plan_written = False
        self.tests_limit = max(0, int(tests_limit or 0))
        self.library_gate = library_gate
        self.python = python
        self.edits_since_test = 0
        self.tests_ran = False
        self.missing: dict[str, set[str]] = {}       # file -> modules its last write imports that are not installed
        self.refusals: dict[str, int] = {}
        self.refused_total = 0

    # ------------------------------------------------------------------ before a call
    def refusal(self, name: str, arguments: dict, tools: set[str], tests_known: bool,
                root: Path | None = None) -> tuple[str, str]:
        """(refusal text, gate) for a call about to run; ("", "") = it runs."""
        if name not in WRITING:
            return "", ""
        path = self._key(self._path(arguments), root)
        if self.missing and path.endswith(".py"):
            self._forget_written(path, root)
        if self.plan_required and not self.plan_written and "update_todos" in tools:
            return PLAN_REFUSAL, "plan"
        if self.library_gate and self.missing and path not in self.missing:
            modules = sorted({m for found in self.missing.values() for m in found})
            from engine.tools.code.install_check import package_for_module
            packages = sorted({package_for_module(m) for m in modules})
            files = ", ".join(sorted(Path(f).name for f in self.missing))
            if "install_package" in tools:
                return LIBRARY_REFUSAL.format(files=files, modules=", ".join(modules), packages=packages), "library"
        if (self.tests_limit and tests_known and "run_tests" in tools
                and self.edits_since_test >= self.tests_limit):
            return TESTS_REFUSAL.format(count=self.edits_since_test), "tests"
        return "", ""

    def refuse(self, loop: Any, call: dict) -> str:
        """The refusal of this call ("" = it runs); after MAX_REFUSALS of one gate in a row it runs with a note."""
        try:
            tools = set(getattr(loop, "_tools", {}) or {}) | set(getattr(loop, "_hidden_tools", {}) or {})
            root = getattr(getattr(loop, "_ctx", None), "code_root", None)
            text, gate = self.refusal(call["name"], call.get("arguments") or {}, tools, self._tests_known(loop), root)
            if not text:
                return ""
            if gate == "tests" and not self._something_to_run(root):
                self.edits_since_test = 0               # a new project whose tests are not written yet: ask later
                return ""
            count = self.refusals.get(gate, 0)
            if count >= MAX_REFUSALS:
                self.refusals[gate] = 0
                if gate == "plan":
                    self.plan_written = True            # never asked again in this turn
                elif gate == "library":
                    self.missing.clear()
                else:
                    self.edits_since_test = 0
                loop.add_note(LET_THROUGH.format(count=count, reason=text))
                loop._trace.event("procedure_gate", f"{gate} gate let through after {count} refusals", problem=True)
                return ""
            self.refusals[gate] = count + 1
            self.refused_total += 1
            loop._trace.event("procedure_gate", f"{call['name']} refused by the {gate} gate", problem=False)
            return text
        except Exception as exc:                          # a guard: never a reason to fail the turn
            logger.warning("Procedure gate skipped: %s", exc)
            return ""

    # ------------------------------------------------------------------ after a call
    def after_call(self, name: str, arguments: dict, ok: bool, output: str, edited: bool) -> None:
        if name == "update_todos" and ok:
            self.plan_written = True
            self.refusals.pop("plan", None)
        if name == "run_tests":
            self.edits_since_test, self.tests_ran = 0, True
            self.refusals.pop("tests", None)
        elif edited:
            self.edits_since_test += 1
        if name == "install_package" and ok:
            self.missing.clear()
            self.refusals.pop("library", None)
        elif name in RUNS and ok and self.missing:
            from engine.coding.assist.next_step import missing_module
            if not missing_module(output):
                self.missing.clear()                    # the code ran: whatever it imports is there

    def observe_card(self, path: Path | str, card: str) -> str:
        """After a write: the API card's NOT INSTALLED modules of that file; the blocking note ("" = none)."""
        modules = {m.split(".", 1)[0] for m in NOT_INSTALLED.findall(card or "")}
        key = self._key(str(path), None)
        if not modules:
            self.missing.pop(key, None)
            return ""
        self.missing[key] = modules
        if not self.library_gate:
            return ""
        from engine.tools.code.install_check import package_for_module
        packages = sorted({package_for_module(m) for m in modules})
        return LIBRARY_NOTE.format(modules=", ".join(sorted(modules)), python=self.python or "the agent's Python",
                                   packages=packages)

    # ------------------------------------------------------------------ helpers
    def _forget_written(self, path: str, root: Path | None) -> None:
        """The modules this write gives (name.py, name/...) are the project's own: no longer missing libraries."""
        from engine.coding.assist.own_modules import written_by
        left = {file: {m for m in found if not written_by(path, m, root, file)} for file, found in self.missing.items()}
        self.missing = {file: found for file, found in left.items() if found}

    @staticmethod
    def _path(arguments: dict) -> str:
        return str(arguments.get("path") or arguments.get("file_path") or "")

    @staticmethod
    def _key(path: str, root: Path | None) -> str:
        """One spelling of a file for the missing-library map: absolute, symbolic links resolved."""
        if not path:
            return ""
        candidate = Path(path).expanduser()
        if not candidate.is_absolute() and root is not None:
            candidate = Path(root) / candidate
        try:
            return str(candidate.resolve())
        except OSError:
            return str(candidate)

    @staticmethod
    def _something_to_run(root: Path | None) -> bool:
        """run_tests would find tests now (looked at only when an edit is about to be refused)."""
        if root is None:
            return True
        from engine.coding.strategies.test_runner import plan_tests
        return plan_tests(Path(root), "", "python", Path(root) / ".carlegid_junit.xml") is not None

    @staticmethod
    def _tests_known(loop: Any) -> bool:
        assist = getattr(loop, "assist", None)
        facts = getattr(assist, "facts", None)
        return bool(getattr(facts, "tests_known", False) or getattr(loop, "verification", None) is not None)


def for_turn(settings: Any, *, coding: bool, plan_suggested: bool, read_only: bool, python: str = "") -> ProcedureGates | None:
    """The gates of a coding turn (None outside coding, in a read-only turn, or with every gate off)."""
    if not coding or read_only:
        return None
    plan = bool(setting(settings, "plan_gate", False)) and plan_suggested
    try:
        tests = int(setting(settings, "untested_edits_limit", 0) or 0)
    except (TypeError, ValueError):
        tests = 0
    library = bool(setting(settings, "missing_library_gate", False))
    if not (plan or tests or library):
        return None
    return ProcedureGates(plan_required=plan, tests_limit=tests, library_gate=library, python=python)


def request_notes(user_text: str, tools: set[str]) -> list[str]:
    """Step notes for a request that asks for sub-agents or the network (only the tools this turn has are named)."""
    notes = []
    text = user_text or ""
    delegates = [name for name in ("delegate_parallel", "delegate_task") if name in tools]
    if delegates and AGENTS_ASKED.search(text):
        notes.append(AGENTS_NOTE.format(tools=" / ".join(delegates)))
    searches = [name for name in ("web_search", "fetch_webpage") if name in tools]
    if searches and NETWORK_ASKED.search(text):
        notes.append(NETWORK_NOTE.format(tools=" / ".join(searches)))
    return notes


__all__ = ["PLAN_NOTE", "ProcedureGates", "for_turn", "request_notes"]
