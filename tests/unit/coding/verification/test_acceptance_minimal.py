"""
agent.acceptance_minimal (engine/coding/verification/acceptance.py; OFF by default until a GPU trial): ONE short test of
the main behaviour instead of every case of every requirement. Night trial 2026-12-20: qwen3.5:9b spent ~480 s of
generation on its own test files in the 10 tasks that were not test-writing tasks.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.coding.verification.acceptance import (ACCEPTANCE_NOTE, ACCEPTANCE_NOTE_MINIMAL, acceptance_first,
                                                   minimal_wanted)

NINE_B = SimpleNamespace(name="qwen3.5:9b", parameter_size="9.0B", size_bytes=6_900_000_000)
REQUEST = "Add to the Emitter in src/emitter.js once(event, fn) and off(event, fn), and add tests."


def loop_with(mode=None, tmp_path=None):
    agent = SimpleNamespace() if mode is None else SimpleNamespace(acceptance_minimal=mode)
    loop = SimpleNamespace(verification=SimpleNamespace(level="standard", root=tmp_path), requirements=["r"],
                           intent=None, notes=[], _ctx=SimpleNamespace(project_root=tmp_path, request_protected=()),
                           _trace=SimpleNamespace(event=lambda *a, **k: None), _config=SimpleNamespace(model=NINE_B),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))
    loop.add_note = loop.notes.append
    return loop


def test_off_by_default_the_full_note(tmp_path):
    (tmp_path / "test").mkdir()
    loop = loop_with(None, tmp_path)
    assert not minimal_wanted(loop)
    assert acceptance_first(loop, REQUEST)
    assert loop.notes[0] == ACCEPTANCE_NOTE.format(where="the test/ folder")


def test_on_or_auto_on_a_small_model_one_short_test(tmp_path):
    (tmp_path / "test").mkdir()
    for mode in ("on", "auto"):
        loop = loop_with(mode, tmp_path)
        assert minimal_wanted(loop)
        assert acceptance_first(loop, REQUEST)
        assert loop.notes[0] == ACCEPTANCE_NOTE_MINIMAL.format(where="the test/ folder")
        assert "ONE short test" in loop.notes[0] and "acceptance pending" in loop.notes[0]
