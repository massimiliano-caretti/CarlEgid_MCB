"""
agent.test_evidence, when it acts (engine/coding/assist/test_evidence/__init__.py and its three hooks):

  - off by default; auto = small models (qwen3.5:9b yes, a 70B no); on = every model
  - a test-writing request (several languages); "the tests must pass on the current code" read with its line breaks
    joined (the micro suite's m08 breaks the sentence over two lines)
  - only a main coding turn on a project with computer access, not restricted, not in plan mode
  - prepare: one note (the observed table for pins-current requests, then the kit), a trace event, the session told
    that a failing new test is a wrong test; never raises
  - the hooks: acceptance's "existing tests are the criterion" reason, the verification finding's advice, and
    run_tests' node summary keep their old behaviour with the setting off
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.assist import test_evidence as T
from engine.coding.assist.probes.runner.execution import local_executor
from engine.coding.assist.test_evidence.card import TITLE
from engine.coding.verification import acceptance
from engine.coding.verification import classification as C
from engine.coding.verification import findings as F
from engine.core.settings.agent import AgentSettings
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.code.tests import _parsed_summary

from tests.unit.coding.assist.test_evidence.test_kit_failures import TAP

SMALL = ModelInfo("qwen3.5:9b", parameter_size="9.7B")
BIG = ModelInfo("big:70b", parameter_size="70B")
REQUEST = ("bank/book.py has almost no tests. Write a pytest suite in tests/test_book.py. The tests\n"
           "must pass on the current code. Do not change bank/book.py.")
SOURCE = "def band(score):\n    if score >= 50:\n        return 'pass'\n    return 'fail'\n"


def _settings(mode: str):
    return SimpleNamespace(agent=SimpleNamespace(test_evidence=mode, test_evidence_max_s=5))


def test_the_setting_is_off_by_default_and_auto_means_small_models():
    assert AgentSettings().test_evidence == "off" and AgentSettings().test_evidence_max_s == 8.0
    assert not T.mode_on(SimpleNamespace(agent=SimpleNamespace()), SMALL)
    assert not T.mode_on(_settings("off"), SMALL)
    assert T.mode_on(_settings("auto"), SMALL) and not T.mode_on(_settings("auto"), BIG)
    assert T.mode_on(_settings("on"), BIG)


def test_requests_that_write_tests_and_pin_the_current_code():
    assert T.pins_current(REQUEST)                                    # the sentence broken over two lines
    assert T.writes_tests("Add unit tests for once() and off() in test/emitter.test.mjs")
    assert T.writes_tests("Scrivi dei test per wallet/ledger.py") and T.writes_tests("Écris des tests pour f")
    assert not T.writes_tests("Fix the rounding bug in invoicing/totals.py")
    assert not T.pins_current("Add a once() method and tests for it")


def test_named_sources_are_existing_source_files_inside_the_project(tmp_path):
    (tmp_path / "bank").mkdir()
    (tmp_path / "bank" / "book.py").write_text(SOURCE)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_book.py").write_text("")
    text = REQUEST + " See also ../outside.py, bank/missing.py and ./bank/book.py again."
    assert T.named_sources(tmp_path, text) == ["bank/book.py"]


class _Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", problem=True, **_):
        self.events.append((kind, text))


class _Loop:
    def __init__(self, root: Path, mode: str = "auto", **context):
        async def status(_text):
            return None

        self._services = SimpleNamespace(settings=_settings(mode))
        self._config = SimpleNamespace(coding=True, stream_to_user=True, model=SMALL)
        self._ctx = SimpleNamespace(project_root=str(root), computer_access=True, restricted=False, plan_mode=False,
                                    status=status, **context)
        self._trace = _Trace()
        self.verification = SimpleNamespace(tests_pin_current=False)
        self.notes = []

    def add_note(self, text):
        self.notes.append(text)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "bank").mkdir(parents=True)
    (tmp_path / "bank" / "__init__.py").write_text("")
    (tmp_path / "bank" / "book.py").write_text(SOURCE)
    (tmp_path / "conftest.py").write_text("")
    return tmp_path


def _local(monkeypatch):
    """The sandbox is the turn's: the tests run the harness in a plain subprocess."""
    from engine.coding.assist.test_evidence.observe import observe

    async def run(loop, root, files):
        folder = Path(loop._ctx.project_root).parent / "job"
        folder.mkdir(exist_ok=True)
        return await observe(root, files, local_executor, folder, python=sys.executable)

    monkeypatch.setattr(T, "_observe", run)


def test_wanted_only_on_a_main_coding_turn_with_the_setting_on(tmp_path):
    root = _project(tmp_path)
    assert T.wanted(_Loop(root), REQUEST)
    assert not T.wanted(_Loop(root, mode="off"), REQUEST)
    assert not T.wanted(_Loop(root), "Fix the band() threshold in bank/book.py")
    for change in ({"computer_access": False}, {"restricted": True}, {"plan_mode": True}, {"project_root": ""}):
        loop = _Loop(root)
        for key, value in change.items():
            setattr(loop._ctx, key, value)
        assert not T.wanted(loop, REQUEST), change
    loop = _Loop(root)
    loop._config.coding = False
    assert not T.wanted(loop, REQUEST)


def test_prepare_adds_the_table_and_the_kit_once_and_marks_the_session(tmp_path, monkeypatch):
    _local(monkeypatch)
    loop = _Loop(_project(tmp_path / "p"))
    assert asyncio.run(T.prepare(loop, REQUEST))
    assert len(loop.notes) == 1
    note = loop.notes[0]
    assert note.startswith(TITLE) and "band(49) -> 'fail'" in note and "band(50) -> 'pass'" in note
    assert "[Writing the tests] Runner: pytest" in note and "from bank.book import band" in note
    assert loop.verification.tests_pin_current
    assert loop._trace.events[0][0] == "test_evidence"


def test_a_feature_request_with_tests_gets_the_kit_only(tmp_path, monkeypatch):
    _local(monkeypatch)
    loop = _Loop(_project(tmp_path / "p"))
    assert asyncio.run(T.prepare(loop, "Add a strict mode to band() in bank/book.py and write tests for it."))
    assert loop.notes[0].startswith("[Writing the tests]") and TITLE not in loop.notes[0]
    assert not loop.verification.tests_pin_current


def test_prepare_never_raises_and_does_nothing_when_off(tmp_path, monkeypatch):
    loop = _Loop(_project(tmp_path / "p"), mode="off")
    assert not asyncio.run(T.prepare(loop, REQUEST)) and loop.notes == []

    async def broken(*_):
        raise RuntimeError("no sandbox")

    monkeypatch.setattr(T, "_observe", broken)
    loop = _Loop(_project(tmp_path / "q"))
    assert not asyncio.run(T.prepare(loop, REQUEST)) and loop.notes == []


def test_acceptance_reads_the_pinned_request_only_with_the_setting_on(tmp_path):
    loop = _Loop(tmp_path)
    assert acceptance.evidence_pins(loop, REQUEST)
    assert acceptance.evidence_pins(_Loop(tmp_path, mode="off"), REQUEST) == ""
    assert acceptance.evidence_pins(loop, "Add tests for once().") == ""
    assert acceptance.evidence_pins(object(), REQUEST) == ""                 # never raises


def test_a_failing_new_test_on_pinned_code_is_a_wrong_test_not_pending_acceptance():
    before = C.new_test_finding(["t::a"], "details", "step", sources_changed=False)
    assert before.kind == F.ACCEPTANCE_PENDING and "do not weaken" in before.details
    pinned = C.new_test_finding(["t::a"], "details", "step", sources_changed=False, pins_current=True)
    assert pinned.kind == F.NOT_YET_GREEN and not pinned.block
    assert F.PINS_CURRENT_ADVICE in pinned.details and "do not weaken" not in pinned.details
    final = C.new_test_finding(["t::a"], "details", "final", sources_changed=False, pins_current=True)
    assert final.block
    assert F.not_yet_green(["t::a"]).details.startswith("Your new tests still fail")       # the default advice


def test_a_request_for_tests_only_marks_the_verification_with_the_setting_off():
    """v2/13 and v2/14 read "implement until they pass, do not weaken the tests" on a code that must not change."""
    only = "Write a pytest suite for wallet/ledger.py. The tests must\npass on the current code. Do not change wallet/ledger.py."
    italian = "Scrivi una suite che ne fissi il\ncomportamento. I test devono passare con il codice attuale. Non modificare src/."
    feature = "Add a once() method to src/emitter.js. The tests must pass with the existing API. Do not change the tests."
    for text, pinned in ((only, True), (italian, True), (feature, False)):
        loop = SimpleNamespace(verification=SimpleNamespace(tests_pin_current=False))
        T.mark_pinned(loop, text)
        assert loop.verification.tests_pin_current is pinned, text
    T.mark_pinned(SimpleNamespace(verification=None), only)


def test_run_tests_keeps_node_values_with_the_setting_off(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "a.test.mjs").write_text("// test\n")
    output = TAP.format(root=tmp_path)
    for framework in ("node", "npm"):
        summary = _parsed_summary(framework, 1, output, tmp_path)
        assert summary is not None and summary.failed == 1 and "a: 2" in " ".join(map(str, summary.failures))
    assert _parsed_summary("pytest", 1, output, tmp_path) is None
