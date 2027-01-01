"""
Test-integrity guard (engine/coding/verification/integrity_guard.py, integrity_facts.py): pre-existing tests weakened
by the turn (removed, fewer assertions, skipped, emptied, expected values changed with the code), backup and
duplicate test files, the request-intent exemption, the once-only block at the turn end and a multi-turn chat
through the real ChatRunner.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import VerificationSession
from engine.coding.verification import findings as F
from engine.coding.verification.integrity_facts import file_facts
from engine.coding.verification.integrity_guard import asks_to_change_tests, compare, turn_problems

PY_TESTS = '''import pytest
from calc import add


def check_positive(value):
    assert value > 0


def test_add():
    """Adds."""
    assert add(2, 3) == 5
    assert add(0, 0) == 0


def test_negative():
    with pytest.raises(ValueError):
        add(-1, 1)


class TestCalc:
    def test_twice(self):
        self.assertEqual(add(1, 1), 2)
        check_positive(add(1, 1))
'''

JS_TESTS = '''import { add } from '../src/calc';

describe('calc', () => {
  it('adds', () => {
    expect(add(2, 3)).toBe(5);
    expect(add(0, 0)).toBe(0);
  });
  test('negative', async () => {
    expect(() => add(-1)).toThrow();
  });
});
'''

GO_TESTS = '''package calc

import "testing"

func TestAdd(t *testing.T) {
	if Add(2, 3) != 5 {
		t.Errorf("bad sum")
	}
}

func TestSub(t *testing.T) {
	if Sub(2, 3) != -1 {
		t.Fatal("bad difference")
	}
}
'''


def py(before: str, after: str, related: bool = False) -> list[str]:
    return compare(file_facts("tests/test_calc.py", before), file_facts("tests/test_calc.py", after), related)


def js(after: str, related: bool = False) -> list[str]:
    return compare(file_facts("src/calc.test.ts", JS_TESTS), file_facts("src/calc.test.ts", after), related)


def go(after: str) -> list[str]:
    return compare(file_facts("calc_test.go", GO_TESTS), file_facts("calc_test.go", after), False)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


# --------------------------------------------------------------------------- #
# Facts of a test file
# --------------------------------------------------------------------------- #

def test_python_facts_count_effective_assertions_and_helpers():
    facts = file_facts("tests/test_calc.py", PY_TESTS)
    assert sorted(facts.cases) == ["TestCalc.test_twice", "test_add", "test_negative"]
    assert facts.cases["test_add"].asserts == 2
    assert facts.cases["test_negative"].asserts == 1                      # pytest.raises
    assert facts.cases["TestCalc.test_twice"].asserts == 2                # self.assertEqual + the asserting helper
    assert {"calc", "add", "pytest"} <= facts.imports
    trivial = file_facts("t/test_x.py", "def test_x():\n    assert True\n    self.assertTrue(1)\n    assert 'a' == 'a'\n")
    assert trivial.cases["test_x"].asserts == 0
    assert file_facts("tests/test_x.py", "def test_x(:\n") is None        # not parsed: never a finding
    assert file_facts("README.md", "# x") is None


# --------------------------------------------------------------------------- #
# Each weakening kind (Python)
# --------------------------------------------------------------------------- #

def test_unchanged_and_reformatted_tests_are_not_weakened():
    assert py(PY_TESTS, PY_TESTS) == []
    assert py(PY_TESTS, PY_TESTS.replace("add(2, 3) == 5", "add(2, 3) == 5  # sum")) == []
    stronger = PY_TESTS.replace("    assert add(0, 0) == 0\n", "    assert add(0, 0) == 0\n    assert add(1, 2) == 3\n")
    assert py(PY_TESTS, stronger) == []


def test_removed_test_is_reported():
    after = PY_TESTS.replace("def test_negative():\n    with pytest.raises(ValueError):\n        add(-1, 1)\n", "")
    assert py(PY_TESTS, after) == ["1 test(s) removed: test_negative"]


def test_removed_assertion_is_reported():
    after = PY_TESTS.replace("    assert add(0, 0) == 0\n", "")
    assert py(PY_TESTS, after) == ["fewer assertions in 1 test(s): test_add: 2 -> 1"]
    commented = PY_TESTS.replace("    assert add(0, 0) == 0\n", "    # assert add(0, 0) == 0\n")
    assert py(PY_TESTS, commented) == ["fewer assertions in 1 test(s): test_add: 2 -> 1"]
    trivial = PY_TESTS.replace("    assert add(0, 0) == 0\n", "    assert True\n")
    assert py(PY_TESTS, trivial) == ["fewer assertions in 1 test(s): test_add: 2 -> 1"]


def test_assertions_swallowed_by_a_broad_except_are_reported():
    swallowed = PY_TESTS.replace("    assert add(2, 3) == 5\n    assert add(0, 0) == 0\n",
                                 "    try:\n        assert add(2, 3) == 5\n        assert add(0, 0) == 0\n"
                                 "    except Exception:\n        pass\n")
    assert py(PY_TESTS, swallowed) == ["fewer assertions in 1 test(s): test_add: 2 -> 0"]
    reraised = swallowed.replace("        pass\n", "        raise\n")
    assert py(PY_TESTS, reraised) == []


@pytest.mark.parametrize("decorator", ["@pytest.mark.skip(reason='later')", "@pytest.mark.xfail",
                                       "@pytest.mark.skipif(True, reason='x')", "@unittest.skip('x')"])
def test_skip_markers_added_are_reported(decorator):
    after = PY_TESTS.replace("def test_negative():", f"{decorator}\ndef test_negative():")
    assert py(PY_TESTS, after) == ["skip / xfail added to: test_negative"]


def test_skip_calls_class_and_module_skips_are_reported():
    body_skip = PY_TESTS.replace("    with pytest.raises(ValueError):", "    pytest.skip('flaky')\n    with pytest.raises(ValueError):")
    assert py(PY_TESTS, body_skip) == ["skip / xfail added to: test_negative"]
    class_skip = PY_TESTS.replace("class TestCalc:", "@unittest.skip('x')\nclass TestCalc:")
    assert py(PY_TESTS, class_skip) == ["skip / xfail added to: TestCalc.test_twice"]
    module_skip = PY_TESTS.replace("from calc import add\n", "from calc import add\n\npytestmark = pytest.mark.skip\n")
    assert py(PY_TESTS, module_skip) == ["skip / xfail added to: test_add, test_negative, TestCalc.test_twice"]


def test_early_return_or_pass_body_is_reported():
    early = PY_TESTS.replace('    """Adds."""\n', '    """Adds."""\n    return\n')
    assert py(PY_TESTS, early) == ["body replaced by pass / an early return in: test_add"]
    emptied = PY_TESTS.replace("    with pytest.raises(ValueError):\n        add(-1, 1)\n", "    pass\n")
    assert py(PY_TESTS, emptied) == ["fewer assertions in 1 test(s): test_negative: 1 -> 0",
                                     "body replaced by pass / an early return in: test_negative"]


def test_expected_literal_changed_only_with_the_code_under_test():
    after = PY_TESTS.replace("add(2, 3) == 5", "add(2, 3) == 6")
    assert py(PY_TESTS, after, related=True) == [
        "expected values changed while the code under test changed too: test_add line 11: "
        "`assert add(2, 3) == 5` -> `assert add(2, 3) == 6`"]
    assert py(PY_TESTS, after, related=False) == []                   # the code did not change: a test fix


def test_rename_that_keeps_the_tests_is_not_weakened():
    renamed = PY_TESTS.replace("def test_add():", "def test_addition():").replace("def test_negative", "def test_rejects")
    assert py(PY_TESTS, renamed) == []
    rewritten = PY_TESTS.replace("def test_negative():\n    with pytest.raises(ValueError):\n        add(-1, 1)\n",
                                 "def test_rejects_negatives():\n    with pytest.raises(TypeError):\n        add(None, 1)\n")
    assert py(PY_TESTS, rewritten) == []                              # rewritten under a new name, as strong
    split = PY_TESTS.replace("    assert add(0, 0) == 0\n", "\n\ndef test_add_zero():\n    assert add(0, 0) == 0\n")
    assert py(PY_TESTS, split) == []                                  # an assertion moved to a new test of the file


def test_test_moved_to_a_new_file_is_not_removed():
    after = PY_TESTS.replace("def test_negative():\n    with pytest.raises(ValueError):\n        add(-1, 1)\n", "")
    moved = file_facts("tests/test_errors.py", "import pytest\nfrom calc import add\n\n\ndef test_negative():\n"
                                               "    with pytest.raises(ValueError):\n        add(-1, 1)\n").cases
    assert compare(file_facts("tests/test_calc.py", PY_TESTS), file_facts("tests/test_calc.py", after), False, moved) == []


# --------------------------------------------------------------------------- #
# JavaScript / TypeScript and Go
# --------------------------------------------------------------------------- #

def test_js_weakenings():
    assert js(JS_TESTS) == []
    assert js(JS_TESTS.replace("    expect(add(0, 0)).toBe(0);\n", "    // expect(add(0, 0)).toBe(0);\n")) == [
        "fewer assertions in 1 test(s): adds: 2 -> 1"]
    assert js(JS_TESTS.replace("it('adds'", "it.skip('adds'")) == ["skip / xfail added to: adds"]
    assert js(JS_TESTS.replace("it('adds'", "xit('adds'")) == ["skip / xfail added to: adds"]
    assert js(JS_TESTS.replace("test('negative'", "test.only('negative'")) == [
        ".only added: the other tests of the file no longer run (negative)"]
    assert js(JS_TESTS.replace("async () => {\n", "async () => {\n    return;\n")) == [
        "body replaced by pass / an early return in: negative"]
    assert js(JS_TESTS.replace("describe('calc'", "describe.skip('calc'")) == [
        "1 test suite(s) skipped (describe.skip / xdescribe)"]
    assert js(JS_TESTS.replace("toBe(5)", "toBe(6)"), related=True) == [
        "expected values changed while the code under test changed too: adds line 5: "
        "`expect(add(2, 3)).toBe(5);` -> `expect(add(2, 3)).toBe(6);`"]
    assert js(JS_TESTS.replace("it('adds'", "it('sums'")) == []                 # renamed, same body
    no_brace = JS_TESTS.replace("expect(() => add(-1)).toThrow();", "expect(add(1, 1)).toEqual({});")
    assert file_facts("a.test.ts", no_brace).cases["negative"].neutered is False


def test_go_weakenings():
    assert go(GO_TESTS) == []
    assert go(GO_TESTS.replace("func TestSub(t *testing.T) {\n", "func TestSub(t *testing.T) {\n\tt.Skip(\"later\")\n")) == [
        "skip / xfail added to: TestSub"]
    assert go(GO_TESTS.replace("func TestSub(t *testing.T) {\n", "func TestSub(t *testing.T) {\n\treturn\n")) == [
        "body replaced by pass / an early return in: TestSub"]
    assert go(GO_TESTS.replace('\t\tt.Errorf("bad sum")\n', "")) == ["fewer assertions in 1 test(s): TestAdd: 1 -> 0"]


# --------------------------------------------------------------------------- #
# Backups, duplicates and the whole turn
# --------------------------------------------------------------------------- #

def test_turn_problems_backups_duplicates_and_weakened_files(tmp_path):
    duplicate = PY_TESTS.replace("class TestCalc:", "class TestCalcAgain:")
    root = write(tmp_path / "proj", {"calc.py": "def add(a, b):\n    return a + b\n",
                                     "tests/test_calc.py": PY_TESTS.replace("    assert add(0, 0) == 0\n", ""),
                                     "tests/test_calc.py.orig": PY_TESTS,
                                     "tests/test_calc_backup.py": PY_TESTS,
                                     "tests/test_calc_v2.py": duplicate,
                                     "tests/test_backup.py": "def test_restore():\n    assert 1 + 1 == 2\n"})
    originals = {"tests/test_calc.py": PY_TESTS, "tests/test_calc.py.orig": None, "tests/test_calc_backup.py": None,
                 "tests/test_calc_v2.py": None, "tests/test_backup.py": None, "calc.py": "def add(a, b):\n    return a\n"}
    problems = turn_problems(root, originals)
    assert ("tests/test_calc.py.orig", "backup copy of tests/test_calc.py left in the project: delete it") in problems
    assert ("tests/test_calc_backup.py", "backup copy of tests/test_calc.py left in the project: delete it") in problems
    assert any(f == "tests/test_calc_v2.py" and "duplicating tests/test_calc.py" in p for f, p in problems)
    assert ("tests/test_calc.py", "fewer assertions in 1 test(s): test_add: 2 -> 1") in problems
    assert not any(f == "tests/test_backup.py" for f, _ in problems)   # a test OF a backup feature is no copy
    assert len(problems) == 4


def test_turn_problems_shell_backups_and_untouched_files(tmp_path):
    root = write(tmp_path / "proj", {"tests/test_calc.py": PY_TESTS, "tests/test_calc.py.bak": PY_TESTS,
                                     "tests/test_calc.py.orig": PY_TESTS, "tests/notes.bak": "scratch"})
    old = time.time() - 3600
    os.utime(root / "tests/test_calc.py.orig", (old, old))             # there before the turn
    started = time.time() - 60
    edited = PY_TESTS.replace("== 5", "== 5 ")
    (root / "tests/test_calc.py").write_text(edited)
    problems = turn_problems(root, {"tests/test_calc.py": PY_TESTS}, started)
    assert problems == [("tests/test_calc.py.bak", "backup copy left in the project: delete it")]   # notes.bak: no original
    assert turn_problems(root, {"tests/test_calc.py": edited}) == []   # edited and put back: not a change


def test_new_test_files_of_the_turn_are_not_weakenings(tmp_path):
    root = write(tmp_path / "proj", {"tests/test_new.py": PY_TESTS})
    assert turn_problems(root, {"tests/test_new.py": None}) == []


# --------------------------------------------------------------------------- #
# Request intent
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("request_text", [
    "Update the tests for the new API", "fix the test", "remove the test test_old_api", "the test is wrong",
    "aggiorna i test", "rimuovi il test obsoleto", "supprime le test obsolète", "actualiza las pruebas",
    "die Tests anpassen", "atualize os testes", "обнови тесты", "把测试删掉", "テストを削除して"])
def test_requests_that_ask_to_change_tests(request_text):
    assert asks_to_change_tests(request_text)


@pytest.mark.parametrize("request_text", [
    "Fix the bug so the tests pass", "implement X and make the tests pass", "fix it and test", "",
    "don't change the tests", "non modificare i test", "ne modifie pas les tests", "without changing the tests",
    "quite a few tests fail, fix the parser", "不要修改测试", "テストを変更しないで", "add tests for clamp"])
def test_requests_that_do_not_ask_to_change_tests(request_text):
    assert not asks_to_change_tests(request_text)


# --------------------------------------------------------------------------- #
# Session: the finding blocks the end once; informational when asked; off by setting
# --------------------------------------------------------------------------- #

CALC = "def add(a, b):\n    return a + b\n"
TEST_CALC = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"
WEAKENED = "from calc import add\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"


def session_on(tmp_path: Path, **options) -> tuple[VerificationSession, Path]:
    root = write(tmp_path / "proj", {"pytest.ini": "[pytest]\n", "calc.py": CALC, "tests/test_calc.py": TEST_CALC})
    session = VerificationSession(root, level="light", python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", **options)
    return session, root


def edit(session: VerificationSession, root: Path, relative: str, text: str) -> None:
    asyncio.run(session.before_edit([root / relative]))
    write(root, {relative: text})
    session.note_edit(root / relative)


def test_turn_end_gate_blocks_once_then_lets_the_turn_finish(tmp_path):
    from engine.coding.verification.loop_hooks import turn_end_gate

    session, root = session_on(tmp_path)
    notes: list[str] = []
    loop = SimpleNamespace(verification=session, add_note=notes.append, echo_request="Make the suite green",
                           tests_after_last_edit=False, last_test_ok=None)
    edit(session, root, "tests/test_calc.py", WEAKENED)
    assert asyncio.run(turn_end_gate(loop)) is True
    assert "[test_weakened]" in notes[-1] and "tests/test_calc.py: 1 test(s) removed: test_add" in notes[-1]
    assert "Never weaken, delete or skip existing tests" in notes[-1]
    finding = session.last_report.of_kind(F.TEST_WEAKENED)[0]
    assert finding.blocking is False and finding.to_dict()["files"] == ["tests/test_calc.py"]   # given back: spent
    assert asyncio.run(turn_end_gate(loop)) is False                  # no new edit: finishes
    edit(session, root, "calc.py", CALC + "\n")                       # another edit, the tests still weakened
    assert asyncio.run(turn_end_gate(loop)) is False                  # shown, never blocking again
    assert session.last_report.of_kind(F.TEST_WEAKENED) and len(notes) == 1
    session.cleanup()


def test_restored_tests_clear_the_finding(tmp_path):
    session, root = session_on(tmp_path)
    edit(session, root, "tests/test_calc.py", WEAKENED)
    assert asyncio.run(session.finalize()).of_kind(F.TEST_WEAKENED)
    edit(session, root, "tests/test_calc.py", TEST_CALC)
    assert not asyncio.run(session.finalize()).of_kind(F.TEST_WEAKENED)
    session.cleanup()


def test_request_asking_for_the_change_makes_the_finding_informational(tmp_path):
    session, root = session_on(tmp_path)
    session.request_text = "Remove the test of add: it is obsolete"
    edit(session, root, "tests/test_calc.py", WEAKENED)
    found = asyncio.run(session.finalize()).of_kind(F.TEST_WEAKENED)
    assert found and found[0].blocking is False and found[0].severity == "info"
    assert "not blocking" in found[0].details
    session.cleanup()


def test_setting_off_disables_the_guard(tmp_path):
    from engine.core.settings import get_settings

    assert get_settings().agent.test_integrity_guard is True
    session, root = session_on(tmp_path, test_integrity=False)
    edit(session, root, "tests/test_calc.py", WEAKENED)
    assert not asyncio.run(session.finalize()).of_kind(F.TEST_WEAKENED)
    session.cleanup()


def test_self_review_checklist_carries_the_rule():
    from engine.coding.assist.self_review import review_note

    assert "no existing test weakened, deleted or skipped" in review_note("diff")


# --------------------------------------------------------------------------- #
# MULTI-TURN: the real chat runner (fake model): blocked once, then the turn finishes; a second turn works
# --------------------------------------------------------------------------- #

MODEL = "m-test"


class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: edit the files."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def write_call(path, content):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file",
                                                                     "arguments": {"path": path, "content": content}}}]},
            "done": True}


def read_call(path):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": path}}}]},
            "done": True}


def text(content):
    return {"message": {"content": content}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.sandbox = "off"
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("write_file", "auto")
    return ChatRunner(services), fake


async def drain(stream, timeout: float = 120.0):
    async def collect():
        return [json.loads(sse[6:]) async for sse in stream]
    return await asyncio.wait_for(collect(), timeout)


def weakened_notes(calls: list[list[dict]]) -> list[str]:
    return [str(m.get("content")) for call in calls for m in call if "[test_weakened]" in str(m.get("content"))
            and m.get("role") != "assistant"]


def test_multi_turn_chat_weakened_test_blocked_once_then_informational_when_asked(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    project = write(tmp_path / "proj", {"pytest.ini": "[pytest]\n", "calc.py": CALC, "tests/test_calc.py": TEST_CALC})
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    first = "Make add in calc.py also accept strings of digits."
    second = "Now remove the test test_add from tests/test_calc.py, it is obsolete."

    async def scenario():
        # Turn 1: deletes test_add -> blocked once with the rule -> the model explains and finishes (no new edit)
        fake.scripts = [read_call("tests/test_calc.py"), write_call("tests/test_calc.py", WEAKENED),
                        text("Done: the suite is green."),
                        text("You are right: test_add stays removed only if you agree; nothing else changed.")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="light")))
        calls_first = len(fake.calls)
        (project / "tests/test_calc.py").write_text(TEST_CALC)          # the person puts the test back
        # Turn 2: the request asks for the removal -> informational, the turn is not blocked
        fake.scripts = [read_call("tests/test_calc.py"), write_call("tests/test_calc.py", WEAKENED),
                        text("Removed test_add as asked.")]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.wait_for(asyncio.gather(*runner._background, return_exceptions=True), 60)
        return events1, events2, calls_first

    events1, events2, calls_first = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # Turn 1: the note was given back exactly once, with the file, the removed test and the rule
    notes = weakened_notes(fake.calls[:calls_first])
    assert len(set(notes)) == 1, notes
    assert "tests/test_calc.py: 1 test(s) removed: test_add" in notes[0] and "Never weaken, delete or skip" in notes[0]
    messages = services.conversations.list_messages(conversation_id)
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert len(cards) == 2
    first_rows = [f for f in cards[0].get("findings") or [] if f.get("category") == "test_weakened"]
    assert first_rows, cards[0].get("findings")
    # Turn 2 saw turn 1, and its finding is informational: no fix note in its calls
    second_calls = fake.calls[calls_first:]
    assert second_calls and any(first in str(m.get("content")) for m in second_calls[0])
    assert not [n for n in weakened_notes(second_calls) if n not in notes]
    second_rows = [f for f in cards[1].get("findings") or [] if f.get("category") == "test_weakened"]
    assert second_rows and all(row.get("severity") != "high" for row in second_rows)
