"""
Reproduction test first (bug turns; Agentless, FSE 2025): before fixing, the agent writes a minimal test in the
project's test framework that reproduces the reported bug, runs it on the current code and sees it FAIL for the
reported reason; after the fix the same test must PASS.

The test lives in the turn state (DebugProtocol.repro -> task_store "debug" part, plus the "reproduction" part) and
becomes evidence: its runs are recorded in the verification evidence log (source "reproduction") and in the decisions
of the run (delivery report). Arena attempts and try_candidates on a bug task are scored with it (it must pass).

States of the test:
    pending          asked for, not written yet
    written          a test file was written / edited during the reproduction stage
    confirmed        it failed on the current code for the reported reason
    not_reproducing  it PASSED on the current code: refine it (once)
    wrong_failure    it failed for another reason (import / setup / unrelated exception): refine it (once)
    unconfirmed      still not reproducing after the refinement: the turn goes on, the answer must say so
    passing          after the fix it passes
    still_failing    after the fix it still fails

Glue (agents/debug_mode.py): request_first() from the localization phase, observe() for every tool call of an active
debugging turn (it can tell the protocol that a run of the test was NOT a valid reproduction), end_note() at the turn
end gate. Arena / candidates: current_test(context), materialize(test, root).
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PENDING, WRITTEN, CONFIRMED, NOT_REPRODUCING, WRONG_FAILURE, UNCONFIRMED, PASSING, STILL_FAILING = (
    "pending", "written", "confirmed", "not_reproducing", "wrong_failure", "unconfirmed", "passing", "still_failing")
REFINABLE = (PENDING, WRITTEN, NOT_REPRODUCING, WRONG_FAILURE)
CONFIRMED_STATES = (CONFIRMED, PASSING, STILL_FAILING)
MAX_REFINEMENTS = 1
MAX_CONTENT_CHARS = 20_000
STATE_CONTENT_CHARS = 8_000
FAILURE_CHARS = 500
EDITING_TOOLS = {"edit_file", "multi_edit", "write_file", "replace_symbol"}   # single-path edit tools (engine/agents/modes/edits.py)
RUN_TOOLS = {"run_tests", "run_shell", "shell_session", "run_python", "python_session"}
RUN_FAILURE = re.compile(r"Traceback \(most recent call last\)|\bFAILED\b|AssertionError|Exit code: [1-9]|--- FAIL|panicked at")
TEST_LIKE = re.compile(r"(^|[/\\])(tests?|spec|__tests__)[/\\]|(^|[/\\])test_[^/\\]*$|_test\.\w+$|\.(test|spec)\.\w+$|"
                       r"(^|[/\\])[^/\\]*repro[^/\\]*\.\w+$", re.IGNORECASE)
TEST_NAMES = re.compile(r"^\s*(?:async\s+)?def (test\w*)\(|\b(?:it|test)\(\s*['\"`]([^'\"`]+)|^func (Test\w+)\(|"
                        r"#\[test\]\s*\n\s*fn (\w+)|@Test[\s\S]{0,80}?void (\w+)\(", re.MULTILINE)
ERROR_NAME = re.compile(r"\b([A-Z]\w*(?:Error|Exception))\b")
SETUP_FAILURE = re.compile(
    r"\b(ModuleNotFoundError|ImportError|SyntaxError|IndentationError|TabError)\b|fixture '[^']+' not found|"
    r"collected 0 items|no tests ran|ERROR collecting|Cannot find module|SyntaxError: Unexpected|"
    r"command not found|No such file or directory|cannot find package|undefined: \w+|cannot find symbol|"
    r"error\[E\d+\]|could not compile|file or directory not found", re.IGNORECASE)
BEHAVIOUR_FAILURE = re.compile(r"AssertionError|\bassert\b|[Ee]xpected|toBe|toEqual|--- FAIL|assert_eq|panicked at|"
                               r"\bnot equal\b|DID NOT RAISE|!=|==")
# "===== FAILURES =====", "----- Captured": a runner's rules, not a comparison (they made any pytest failure "relate")
RULE_LINE = re.compile(r"^[ \t]*(?:={3,}|-{3,}|_{3,}).*$", re.MULTILINE)
# An assertion that failed, against one that is only quoted as the source line of another exception
ASSERTION_FAILED = re.compile(r"AssertionError|^E\s+assert\b|DID NOT RAISE|--- FAIL|assert_eq|assertion .{0,80}failed|"
                              r"^\s*[Ee]xpected\b", re.MULTILINE)
ERROR_LINE = re.compile(r"^(?:E\s|\s*(?:[A-Z]\w*(?:Error|Exception)\b|[Ee]xpected\b|[Rr]eceived\b|panicked at))")
# Multilingual user-input data: "no new test files" in the request (keep the languages when editing)
NO_TEST_FILES = re.compile(
    r"\b(no|without|don'?t (add|create|write)|do not (add|create|write)|never (add|create))\b.{0,25}\b(new )?test(s| files?)\b|"
    r"\bsenza\b.{0,20}\btest\b|\bnon (aggiungere|creare|scrivere)\b.{0,25}\btest\b|"
    r"\bsans\b.{0,20}\btests?\b|\bsin\b.{0,20}\b(pruebas|tests?)\b|\bohne\b.{0,20}\btests?\b", re.IGNORECASE)

FIRST_NOTE = (
    "[Reproduction test first] Before fixing, write a minimal reproduction test{framework}, e.g. {path}, that calls "
    "the code named in the report{where} and asserts the CORRECT behaviour the user expects. Run only that test on the "
    "current code: it must FAIL, and fail for the reported reason (the bug's error or wrong value, not an import or "
    "setup error). Do not edit the source before you have seen it fail. After the fix the same test must PASS; it "
    "stays as a regression test (until your first source edit its failure is expected, not a regression).{scratch}"
)
# The scratch clause names no absolute path: the chat's scratch folder lives in CarlEgid's data folder, and a model
# handed such a path may take CarlEgid's tree for the project (the Environment section names the working folder)
# Project tests belong to the project: outside it (outputs/, the chat working folder) no automatic run sees them
LOCATION_CLAUSE = (" Save it inside the project, in {where}: not in outputs/ and not in the chat working folder, "
                   "which the automatic test runs cannot see.")
SCRATCH_CLAUSE = (" The user does not want new test files in the project: write it in the scratch folder of this chat "
                  "(the scratch/ subfolder of the working folder named in the Environment section, outside the project; "
                  "never a path inside the project) and run it there with run_tests (target = its absolute path); it "
                  "is still checked after the fix.")
NAMED_TEST_NOTE = (
    "[Reproduction] The failing test the request names ({tests}) is the reproduction: do not write a new test for it. "
    "Run it once with run_tests, find the root cause, fix the code, then run it again: it must pass.")
CONFIRMED_NOTE = (
    "[Reproduction confirmed] {path} fails on the current code ({reason}):\n{failure}\n"
    "Compare the actual value or error above with the report: if they differ from it, the test's own expected value "
    "is wrong, correct it. Else fix the root cause; then run {path} again: it must pass.")
NOT_REPRODUCING_NOTE = (
    "[Reproduction test does not reproduce] {path} PASSED on the current code, so it does not capture the bug. "
    "Refine it once: assert the exact behaviour from the report (input, expected vs actual value or error), run it "
    "again and see it fail.")
WRONG_FAILURE_NOTE = (
    "[Reproduction test fails for another reason] {path} fails, but not because of the reported bug ({reason}):\n"
    "{failure}\nFix the test itself (imports, setup, names) so that it fails on the bug, then run it again.")
UNCONFIRMED_NOTE = (
    "[Reproduction not confirmed] {path} still does not reproduce the reported failure. Go on with the debugging "
    "(keep the test if it is a useful regression check) and say in the answer that no test reproduced the bug.")
END_NOTE = (
    "[Reproduction test not run after the fix] Run {path} now: it reproduced the bug before the fix and must pass "
    "after it.")
NO_RED_NOTE = (
    "[No red then green] This bug fix has no test seen failing before it and passing after it ({path}). Make sure such "
    "a test exists and passes now, and say plainly in the final answer if it was never seen failing.")


@dataclass
class ReproductionTest:
    status: str = PENDING
    path: str = ""                      # as shown to the model (project-relative, or absolute in the scratch folder)
    absolute: str = ""
    scratch: bool = False
    tests: list[str] = field(default_factory=list)
    symptom: str = ""
    suggested: str = ""
    failure: str = ""                   # failure on the current code (before the fix)
    reason: str = ""                    # why the failure does / does not relate to the bug
    refinements: int = 0
    before_ok: bool | None = None
    after_ok: bool | None = None
    command: str = ""
    content: str = ""
    notes_given: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        return self.status in CONFIRMED_STATES

    def to_dict(self, content_chars: int = STATE_CONTENT_CHARS) -> dict:
        data = asdict(self)
        data["content"] = self.content[:content_chars]
        return data

    @classmethod
    def from_dict(cls, data: dict | None) -> "ReproductionTest | None":
        if not isinstance(data, dict):
            return None
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        try:
            return cls(**known)
        except TypeError:
            return None

    def summary(self) -> str:
        """One line for the delivery report / the decisions of the run."""
        name = self.path or "the reproduction test"
        if self.status == PASSING:
            return f"Reproduction test {name}: failed before the fix ({self.reason}), passes after it"
        if self.status == CONFIRMED:
            return f"Reproduction test {name}: fails on the original code ({self.reason})"
        if self.status == STILL_FAILING:
            return f"Reproduction test {name}: still fails after the fix"
        if self.status == UNCONFIRMED:
            return f"Reproduction test {name}: did not reproduce the reported failure"
        return f"Reproduction test {name}: {self.status.replace('_', ' ')}"


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #

def failure_relates(output: str, symptom: str, names: list[str] | None = None) -> tuple[bool, str]:
    """
    Does a failing run fail FOR THE REPORTED REASON? (True, why) when it raises the reported error, fails an
    assertion on the behaviour, or fails inside the reported code; (False, why) for setup / collection errors and
    for an exception different from the reported one.
    """
    text = output or ""
    reported = set(ERROR_NAME.findall(symptom or ""))
    raised = set(ERROR_NAME.findall(text))
    if reported & raised:
        return True, f"raises {sorted(reported & raised)[0]} as reported"
    setup = SETUP_FAILURE.search(text)
    if setup and not (reported and setup.group(0) in reported):
        return False, f"setup error: {setup.group(0)}"
    from engine.coding.verification.redgreen import wrong_red
    if wrong_red(text) == "missing name":                # the test names what the code lacks (not the bug's error)
        return False, "setup error: the test uses a name the code does not have"
    unexpected = raised - {"AssertionError", "Exception", "Error"}
    asserted = bool(ASSERTION_FAILED.search(text))
    if reported and unexpected:
        return False, f"raises {sorted(unexpected)[0]} while the report is about {sorted(reported)[0]}"
    if unexpected and not asserted:                       # no assertion failed: who raised?
        from engine.coding.verification.redgreen import raised_in_test
        if raised_in_test(text):
            return False, f"the test itself raises {sorted(unexpected)[0]}"
        return True, f"the code raises {sorted(unexpected)[0]}"
    if asserted or BEHAVIOUR_FAILURE.search(RULE_LINE.sub("", text)):
        return True, "an assertion on the behaviour fails"
    for name in names or []:
        if name and len(name) > 2 and name in text:
            return True, f"fails in {name}"
    if raised:
        return True, f"raises {sorted(raised)[0]}"
    return False, "no recognisable failure of the reported behaviour"


def failure_excerpt(output: str, limit: int = FAILURE_CHARS) -> str:
    """The lines that say what differed ("E  assert 4 == 3"), else the end of the output: a runner's last lines are
    its summary, and the values the model must compare were cut off."""
    text = (output or "").strip()
    if len(text) <= limit:
        return text
    lines = [line for line in text.splitlines() if ERROR_LINE.match(line)]
    return "\n".join(lines)[:limit].rstrip() or text[-limit:]


def test_names(content: str) -> list[str]:
    names = []
    for match in TEST_NAMES.finditer(content or ""):
        name = next((g for g in match.groups() if g), "")
        if name and name not in names:
            names.append(name)
    return names[:12]


def wants_scratch(request_text: str) -> bool:
    """No new test file in the project: the request says so, or it forbids changing the tests at all."""
    from engine.coding.workspace.request_protections import forbids_test_edits
    return bool(NO_TEST_FILES.search(request_text or "")) or forbids_test_edits(request_text or "")


def framework_name(root: Path, python: str = "") -> str:
    try:
        from engine.coding.verification.frameworks import detect_framework
        framework = detect_framework(Path(root), python or "python3")
        return framework.name if framework is not None else ""
    except Exception as exc:
        logger.debug("Test framework not detected: %s", exc)
        return ""


def suggest_path(root: Path | None, framework: str, target: str = "", scratch: bool = False) -> str:
    """
    Where the reproduction test could go (a suggestion in the note, never enforced): always project-relative, in the
    project's tests folder when it has one. scratch (the user wants no new test files in the project): the file name
    alone, the note's scratch clause says where it goes. The suggestion never carries an absolute path of CarlEgid's
    own folders: a model may take them for the project.
    """
    stem = PurePosixPath(target).stem if target else "bug"
    suffix = PurePosixPath(target).suffix if target else ""
    parent = PurePosixPath(target).parent.as_posix() if target else "."
    if framework in ("jest", "vitest", "node") or suffix in (".js", ".ts", ".jsx", ".tsx", ".mjs"):
        ext = suffix if suffix in (".js", ".ts", ".jsx", ".tsx", ".mjs") else ".js"
        name = f"{stem}.repro.test{ext}"
    elif framework == "go" or suffix == ".go":
        name = f"{stem}_repro_test.go"
    elif suffix == ".rs":
        name = f"tests/{stem}_repro.rs"
    else:
        name = f"test_repro_{stem}.py"
    if scratch:
        return PurePosixPath(name).name
    if name.endswith(".py") and root is not None:
        folder = "tests" if (Path(root) / "tests").is_dir() else ("test" if (Path(root) / "test").is_dir() else "")
        return f"{folder}/{name}" if folder else name
    if (name.endswith((".go",)) or ".repro.test." in name) and parent not in ("", "."):
        return f"{parent}/{name}"
    return name


def mentions(call: dict, test: ReproductionTest) -> bool:
    """True when a run call names the reproduction test (path, file name or module stem)."""
    if not test.path:
        return False
    arguments = call.get("arguments") or {}
    text = " ".join(str(value) for value in arguments.values() if isinstance(value, (str, int, float)))
    name = PurePosixPath(test.path.replace("\\", "/")).name
    stem = PurePosixPath(name).stem
    if test.path in text or (test.absolute and test.absolute in text) or name in text:
        return True
    return len(stem) > 5 and re.search(rf"\b{re.escape(stem)}\b", text) is not None


# --------------------------------------------------------------------------- #
# Turn glue
# --------------------------------------------------------------------------- #

def _setting(services: SettingsView, name: str, default: Any) -> Any:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    value = getattr(agent, name, default) if agent is not None else default
    return default if value is None else value


def _session(loop):
    session = getattr(loop, "debug", None)
    return session if session is not None and getattr(session, "active", False) else None


def request_first(loop, request_text: str, localization=None) -> ReproductionTest | None:
    """Bug turn with an active debugging protocol: the reproduction-test-first note and the pending test state."""
    try:
        session = _session(loop)
        if session is None or not _setting(loop._services, "reproduction_tests", True):
            return None
        if session.protocol.prefetched:                   # the failing test already shown is the reproduction
            return None
        if getattr(session.protocol, "repro", None) is not None:
            return session.protocol.repro
        from engine.coding.verification.acceptance import named_failing_tests
        named = named_failing_tests(request_text, getattr(loop._ctx, "project_root", None))[:3]
        if named:                                         # the failing test the request names is the reproduction
            session.protocol.reproduction = session.protocol.reproduction or f"run_tests: {' '.join(named)}"
            session.protocol.reproduction_tool = session.protocol.reproduction_tool or "run_tests"
            loop.add_note(NAMED_TEST_NOTE.format(tests=", ".join(named)))
            return None
        context = loop._ctx
        root = Path(context.project_root) if getattr(context, "project_root", None) else None
        framework = framework_name(root, str(_setting(loop._services, "python_executable", "") or "")) if root else ""
        target = ""
        where = ""
        if localization is not None and getattr(localization, "ranges", None):
            first = localization.ranges[0]
            target = first.path
            where = f" ({first.symbol or first.path}, {first.where()})"
        elif localization is not None and getattr(localization, "files", None):
            target = next((f.path for f in localization.files if not PurePosixPath(f.path).stem.startswith("__")), "")
        scratch = wants_scratch(request_text)
        if scratch:
            from engine.coding.workspace.scratch import scratch_dir
            scratch_dir(context)                          # the folder exists when the model writes the test there
        test = ReproductionTest(symptom=(request_text or "")[:600], scratch=scratch,
                                suggested=suggest_path(root, framework, target, scratch))
        session.protocol.repro = test
        from engine.coding.verification.acceptance import drop_minimal_note, tests_location
        drop_minimal_note(loop)                           # one order for the one test, not two
        location = "" if scratch else LOCATION_CLAUSE.format(where=tests_location(root))
        loop.add_note(FIRST_NOTE.format(
            framework=f" ({framework})" if framework else "", path=test.suggested, where=where,
            scratch=SCRATCH_CLAUSE if scratch else location))
        _persist(loop, test)
        return test
    except Exception as exc:                              # a help, never a reason to fail the turn
        logger.warning("Reproduction note skipped: %s", exc)
        return None


def _display(loop, path: Path) -> str:
    try:
        from engine.coding.workspace.paths import display_path
        return str(display_path(path, loop._ctx))
    except Exception:
        return str(path)


def _persist(loop, test: ReproductionTest, decision: str = "") -> None:
    recorder = getattr(loop, "task_recorder", None)
    if recorder is None:
        return
    try:
        recorder.set_part("reproduction", test.to_dict())
        if decision:
            recorder.decision("reproduction", decision, status=test.status, path=test.path)
    except Exception as exc:
        logger.debug("Reproduction state not recorded: %s", exc)


def _names(loop) -> list[str]:
    localization = getattr(loop, "localization", None)
    names = [s.name.split(".")[-1] for s in getattr(localization, "symbols", None) or []]
    names += [r.symbol.split(".")[-1] for r in getattr(localization, "ranges", None) or [] if r.symbol]
    return list(dict.fromkeys(n for n in names if n))


def record_evidence(loop, test: ReproductionTest, ok: bool, phase: str) -> None:
    """The run of the reproduction test as a record of the verification evidence (source "reproduction")."""
    session = getattr(loop, "verification", None)
    if session is None:
        return
    try:
        from engine.coding.verification.evidence import RunRecord
        test_id = test.path + (f"::{test.tests[0]}" if test.tests else "")
        record = RunRecord(kind="test", source="reproduction", command=test.command[:500] or test.path,
                           selection=[test.path], passed=[test_id] if ok else [], failed=[] if ok else [test_id],
                           exit_code=0 if ok else 1,
                           note=f"reproduction test {'before' if phase == 'before' else 'after'} the fix")
        record.edit_generation = getattr(session, "generation", 0)
        record.changed_files = list(getattr(session, "changed", []) or [])
        session.evidence.record(record)
    except Exception as exc:
        logger.debug("Reproduction run not recorded as evidence: %s", exc)


def _note_once(test: ReproductionTest, key: str, note: str) -> list[str]:
    if key in test.notes_given:
        return []
    test.notes_given.append(key)
    return [note]


def observe(loop, call: dict, result) -> tuple[list[str], bool]:
    """
    Tool call of an active debugging turn. Returns (notes for the model, invalid_reproduction): True when the call
    ran the reproduction test and it did NOT reproduce the bug (the protocol must not take it as the reproduction).
    """
    session = _session(loop)
    test = getattr(getattr(session, "protocol", None), "repro", None) if session is not None else None
    if test is None:
        return [], False
    try:
        name = call.get("name")
        if name in EDITING_TOOLS and getattr(result, "ok", False):
            return _observe_edit(loop, session, test, call), False
        if name in RUN_TOOLS and test.path and test.status not in (PENDING,) and _runs_test(call, test, result):
            return _observe_run(loop, session, test, call, result)
    except Exception as exc:
        logger.warning("Reproduction tracking failed: %s", exc)
    return [], False


def _runs_test(call: dict, test: ReproductionTest, result) -> bool:
    if mentions(call, test):
        return True
    arguments = call.get("arguments") or {}
    if call.get("name") == "run_tests" and not str(arguments.get("target") or "").strip() and not test.scratch:
        output = str(getattr(result, "output", "") or "")
        name = PurePosixPath(test.path).name
        return bool(getattr(result, "ok", False)) or name in output     # whole suite: passed, or the test is named
    return False


def _observe_edit(loop, session, test: ReproductionTest, call: dict) -> list[str]:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str((call.get("arguments") or {}).get("path") or "")
    if not raw:
        return []
    path = resolve_code_path(raw, loop._ctx)
    shown = _display(loop, path)
    same = bool(test.absolute) and Path(test.absolute) == path.resolve()
    before_fix = not session.protocol.fixed_files
    if not same:
        if not (before_fix and test.status in REFINABLE and TEST_LIKE.search(shown)):
            return []
        test.path, test.absolute = shown, str(path.resolve())
        root = getattr(loop._ctx, "project_root", None)
        test.scratch = not (root and path.resolve().is_relative_to(Path(root).resolve()))
    try:
        test.content = path.read_text(encoding="utf-8", errors="replace")[:MAX_CONTENT_CHARS]
    except OSError:
        return []
    test.tests = test_names(test.content) or test.tests
    if test.status in REFINABLE:
        test.status = WRITTEN
    _persist(loop, test)
    return []


def _observe_run(loop, session, test: ReproductionTest, call: dict, result) -> tuple[list[str], bool]:
    output = str(getattr(result, "output", "") or "")
    failed = (not getattr(result, "ok", False)) or bool(RUN_FAILURE.search(output))
    label = f"{call.get('name')}: " + " ".join(str(v) for v in (call.get("arguments") or {}).values())[:200]
    test.command = test.command or label
    excerpt = failure_excerpt(output)
    if not session.protocol.fixed_files:                     # BEFORE the fix: must fail for the reported reason
        if test.status not in REFINABLE:
            return [], False
        test.before_ok = not failed
        if failed:
            relates, reason = failure_relates(output, test.symptom, _names(loop))
            test.reason, test.failure = reason, excerpt
            if relates:
                test.status = CONFIRMED
                record_evidence(loop, test, False, "before")
                _persist(loop, test, test.summary())
                return [CONFIRMED_NOTE.format(path=test.path, reason=reason, failure=excerpt)], False
            return _refine(loop, test, WRONG_FAILURE, WRONG_FAILURE_NOTE.format(path=test.path, reason=reason,
                                                                                  failure=excerpt)), True
        test.reason = "passed on the current code"
        return _refine(loop, test, NOT_REPRODUCING, NOT_REPRODUCING_NOTE.format(path=test.path)), True
    # AFTER the fix: must pass
    if not test.confirmed and test.status != UNCONFIRMED:
        return [], False
    test.after_ok = not failed
    if test.confirmed:
        test.status = STILL_FAILING if failed else PASSING
        record_evidence(loop, test, not failed, "after")
        _persist(loop, test, test.summary())
    return [], False


def _refine(loop, test: ReproductionTest, status: str, note: str) -> list[str]:
    if test.refinements < MAX_REFINEMENTS:
        test.refinements += 1
        test.status = status
        _persist(loop, test)
        return [note]
    test.status = UNCONFIRMED
    _persist(loop, test, test.summary())
    return _note_once(test, "unconfirmed", UNCONFIRMED_NOTE.format(path=test.path))


def end_note(session, loop=None) -> str | None:
    """
    Turn end: a confirmed reproduction that was not run again after the fix (once). agent.repro_finish_gate: red then
    green is asked also of a fix that never saw its test fail, or whose test still fails (once).
    """
    test = getattr(getattr(session, "protocol", None), "repro", None)
    if test is None or not session.protocol.fixed_files:
        return None
    if test.status != CONFIRMED:
        if loop is None or not _setting(loop._services, "repro_finish_gate", False) \
                or test.status in (PASSING, UNCONFIRMED):   # UNCONFIRMED: told once already, the answer says so
            return None
        notes = _note_once(test, "end_no_red", NO_RED_NOTE.format(path=test.path or test.suggested))
        return notes[0] if notes else None
    notes = _note_once(test, "end_unverified", END_NOTE.format(path=test.path))
    return notes[0] if notes else None


# --------------------------------------------------------------------------- #
# Arena / candidates
# --------------------------------------------------------------------------- #

def current_test(context) -> ReproductionTest | None:
    """The confirmed reproduction test of the chat's current bug turn (None when there is none)."""
    try:
        from engine.agents.modes import debug_mode
        session = debug_mode.session_for(context)
        test = getattr(getattr(session, "protocol", None), "repro", None) if session is not None else None
        return test if test is not None and test.confirmed and test.content else None
    except Exception:
        return None


def materialize(test: ReproductionTest, root: Path, project_root: Path | None = None) -> str:
    """Writes the test into `root` (an isolated copy of the project); returns the target to run, relative to root."""
    relative = ""
    if test.absolute and project_root is not None:
        try:
            relative = Path(test.absolute).resolve().relative_to(Path(project_root).resolve()).as_posix()
        except ValueError:
            relative = ""
    if not relative:
        if test.path and not Path(test.path).is_absolute() and not test.scratch:
            relative = PurePosixPath(test.path).as_posix()
        else:
            relative = PurePosixPath(test.path or test.absolute or "test_repro.py").name
    target = Path(root) / relative
    if not target.resolve().is_relative_to(Path(root).resolve()):     # "../x": never written outside the copy
        relative = PurePosixPath(relative).name
        target = Path(root) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(test.content, encoding="utf-8")
    return relative


def outcome_passed(passed: int, failed: int, errors: int) -> bool:
    return passed > 0 and failed == 0 and errors == 0
