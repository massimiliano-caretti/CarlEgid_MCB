"""A rewrite note carries the withdrawn answer (agent.rewrite_keeps_draft): live 2026-11-18, a non-word note reached
the model with no answer to rewrite, and it answered the note instead of the person's question about a defect model."""

import asyncio
from types import SimpleNamespace

from engine.agents.loop import final_rewrites
from engine.agents.loop.non_words import NOTE

DRAFT = "Stai verificando il modello sui pannelli solari: concentrandti sui falsi negativi è la cosa giusta."


def _loop(notes, keeps=None):
    agent = SimpleNamespace() if keeps is None else SimpleNamespace(rewrite_keeps_draft=keeps)
    return SimpleNamespace(_config=SimpleNamespace(stream_to_user=False), add_note=notes.append, _reviewed_text=DRAFT,
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _trace=SimpleNamespace(event=lambda *a, **k: None))


def test_the_note_shows_the_withdrawn_answer_before_the_silent_clause():
    notes = []
    asyncio.run(final_rewrites._withdrawn(_loop(notes), "m1", NOTE.format(words='"concentrandti"'), "_gate_noted", "x"))
    note = notes[0]
    assert DRAFT in note and note.endswith(final_rewrites.SILENT)
    assert note.index("concentrandti\"") < note.index(DRAFT) < note.index(final_rewrites.SILENT)


def test_off_the_note_is_as_before():
    notes = []
    asyncio.run(final_rewrites._withdrawn(_loop(notes, keeps=False), "m1", NOTE.format(words='"x"'), "_gate_noted", "x"))
    assert notes == [final_rewrites.silent(NOTE.format(words='"x"'))] and DRAFT not in notes[0]


def test_a_long_draft_is_clipped_and_the_note_is_built_once():
    long = "parola " * 1000
    note = final_rewrites.silent("[System note] x.", long)
    assert len(note) < final_rewrites.DRAFT_CHARS + 600 and " ..." in note
    assert final_rewrites.silent(note, long) == note
