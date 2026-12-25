"""
Acceptance tests first (feature / bug turns with a requirements checklist at standard+; glue: loop_hooks.acceptance_first).

The note asks the model for the tests BEFORE the implementation, lists the Intent Contract's input -> output examples
as the first test cases, and says WHERE those tests go: the project's tests folder (tests/, test/, spec/, __tests__/),
or beside the module they test when that is the project's convention, never outputs/ or the chat working folder.
Tests written there are invisible to the impact runs and to the red/green proof (bench v2/01, v2/03: "verified" on
tests nobody ran), and the generic working method ("to save elsewhere create the file in outputs/") must not win over
this for project tests.

negative_example_inputs(loop): the inputs of the contract's NEGATIVE examples (expected output: nothing, empty, an
error, unchanged). A new test built on one of them passes on the old code by nature, so the red/green proof reports it
without blocking (redgreen.negative_case, session.negative_examples).

tests_off_limits(loop, text): no note when the request forbids changing the tests (or its protected globs cover them,
engine/coding/workspace/request_protections.py) or names an existing failing test, which is the reproduction already
(bench 2026-12-12: a test written in protected tests/ on v2/12, two minutes chasing its own wrong tests on v2/19).

behaviour_kept(text): no note either when no test of the turn can fail on the old code by design (night trial
2026-12-20, docs/research/2026-12-21-ca0-new3arm-forensics.md):
  - the tests ARE the deliverable and must pass on the current code ("write a pytest suite ... the tests must pass on
    the current code", "i test devono passare con il codice attuale"): v2/13 and v2/14 got "see them fail, then
    implement until they pass" next to "do not change wallet/ledger.py";
  - a refactor or a speed-up that must keep the behaviour ("the public API must not change", "same results"): v2/06
    got the note through "add a base class" and spent 5,326 of its 7,660 generated tokens (~160 s) on its own tests.
The existing tests stay the criterion, as for a request that names a failing test.

agent.acceptance_minimal (off by default: its gain needs a GPU trial): on a feature / bug turn of a small model (auto)
the note asks for ONE short test of the main behaviour instead of the normal, edge, regression and negative cases of
every requirement. In the night trial qwen3.5:9b spent 15,653 generated tokens (~480 s at ~33 tokens/s) on its own test
files in the 10 tasks that were not test-writing tasks, against 11,095 on the source edits of all 12.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from engine.coding.verification.impact import is_test_file
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

# Multilingual user-input data: words of bug-fix and feature requests (keep the languages when editing)
BUG_REQUEST = re.compile(
    r"\b(bugs?|fix\w*|broken|crash\w*|errors?|fails?|failing|wrong|regression|doesn'?t work|not working|incorrect|"
    r"correggi\w*|sistema|risolvi|errore|non funziona|rotto|sbagliat\w*|corrige\w*|arregla\w*|repara\w*|fehler|"
    r"behebe?n?|kaputt|corrija|conserte)\b", re.IGNORECASE)
FEATURE_REQUEST = re.compile(
    r"\b(add|adds|adding|implement\w*|support|create|new feature|feature|extend|allow|enable|introduce|"
    r"aggiungi|implementa\w*|crea|supporta|nuova funzionalit\w*|estendi|ajoute[rz]?|implémente[rz]?|añad\w*|"
    r"agrega\w*|hinzuf\w*|implementier\w*|adicion\w*)\b", re.IGNORECASE)
# Multilingual user-input data: words of refactor requests a coding turn does not take for a bug or a feature: renames,
# module splits and moves, migrations, speed-ups (CA-10; keep the languages when editing). Read only by the localization
# with agent.localization_refactor on (engine/coding/analysis/localization/turn.py)
REFACTOR_REQUEST = re.compile(
    r"\b(renam\w*|refactor\w*|split|splitting|move|moving|migrat\w*|speed (it |them )?up|too slow|faster|"
    r"make (it|them) fast|optimi[sz]\w*|rinomin\w*|sposta\w*|dividi|separa|rifattorizz\w*|migra\w*|"
    r"troppo lent\w*|ci mette troppo|rend\w* (più )?veloc\w*|ottimizz\w*|renomm\w*|déplace[rz]?|migre[rz]?|"
    r"trop lent\w*|renombr\w*|mueve|divide|demasiado lent\w*|umbenenn\w*|verschieb\w*|migrier\w*|optimier\w*|"
    r"zu langsam|renome\w*|mova|otimiz\w*)\b", re.IGNORECASE)
# Multilingual user-input data: an expected output that is "nothing" (a negative example; keep the languages)
NEGATIVE_OUTPUT = re.compile(
    r"^\s*[`\"']?(\[\]|\{\}|\(\)|\"\"|''|none|null|nil|nothing|empty|false|0|no\b.*|not\b.*|unchanged|same as "
    r"(before|today|now)|(an? )?\w*(error|exception)\b.*|raises?\b.*|throws?\b.*|rejects?\b.*|"
    r"niente|nessun\w*|vuot\w*|invariat\w*|identic\w*|uguale a (prima|oggi)|errore\b.*|solleva\b.*|"
    r"rien|aucun\w*|vide|inchangé\w*|erreur\b.*|nada|ningun\w*|vac[ií]\w*|sin cambios|error\b.*|"
    r"nichts|kein\w*|leer|unverändert|fehler\b.*)[`\"']?\s*\.?\s*$", re.IGNORECASE)

# Multilingual user-input data: the new tests must pass on the code as it is today (a test-writing request; keep the
# languages when editing)
TESTS_PASS_ON_CURRENT = re.compile(
    r"\b(tests?|suite|specs?)\b[^.\n]{0,60}\b(must|should|have to|need to|devono|dovranno|deve|doivent|deben|müssen|"
    r"devem)\s+(pass|passare|réussir|passer|pasar|bestehen|passar)\b[^.\n]{0,40}\b(current|existing|present|today'?s|"
    r"attual\w*|esistent\w*|actuel\w*|actual\w*|aktuell\w*|bestehend\w*|atual\w*)\b|"
    r"\b(pins? down|pin down|fissi\w*|fissare|fixe[rz]?|fije|festhalten)\b[^.\n]{0,30}\b(its|their|the|il|lo|le|"
    r"leur|son|su|sein|ihr|o)\s+(current\s+)?(behaviou?r|comportament\w*|comportement|comportamiento|verhalten)\b",
    re.IGNORECASE)
# Multilingual user-input data: the change must keep the behaviour (a refactor or a speed-up with the same results;
# keep the languages when editing)
BEHAVIOUR_KEPT = re.compile(
    r"\b(must not|should not|mustn'?t|shouldn'?t|may not|cannot) change\b|\bwithout changing\b|"
    r"\b(same|identical) (results?|behaviou?r|outputs?|public api|api|signatures?)\b|\bbehaviou?r unchanged\b|"
    r"\b(non deve|non devono|non può|non possono) cambiare\b|\bsenza cambiar\w*\b|\bstess[io] (risultat\w*|"
    r"comportament\w*|firm\w*|api)\b|\bmantenendo (esattamente )?(gli |lo |la |le |i |il )?stess\w*\b|"
    r"\bsans changer\b|\bm[êe]mes? (r[ée]sultats?|comportement)\b|\bsin cambiar\b|\bmismos? (resultados?|"
    r"comportamiento)\b|\bohne\b[^.\n]{0,30}\bzu (ändern|verändern)\b|\bgleichen? (ergebnisse|verhalten)\b|"
    r"\bsem (mudar|alterar)\b|\bmesmos? (resultados?|comportamento)\b",
    re.IGNORECASE)

ACCEPTANCE_NOTE = (
    "[Acceptance tests first] Before implementing, write or extend the tests for each requirement above that describes "
    "behaviour: the normal case, the edge cases, a regression test reproducing the bug (for a fix) and a negative case "
    "(invalid input, what must not happen). Put them in the project, in {where}: NOT in outputs/ and NOT in the chat "
    "working folder, which the automatic test runs cannot see. Run them and see them fail, then implement until they "
    "pass: until your first source edit their failures are expected (acceptance pending), not regressions. The "
    "automatic verification checks that the new tests fail on the old code.")
ACCEPTANCE_NOTE_MINIMAL = (
    "[Acceptance tests first] Before implementing, add ONE short test (a few asserts, about 30 lines at most) of the "
    "main behaviour the request asks for (for a fix: the reproduction of the bug), in {where}: NOT in outputs/ and NOT "
    "in the chat working folder. Run it and see it fail, then implement until it passes; change that test only if it "
    "contradicts the request. Until your first source edit its failure is expected (acceptance pending), not a "
    "regression.")
EXAMPLES_TITLE = "Write these test cases first (from the examples of the request, one test each):"
MAX_EXAMPLE_TESTS = 3

TEST_FOLDERS = ("tests", "test", "spec", "__tests__")
SOURCE_PARENTS = ("src", "lib", "app", "pkg")
SKIP_DIRS = {".git", ".hg", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", "target", ".tox",
             "vendor", ".mypy_cache", ".pytest_cache", "site-packages"}
MAX_SCAN_FILES = 600


# --------------------------------------------------------------------------- #
# Where the project keeps its tests
# --------------------------------------------------------------------------- #

def tests_folder(root: Path) -> str:
    """The project's tests folder relative to the root ("tests/", "src/__tests__/"...), "" when none exists."""
    for name in TEST_FOLDERS:
        if (root / name).is_dir():
            return f"{name}/"
    for parent in SOURCE_PARENTS:
        for name in TEST_FOLDERS:
            if (root / parent / name).is_dir():
                return f"{parent}/{name}/"
    return ""


def _test_beside_module(root: Path) -> str:
    """A test file that lives next to the code it tests (Go, JS, Rust unit tests...), or ""; a bounded walk."""
    seen = 0
    for folder, dirs, files in foreign_dirs.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        parts = Path(folder).relative_to(root).parts
        if any(part in TEST_FOLDERS for part in parts):
            continue
        for name in sorted(files):
            seen += 1
            if seen > MAX_SCAN_FILES:
                return ""
            relative = "/".join([*parts, name])
            if is_test_file(relative):
                return relative
    return ""


def tests_location(root: Path | None) -> str:
    """Where the new tests of the project go, as a phrase for the notes ("the tests/ folder", "beside the module...")."""
    try:
        root = Path(root) if root is not None else None
        folder = tests_folder(root) if root is not None else ""
        if folder:
            return f"the {folder} folder"
        beside = _test_beside_module(root) if root is not None else ""
        if beside:
            return f"the folder of the module they test, as the project does (e.g. {beside})"
    except OSError as exc:
        logger.debug("Tests folder not detected: %s", exc)
    return "a tests/ folder at the project root (create it)"


def drop_minimal_note(loop) -> None:
    """The reproduction-test-first note orders the same one test (written, seen failing, kept): the minimal acceptance
    note leaves the notes not yet sent, its examples stay. The full note asks for more (edge cases) and stays."""
    start = ACCEPTANCE_NOTE_MINIMAL.partition("add ONE")[0]
    kept = []
    for note in getattr(loop, "_pending_notes", None) or []:
        if note.startswith(start + "add ONE"):
            note = note[note.index(EXAMPLES_TITLE):] if EXAMPLES_TITLE in note else ""
        if note:
            kept.append(note)
    if hasattr(loop, "_pending_notes"):
        loop._pending_notes = kept


def acceptance_note(root: Path | None, minimal: bool = False) -> str:
    return (ACCEPTANCE_NOTE_MINIMAL if minimal else ACCEPTANCE_NOTE).format(where=tests_location(root))


def minimal_wanted(loop) -> bool:
    """agent.acceptance_minimal for the turn's model (off | auto = small models | on); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        return on_for_size(agent, "acceptance_minimal", getattr(getattr(loop, "_config", None), "model", None),
                           default="off")
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Examples of the Intent Contract
# --------------------------------------------------------------------------- #

def _examples(loop) -> list[dict]:
    intent = getattr(loop, "intent", None)
    examples = (getattr(intent, "examples", None) or []) if intent is not None else []
    return [example for example in examples if isinstance(example, dict)]


def example_lines(loop) -> list[str]:
    """Input -> output examples of the turn's Intent Contract as test cases to write first ([] without examples)."""
    lines = []
    for example in _examples(loop)[:MAX_EXAMPLE_TESTS]:
        given = " ".join(str(example.get("input") or "").split())[:120]
        wanted = " ".join(str(example.get("output") or "").split())[:80]
        if given and wanted:
            lines.append(f"- {given} -> {wanted}")
    return lines


def negative_example_inputs(loop) -> list[str]:
    """Inputs of the examples whose expected output is "nothing" (empty, none, an error, unchanged)."""
    found = []
    for example in _examples(loop):
        given = " ".join(str(example.get("input") or "").split())
        if given and NEGATIVE_OUTPUT.match(str(example.get("output") or "")):
            found.append(given[:200])
    return found


# --------------------------------------------------------------------------- #
# When tests first make no sense (bench 2026-12-12, v2/12 and v2/19)
# --------------------------------------------------------------------------- #

def named_failing_tests(text: str, root: Path | None) -> list[str]:
    """The failing tests the request names whose file exists in the project ("tests/x.py::test_y fallisce")."""
    if root is None:
        return []
    from engine.coding.analysis.localization.frames import failing_test_ids
    found = []
    for test_id in failing_test_ids(text or ""):
        path = test_id.split("::", 1)[0]
        try:
            if path and not path.startswith("-") and (Path(root) / path).resolve().is_file():
                found.append(test_id)
        except (OSError, ValueError):
            continue
    return found


def tests_off_limits(loop, request_text: str) -> str:
    """Why no new test may be asked for in this turn ("" = they may): the request forbids changing the tests (or its
    protected globs cover them), or it names an existing failing test, which is the reproduction already."""
    from engine.coding.workspace.request_protections import covers_tests, forbids_test_edits
    context = getattr(loop, "_ctx", None)
    if forbids_test_edits(request_text) or covers_tests(getattr(context, "request_protected", None)):
        return "the request forbids changing the tests"
    if named_failing_tests(request_text, getattr(context, "project_root", None)):
        return "the request names an existing failing test"
    return ""


def behaviour_kept(request_text: str) -> str:
    """Why no new test can fail on the old code by design ("" = it can): the tests are the deliverable and must pass
    on the current code, or a refactor / speed-up must keep the behaviour."""
    # One line break inside a sentence is not a sentence end ("The tests\n must pass on the current code", micro
    # suite m08); a blank line still is
    text = re.sub(r"(?<!\n)[ \t]*\n(?!\n)[ \t]*", " ", str(request_text or ""))
    if TESTS_PASS_ON_CURRENT.search(text):
        return "the new tests must pass on the current code"
    if REFACTOR_REQUEST.search(text) and BEHAVIOUR_KEPT.search(text):
        return "a refactor that keeps the behaviour: the existing tests are the criterion"
    return ""


def evidence_pins(loop, request_text: str) -> str:
    """agent.test_evidence (off by default): the tests must pass on the current code, read on the request with its
    line breaks joined ("The tests\n must pass on the current code" got the note: micro suite m08)."""
    try:
        from engine.coding.assist import test_evidence
        if test_evidence.mode_on(loop._services.settings, getattr(loop._config, "model", None)) and \
                test_evidence.pins_current(request_text):
            return "the new tests must pass on the current code"
    except Exception as exc:                                  # a help: the note stays as before
        logger.debug("Test evidence not read: %s", exc)
    return ""


# --------------------------------------------------------------------------- #
# Glue
# --------------------------------------------------------------------------- #

def acceptance_first(loop, request_text: str) -> bool:
    """
    Feature / bug turn with requirements at standard+: the acceptance-tests-first note (a note, never a block); the
    examples of the Intent Contract are listed in it as the first test cases. A performance goal without a metric
    also gets the measure-first note (intent_checks.measure_first), at any level.
    """
    session = getattr(loop, "verification", None)
    if session is None or getattr(loop, "failure_reproduced", False):
        return False
    from engine.coding.verification.intent_checks import measure_first
    try:
        measure_first(loop)
    except Exception as exc:                                  # a help: never breaks the turn
        logger.warning("Measure-first note not added: %s", exc)
    try:
        session.negative_examples = negative_example_inputs(loop)   # red/green: negative cases are not blocking
    except Exception as exc:
        logger.debug("Negative examples not read: %s", exc)
    if session.level not in ("standard", "thorough") or not getattr(loop, "requirements", None):
        return False
    text = str(request_text or "")
    if not (BUG_REQUEST.search(text) or FEATURE_REQUEST.search(text)):
        return False
    off_limits = tests_off_limits(loop, text) or behaviour_kept(text) or evidence_pins(loop, text)
    if off_limits:                                            # no test to write: the existing ones are the criterion
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("acceptance_skipped", off_limits, problem=False)
        return False
    minimal = minimal_wanted(loop)
    examples = example_lines(loop)[:1] if minimal else example_lines(loop)
    note = acceptance_note(getattr(session, "root", None), minimal)
    loop.add_note(note + ("\n" + EXAMPLES_TITLE + "\n" + "\n".join(examples) if examples else ""))
    return True


__all__ = ["ACCEPTANCE_NOTE", "ACCEPTANCE_NOTE_MINIMAL", "BEHAVIOUR_KEPT", "BUG_REQUEST", "EXAMPLES_TITLE", "FEATURE_REQUEST", "REFACTOR_REQUEST",
           "TESTS_PASS_ON_CURRENT", "acceptance_first", "behaviour_kept", "minimal_wanted", "named_failing_tests", "tests_off_limits",
           "acceptance_note", "drop_minimal_note", "example_lines", "negative_example_inputs", "tests_folder", "tests_location"]
