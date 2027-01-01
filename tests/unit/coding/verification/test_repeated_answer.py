"""A second "Done." with a test still red and nothing changed (engine/coding/verification/repeated_answer.py)."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from engine.coding.verification.loop_hooks import turn_end_gate
from engine.coding.verification.session import VerificationSession

CALC = "def add(a, b):\n    return a + b\n"


@pytest.fixture()
def make(tmp_path):
    sessions = []

    def build(level="standard"):
        root = tmp_path / "p"
        (root / "tests").mkdir(parents=True)
        (root / "calc.py").write_text(CALC)
        (root / "conftest.py").write_text("")
        (root / "tests/test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
        session = VerificationSession(root, level=level, python=sys.executable, work_dir=tmp_path / "work",
                                      light_baseline=True)
        sessions.append(session)
        loop = SimpleNamespace(verification=session, notes=[], _services=None, _ctx=None, tests_after_last_edit=False)
        loop.add_note = loop.notes.append
        return loop, session, root / "calc.py"

    yield build
    for session in sessions:
        session.cleanup()


async def edit(session, path, text):
    await session.before_edit([path])
    path.write_text(text)
    session.note_edit(path)


def test_the_same_answer_uses_the_round_that_is_left_then_ends(make):
    loop, session, path = make()

    async def go():
        await edit(session, path, CALC.replace("+", "*"))
        return [await turn_end_gate(loop) for _ in range(4)]

    assert asyncio.run(go()) == [True, True, False, False] and session.fix_rounds == 2
    assert "nothing changed since" in loop.notes[1] and "test_add" in loop.notes[1] and len(loop.notes) == 2


def test_a_correction_after_the_second_note_is_verified(make):
    loop, session, path = make()

    async def go():
        await edit(session, path, CALC.replace("+", "*"))
        gates = [await turn_end_gate(loop), await turn_end_gate(loop)]
        await edit(session, path, CALC)
        return gates + [await turn_end_gate(loop)]

    assert asyncio.run(go()) == [True, True, False]
    assert session.last_report.ok and session.evidence.summary()["tests_status"] == "passed"


def test_a_green_turn_is_not_asked_again(make):
    loop, session, path = make()

    async def go():
        await edit(session, path, CALC + "\nLIMIT = 1\n")
        return [await turn_end_gate(loop), await turn_end_gate(loop)]

    assert asyncio.run(go()) == [False, False] and loop.notes == []


def test_the_light_level_keeps_its_single_round(make):
    loop, session, path = make("light")

    async def go():
        await edit(session, path, CALC.replace("+", "*"))
        return [await turn_end_gate(loop), await turn_end_gate(loop)]

    assert asyncio.run(go()) == [True, False] and session.fix_rounds == 1


def test_no_second_round_without_the_time_for_it(make, monkeypatch):
    monkeypatch.setattr("engine.agents.strategy.fix_round_budget.fix_round_late", lambda loop: "too late")
    loop, session, path = make()

    async def go():
        await edit(session, path, CALC.replace("+", "*"))
        return [await turn_end_gate(loop), await turn_end_gate(loop)]

    assert asyncio.run(go()) == [True, False]
