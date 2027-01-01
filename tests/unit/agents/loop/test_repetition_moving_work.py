"""A coding turn that edits and tests is not repeating itself, whatever its words say (loop/narration_repeats.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop.finish_rules import TestReruns as Reruns
from engine.agents.loop.narration_repeats import CODING_NOTE, REPETITION_NOTE, NarrationRepeats
from engine.agents.loop.progress import ProgressMixin

SAME = "Now let me run the tests again to verify that the change works as expected."


class Loop(ProgressMixin):
    def __init__(self, coding=True):
        self._config = SimpleNamespace(coding=coding)
        self.narration, self.test_reruns = NarrationRepeats(), Reruns()
        self._last_signature, self._seen_calls, self._step_progress = None, set(), False
        self._trace = SimpleNamespace(event=lambda *a, **k: None)
        self.notes, self.recent_errors, self.modified_files = [], [], coding

    def add_note(self, note):
        self.notes.append(note)

    def step(self, name, text=SAME, output="ok", ok=True, **arguments):
        result = SimpleNamespace(ok=ok, output=output, test_record=None, error_kind=None, edit_texts=None, changed_files=None)
        self.narration.observe_text(text)
        self._record_progress({"name": name, "arguments": arguments}, result)
        return asyncio.run(self._check_repetition())


def edit(number):
    return {"path": "a.py", "old_text": "x", "new_text": str(number)}


def test_edit_then_tests_with_the_same_words_never_ends_the_turn():
    loop = Loop()
    for number in range(6):
        assert not loop.step("edit_file", **edit(number))
        assert not loop.step("run_tests", output=f"{number} failed", ok=False)
    assert loop.notes == []


def test_tests_with_nothing_changed_are_still_a_repetition():
    loop = Loop()
    loop.step("edit_file", **edit(1))
    loop.step("run_tests")
    loop.step("run_python", code="print(1)")                    # a command that changed nothing gives no new life to them
    assert loop.notes == [CODING_NOTE]
    assert loop.step("run_tests")


def test_the_same_edit_made_again_is_no_progress():
    loop = Loop()
    assert not loop.step("edit_file", **edit(1))
    assert not loop.step("edit_file", **edit(1))
    assert loop.step("edit_file", **edit(1))


def test_a_failed_edit_is_no_progress_and_work_takes_the_warning_back():
    loop = Loop()
    loop.step("edit_file", ok=False, output="not found", **edit(1))
    loop.step("edit_file", ok=False, output="not found", **edit(2))
    assert loop.notes == [CODING_NOTE] and loop.narration.warned
    assert not loop.step("edit_file", **edit(3))
    assert not loop.step("read_file", path="b.py")              # warned again, not ended
    assert len(loop.notes) == 2
    assert loop.step("read_file", path="c.py")


def test_outside_coding_nothing_changes():
    loop = Loop(coding=False)
    loop.step("write_file", path="a", content="1")
    loop.step("write_file", path="b", content="2")
    assert loop.notes == [REPETITION_NOTE]
    assert loop.step("write_file", path="c", content="3")
