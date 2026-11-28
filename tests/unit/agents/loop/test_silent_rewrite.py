"""A rewrite note asks for the new answer alone: no apology, no word about the correction (live 2026-11-19, fd10ddf8)."""

import asyncio
from types import SimpleNamespace

from engine.agents.loop import final_rewrites
from engine.agents.loop.non_words import NOTE


def test_the_note_gets_the_silent_clause_once():
    note = NOTE.format(words='"pianimetria"')
    once = final_rewrites.silent(note)
    assert once.startswith(note.rstrip()) and once.endswith(final_rewrites.SILENT)
    assert final_rewrites.silent(once) == once
    assert "without apologising" in once and "never saw" in once


def test_withdrawn_adds_the_silent_note():
    notes = []
    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=False), add_note=notes.append,
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    done = asyncio.run(final_rewrites._withdrawn(loop, "m1", NOTE.format(words='"pianimetria"'), "_gate_noted", "x"))
    assert done and loop._gate_noted
    assert notes == [final_rewrites.silent(NOTE.format(words='"pianimetria"'))]
