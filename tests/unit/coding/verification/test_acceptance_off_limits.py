"""
Test-first only when it makes sense (engine/coding/verification/acceptance.py tests_off_limits, reproduction.py,
failing_test_reproduced.from_baseline, loop_hooks.verification_work_dir). Bench 2026-12-12 (qwen3.5:9b): on v2/12
("... fallisce ... non toccare i test") the acceptance note made the model write a test in protected tests/, and the
pre-fetch and spectrum hit PermissionError in the temporary chat; on v2/19 it chased its own wrong tests for minutes.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop.common import ANALYSIS_REQUEST, analysis_request
from engine.agents.modes.debug_mode.protocol import DebugProtocol
from engine.coding.analysis import failing_test_reproduced, reproduction
from engine.coding.verification.acceptance import ACCEPTANCE_NOTE, acceptance_first, named_failing_tests

TASK_12 = ("Il test tests/test_recurrence.py::test_monthly_end_of_month fallisce. Il test è giusto. Correggi il "
           "codice in planner/, non toccare i test.")


class Loop:
    def __init__(self, root: Path | None = None, protected=()):
        self.verification = SimpleNamespace(level="standard", generation=0, root=root)
        self.requirements = ["r"]
        self.intent = None
        self.notes: list[str] = []
        self.events: list[tuple[str, str]] = []
        self._ctx = SimpleNamespace(project_root=root, request_protected=tuple(protected))
        self._trace = SimpleNamespace(event=lambda kind, text, **_: self.events.append((kind, text)))
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace()))

    def add_note(self, text):
        self.notes.append(text)


def project(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_recurrence.py").write_text("def test_monthly_end_of_month():\n    assert False\n")
    return tmp_path


def acceptance_given(loop) -> bool:
    title = ACCEPTANCE_NOTE.partition("]")[0]
    return any(note.startswith(title) for note in loop.notes)


def test_a_plain_bug_request_still_gets_the_acceptance_note(tmp_path):
    loop = Loop(project(tmp_path))
    assert acceptance_first(loop, "Fix the bug in planner/dates.py: add_months loses the 31st")
    assert acceptance_given(loop)


def test_no_acceptance_note_when_the_request_forbids_changing_the_tests(tmp_path):
    loop = Loop(project(tmp_path))
    assert not acceptance_first(loop, "Fix the discount bug in cart.js. Do not change the tests in test/.")
    assert not acceptance_given(loop) and loop.events[-1][0] == "acceptance_skipped"


def test_no_acceptance_note_when_the_protected_globs_cover_the_tests(tmp_path):
    loop = Loop(project(tmp_path), protected=("<tests>",))
    assert not acceptance_first(loop, "Fix the bug in planner/dates.py")
    assert not acceptance_given(loop)


def test_no_acceptance_note_when_the_request_names_an_existing_failing_test(tmp_path):
    root = project(tmp_path)
    request = "The test tests/test_recurrence.py::test_monthly_end_of_month fails: fix the bug in planner/"
    assert named_failing_tests(request, root) == ["tests/test_recurrence.py::test_monthly_end_of_month"]
    assert named_failing_tests(request.replace("test_recurrence", "test_missing"), root) == []
    loop = Loop(root)
    assert not acceptance_first(loop, request)
    assert not acceptance_given(loop)


def test_the_reproduction_goes_to_scratch_when_the_tests_are_off_limits():
    assert reproduction.wants_scratch("Do not change the tests, fix the parser")
    assert reproduction.wants_scratch(TASK_12)
    assert not reproduction.wants_scratch("Fix the parser in parse.py")


def test_a_named_failing_test_is_the_reproduction(tmp_path):
    root = project(tmp_path)
    loop = Loop(root)
    protocol = DebugProtocol()
    protocol.activate("bug")
    loop.debug = SimpleNamespace(active=True, protocol=protocol)
    assert reproduction.request_first(loop, TASK_12) is None
    assert loop.notes and loop.notes[-1].startswith("[Reproduction] The failing test the request names")
    assert protocol.reproduction == "run_tests: tests/test_recurrence.py::test_monthly_end_of_month"


def test_the_baseline_run_marks_the_named_failure_reproduced(tmp_path):
    root = project(tmp_path)
    loop = Loop(root)
    loop._request_text = TASK_12
    protocol = DebugProtocol()
    protocol.activate("bug")
    loop.debug = SimpleNamespace(active=True, protocol=protocol)
    test_id = "tests/test_recurrence.py::test_monthly_end_of_month"
    session = SimpleNamespace(root=root, baseline={"statuses": {test_id: "failed"}},
                              _failure_texts={test_id: "assert date(2024, 3, 29) == date(2024, 3, 31)"})
    assert failing_test_reproduced.from_baseline(loop, session)
    assert loop.failure_reproduced and protocol.stage != "reproduce"
    assert "2024, 3, 29" in protocol.failure
    assert not failing_test_reproduced.from_baseline(loop, session)               # once
    green = Loop(root)
    green._request_text = TASK_12
    assert not failing_test_reproduced.from_baseline(green, SimpleNamespace(root=root, baseline={
        "statuses": {test_id: "passed"}}))
    assert not getattr(green, "failure_reproduced", False)


def test_the_work_folder_of_a_temporary_chat_is_its_own_tmp(tmp_path, monkeypatch):
    from engine.coding.verification import loop_hooks
    from engine.core import temporary_scope

    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data"))))
    context = SimpleNamespace(conversation_id="c1")
    assert loop_hooks.verification_work_dir(services, context) == tmp_path / "data" / "verification" / "work" / "c1"
    monkeypatch.setattr(temporary_scope, "current", lambda: SimpleNamespace(tmp_dir=str(tmp_path / "tmpchat")))
    work = loop_hooks.verification_work_dir(services, context)
    assert work == tmp_path / "tmpchat" / "verification" and work.is_dir()


def test_the_analysis_request_names_what_the_request_protects():
    assert analysis_request(SimpleNamespace(_ctx=SimpleNamespace(request_protected=()))) == ANALYSIS_REQUEST
    text = analysis_request(SimpleNamespace(_ctx=SimpleNamespace(request_protected=("<tests>", "b.py"))))
    assert text.startswith(ANALYSIS_REQUEST) and "the tests" in text and "b.py" in text


# Night trial 2026-12-20 (docs/research/2026-12-21-ca0-new3arm-forensics.md): no test of the turn can fail on the old code
TASK_06 = ("The three shape classes in shapes/ duplicate the same validation and comparison code. Refactor:\n"
           "- add a base class `Shape` in shapes/base.py with the shared logic;\n"
           "The public API must not change: same error messages.")
TASK_13 = ("wallet/ledger.py has almost no tests. Write a thorough pytest suite in tests/test_ledger.py that pins down "
           "its behaviour: ... every error case. The tests must pass on the current code. Do not change wallet/ledger.py.")
TASK_14 = ("Le funzioni di src/validate.js non hanno test. Scrivi una suite completa con node:test in "
           "test/validate.test.mjs che ne fissi il comportamento: casi validi, casi limite e tutti i messaggi di errore. "
           "I test devono passare con il codice attuale (npm test / node --test). Non modificare src/.")


def test_no_acceptance_note_when_the_new_tests_must_pass_on_the_current_code(tmp_path):
    root = project(tmp_path)
    for request in (TASK_13, TASK_14):
        loop = Loop(root)
        assert not acceptance_first(loop, request)
        assert not acceptance_given(loop)
        assert loop.events[-1] == ("acceptance_skipped", "the new tests must pass on the current code")


def test_no_acceptance_note_on_a_refactor_that_keeps_the_behaviour(tmp_path):
    root = project(tmp_path)
    loop = Loop(root)
    assert not acceptance_first(loop, TASK_06)
    assert not acceptance_given(loop) and loop.events[-1][0] == "acceptance_skipped"
    loop = Loop(root)                   # a speed-up with the same results, in Italian
    assert not acceptance_first(loop, "Correggi: sensors.stats ci mette troppo, rendila veloce mantenendo "
                                      "esattamente gli stessi risultati")


def test_bug_fixes_and_features_keep_the_note(tmp_path):
    root = project(tmp_path)
    for request in (
            # v2/03: a bug fix that keeps the public API is not a refactor: its reproduction test is wanted
            "La disponibilità è sbagliata con più ordini. Trova la causa e correggila senza cambiare l'API pubblica.",
            # v2/20: a feature that also asks for tests
            "Add to the Emitter in src/emitter.js once(event, fn) and off(event, fn), and add tests.",
            "Refactor the parser and add support for comments"):        # a refactor that changes behaviour
        loop = Loop(root)
        assert acceptance_first(loop, request), request
        assert acceptance_given(loop)


def test_a_sentence_broken_over_two_lines_is_still_read(tmp_path):
    """m08: "The tests\n must pass on the current code" pins the tests as one sentence; a blank line still ends it."""
    root = project(tmp_path)
    loop = Loop(root)
    assert not acceptance_first(loop, "Add tests for the Emitter in src/emitter.js. The tests\n must pass on the "
                                      "current code, do not change it.")
    assert loop.events[-1] == ("acceptance_skipped", "the new tests must pass on the current code")
    loop = Loop(root)                   # a blank line between the two halves: two sentences, the note stays
    assert acceptance_first(loop, "Add to the Emitter in src/emitter.js once(event, fn) and add tests. The tests\n\n"
                                  "must pass on the current code")
