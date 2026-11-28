"""engine/agents/loop/finish_notes.py and date_check.note_reasoning (real text of the bench m03 sessions)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import date_check, finish_notes
from engine.coding.analysis import reproduction
from engine.coding.analysis.ripple.model import FileChange


class Loop:
    def __init__(self, tmp_path, changes, **agent):
        self.notes, self.events = [], []
        self._edits_done = 1
        self._config = SimpleNamespace(coding=True)
        self._ctx = SimpleNamespace(project_root=tmp_path, conversation_id="c", delegation_depth=0)
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**agent)))
        self._trace = SimpleNamespace(event=lambda *a, **k: self.events.append(a))
        self.changes = changes

    def add_note(self, text):
        self.notes.append(text)


def wire(monkeypatch, loop):
    monkeypatch.setattr(finish_notes, "_changes", lambda _: (loop._ctx.project_root, loop.changes))


def test_sweep_note_fires_once(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("y = round(float(x))\nz = 1\n", encoding="utf-8")
    change = FileChange("a.py", "y = round(float(x))\nz = round(float(w))\n", "y = round(float(x))\nz = 1\n")
    loop = Loop(tmp_path, [change], same_pattern_sweep=True, finish_diff_note=False)
    wire(monkeypatch, loop)
    assert asyncio.run(finish_notes.turn_end(loop)) is True
    assert "a.py:1:" in loop.notes[0]
    assert asyncio.run(finish_notes.turn_end(loop)) is False and len(loop.notes) == 1


def test_diff_note_is_off_by_default_bounded_and_once(tmp_path, monkeypatch):
    before = "".join(f"line {i}\n" for i in range(400))
    change = FileChange("a.py", before, before.replace("line", "row"))
    loop = Loop(tmp_path, [change], same_pattern_sweep=False, finish_diff_note=False)
    wire(monkeypatch, loop)
    assert asyncio.run(finish_notes.turn_end(loop)) is False and not loop.notes
    loop._services.settings.agent.finish_diff_note = True
    assert asyncio.run(finish_notes.turn_end(loop)) is True
    assert "omitted" in loop.notes[0] and len(loop.notes[0]) < finish_notes.DIFF_CHARS + 200
    long = FileChange("a.py", "", "".join(f"{i} " * 40 + "\n" for i in range(50)))
    assert finish_notes.turn_diff([long]).endswith("... (diff cut)")
    assert asyncio.run(finish_notes.turn_end(loop)) is False


def test_no_edit_or_chat_turn_is_untouched(tmp_path, monkeypatch):
    loop = Loop(tmp_path, [], same_pattern_sweep=True, finish_diff_note=True)
    wire(monkeypatch, loop)
    loop._edits_done = 0
    assert asyncio.run(finish_notes.turn_end(loop)) is False
    loop._edits_done, loop._config.coding = 1, False
    assert asyncio.run(finish_notes.turn_end(loop)) is False


TRACE_TEXT = ("Let me trace what happens:\n\n1. March 1, 2024 is a Sunday (weekday() = 6)\n"
              "2. Adding 2 days gives March 3, 2024 (a Tuesday)\n3. March 3 is Saturday or Sunday?")


def test_wrong_weekday_in_a_coding_step_gets_the_truth_once(tmp_path):
    loop = Loop(tmp_path, [], check_stated_dates=True)
    turn = SimpleNamespace(content=TRACE_TEXT, thinking="")
    date_check.note_reasoning(loop, turn)
    date_check.note_reasoning(loop, turn)
    assert len(loop.notes) == 1
    assert "1 March 2024 is a Friday" in loop.notes[0] and "3 March 2024 is a Sunday" in loop.notes[0]


def test_right_or_yearless_weekdays_say_nothing(tmp_path):
    assert date_check.stated_hits("March 1, 2024 (a Friday), adding 2 days gives March 3, 2024 (a Sunday)") == []
    assert date_check.stated_hits("March 1 is a Sunday") == []
    assert date_check.stated_hits("Black Friday 2024 and Sunday 2023") == []
    loop = Loop(tmp_path, [], check_stated_dates=False)
    date_check.note_reasoning(loop, SimpleNamespace(content=TRACE_TEXT, thinking=""))
    loop._config.coding = False
    loop._services.settings.agent.check_stated_dates = True
    date_check.note_reasoning(loop, SimpleNamespace(content=TRACE_TEXT, thinking=""))
    assert loop.notes == []


def session(status):
    test = reproduction.ReproductionTest(symptom="x", suggested="tests/test_repro.py", status=status)
    return SimpleNamespace(protocol=SimpleNamespace(repro=test, fixed_files={"a.py"}))


def test_red_then_green_gate(tmp_path):
    on, off = Loop(tmp_path, [], repro_finish_gate=True), Loop(tmp_path, [], repro_finish_gate=False)
    assert reproduction.end_note(session(reproduction.WRITTEN), off) is None
    assert reproduction.end_note(session(reproduction.WRITTEN)) is None
    assert reproduction.end_note(session(reproduction.PASSING), on) is None
    assert reproduction.end_note(session(reproduction.UNCONFIRMED), on) is None
    for status in (reproduction.PENDING, reproduction.WRITTEN, reproduction.STILL_FAILING):
        state = session(status)
        assert "No red then green" in reproduction.end_note(state, on)
        assert reproduction.end_note(state, on) is None   # once
    assert "not run after the fix" in reproduction.end_note(session(reproduction.CONFIRMED), off)
