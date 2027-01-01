"""
Evidence-first test writing (agent.test_evidence: off | auto = small models | on; OFF until its GPU run).

Night trial 2026-12-20 (docs/research/2026-12-22-test-writing.md): every arm (CarlEgid, OpenHands, the minimal loop)
lost the test-writing tasks v2/13 and v2/14 and the feature-with-tests task v2/20. Read step by step, the losses have
three general causes, and this package answers each with deterministic work, no model call:

  1. the model GUESSES what the current code returns (v2/13: 11 of 45 tests failed on the current code - withdrawals
     without funds, the fee forgotten in the balance, a transfer to an account never opened);
     -> observe.py / card.py: before step 1 the code named in a "the tests must pass on the current code" request is
        RUN in the sandbox on generated inputs (values.py: the comparisons' boundaries, name palettes) and the note
        lists what it returned and raised, one line per call, in the test's language. Offline: the lines the note
        shows tell apart the original from 10 of 10 hidden mutants of v2/13 and of v2/14 (8 of 8 of the micro suite's
        m08 after two general fixes), so tests copying them reach the 0.8 kill ratio the grading asks for;
  2. one write of the whole test file (3,400-4,600 tokens, ~2 minutes of decode) with the wrong assertion library
     (chai's assert.propertyVal on node:assert) and no import of a class it uses;
     -> kit.py: the runner, its assertions, the exact import line, batches of at most 8 tests run at once;
  3. run_tests hid node's expected / actual values (only "name: 'AssertionError'" reached the model on v2/14, v2/20);
     -> failures.py: a node / npm run goes through the per-test parser and keeps location, message, expected, actual
        (as go and cargo already did). Every run since 2026-12-25, not only with the setting on.
The table and the kit are one step note, added once before the first step. Nothing blocks, no tool schema changes.

    await prepare(loop, request_text)          # prompting._prepare_code_context, lazy import
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

SETTING = "test_evidence"
DEFAULT_BUDGET_S = 8.0
# Multilingual user-input data: a request to write or add tests (keep the languages when editing)
WRITES_TESTS = re.compile(
    r"\b(write|add|create|extend|scrivi|aggiungi|crea|estendi|écri\w*|ajoute\w*|escrib\w*|añad\w*|agreg\w*|"
    r"schreib\w*|füge?|hinzufüg\w*|escrev\w*|adicion\w*)\b[^.\n]{0,80}\b(tests?|test suite|suite|specs?|unit tests?)\b",
    re.IGNORECASE)
SOURCE_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|js|mjs|cjs))(?![\w/-])")


def mode_on(settings, model) -> bool:
    """agent.test_evidence for the model (off | auto = size class small | on); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(getattr(settings, "agent", settings), SETTING, model, default="off")
    except Exception:
        return False


def normalised(text: str) -> str:
    return " ".join(str(text or "").split())


def pins_current(text: str) -> bool:
    """The tests must pass on the current code (a test-writing request for existing behaviour)."""
    from engine.coding.verification.acceptance import TESTS_PASS_ON_CURRENT
    return bool(TESTS_PASS_ON_CURRENT.search(normalised(text)))


def only_tests_asked(text: str) -> bool:
    """
    Tests for the code as it is: they must pass on it, and the request forbids changing a source file. Narrower than
    pins_current, which also reads "add once(); the tests must pass with the existing API": read on every turn, so a
    request that asks for new behaviour must never match.
    """
    from engine.coding.workspace.request_protections import TESTS, globs_from_request, is_test_path
    return pins_current(text) and any(glob != TESTS and not is_test_path(glob.replace("*", "x"))
                                      for glob in globs_from_request(text))


def mark_pinned(loop, request_text: str) -> None:
    """
    The turn's verification knows that a failing new test is a wrong test (classification.py). Without it, v2/13 and
    v2/14 read "no source file has changed yet: implement until they pass, do not weaken the tests" in 6 recorded runs,
    the opposite of a request that says the code must not change.
    """
    session = getattr(loop, "verification", None)
    if session is not None and only_tests_asked(request_text):
        session.tests_pin_current = True


def writes_tests(text: str) -> bool:
    return pins_current(text) or bool(WRITES_TESTS.search(normalised(text)))


def named_sources(root: Path, text: str, limit: int = 3) -> list[str]:
    """The Python / JavaScript source files (not tests) the request names that exist in the project."""
    from engine.coding.verification.impact import is_test_file
    found: list[str] = []
    for match in SOURCE_PATH.finditer(text or ""):
        rel = match.group(1)[2:] if match.group(1).startswith("./") else match.group(1)
        try:
            path = (Path(root) / rel).resolve()
            exists = path.is_file() and Path(root).resolve() in path.parents
        except (OSError, ValueError):
            exists = False
        if exists and not is_test_file(rel) and rel not in found:
            found.append(rel)
    return found[:limit]


def wanted(loop, request_text: str) -> bool:
    """A main coding turn on an open project with computer access whose request writes tests, setting on."""
    config, context = loop._config, loop._ctx
    if not (getattr(config, "coding", False) and getattr(config, "stream_to_user", True)):
        return False
    if (not getattr(context, "project_root", None) or not getattr(context, "computer_access", False)
            or getattr(context, "restricted", False) or getattr(context, "plan_mode", False)):
        return False
    if not mode_on(loop._services.settings, getattr(config, "model", None)):
        return False
    return writes_tests(request_text)


async def build_note(loop, request_text: str) -> tuple[str, dict]:
    """The note and its facts for the trace: the observed table (pins-current requests) and the kit."""
    from engine.coding.assist.test_evidence.api import read_module
    from engine.coding.assist.test_evidence.card import table_note
    from engine.coding.assist.test_evidence.kit import kit_note

    context = loop._ctx
    root = Path(context.project_root)
    files = named_sources(root, request_text)
    current = pins_current(request_text)
    facts: dict = {"files": files, "pins_current": current, "rows": 0, "seconds": 0.0, "not_run": ""}
    parts = []
    apis = [api for api in (read_module(root, rel) for rel in files) if api is not None and api.names]
    if current and apis:
        table = await _observe(loop, root, [api.path for api in apis])
        facts.update(rows=table.rows, seconds=table.seconds, not_run=table.not_run)
        note = table_note(table)
        if note:
            parts.append(note)
    kit = kit_note(root, request_text, apis, current)
    if kit:
        parts.append(kit)
    return "\n\n".join(parts), facts


async def _observe(loop, root: Path, files: list[str]):
    """The harness in the chat's sandbox (network off, the project read-only, only the job folder writable)."""
    from engine.coding.assist.probes.report import ProbeReport
    from engine.coding.assist.probes.runner.entry_points import _python
    from engine.coding.assist.probes.runner.execution import _job_folder, sandbox_executor
    from engine.coding.assist.test_evidence.observe import observe

    context = loop._ctx
    folder = _job_folder(context)
    executor = sandbox_executor(context, folder, root, ProbeReport())
    agent = loop._services.settings.agent
    budget = float(getattr(agent, "test_evidence_max_s", DEFAULT_BUDGET_S) or DEFAULT_BUDGET_S)
    try:
        return await observe(root, files, executor, folder, python=_python(context, root, None),
                             node=shutil.which("node") or "node", budget_s=budget)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def prepare(loop, request_text: str) -> bool:
    """Adds the note before the first step; True when it did. Never raises."""
    try:
        mark_pinned(loop, request_text)                       # whatever the setting: it only corrects an advice
        if not wanted(loop, request_text):
            return False
        from engine.core.i18n import msg
        await loop._ctx.status(msg("Running"))
        note, facts = await build_note(loop, request_text)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("test_evidence", f"{len(facts['files'])} file(s), {facts['rows']} call(s) observed in "
                                         f"{facts['seconds']} s" + (f"; not run: {facts['not_run']}" if facts['not_run']
                                                                    else ""), problem=False)
        session = getattr(loop, "verification", None)
        if facts["pins_current"] and session is not None:
            session.tests_pin_current = True              # a failing new test is a wrong test (classification.py)
        if not note:
            return False
        loop.add_note(note)
        return True
    except Exception as exc:                                  # a help: never breaks the turn
        logger.warning("Test evidence not prepared: %s", exc)
        return False


__all__ = ["SETTING", "WRITES_TESTS", "build_note", "mark_pinned", "mode_on", "named_sources", "only_tests_asked",
           "pins_current",
           "prepare", "wanted", "writes_tests"]
