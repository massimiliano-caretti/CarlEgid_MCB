"""R25.7 shared meanings that evolve (engine/memory/label_meanings.py, memory.label_meanings, off by default)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.memory import correction_learner as cl
from engine.memory import label_meanings
from engine.memory import proposals as pr

DEFINED = [
    ("By 'light version' I mean no tests and no docs", ("light version", "no tests and no docs")),
    ("per «versione leggera» intendo senza test e senza documentazione",
     ("versione leggera", "senza test e senza documentazione")),
    ("per versione leggera intendo solo il codice minimo", ("versione leggera", "solo il codice minimo")),
    ("\"quick fix\" means a patch without refactoring", ("quick fix", "a patch without refactoring")),
    ("«versión ligera» significa sin pruebas ni documentación", ("versión ligera", "sin pruebas ni documentación")),
    ("« version légère » veut dire sans tests ni docs", ("version légère", "sans tests ni docs")),
    ("„leichte Version“ bedeutet ohne Tests und Doku", None),          # German low quotes: not a quote of ours
    ("\"leichte Version\" bedeutet ohne Tests und Doku", ("leichte Version", "ohne Tests und Doku")),
    ("«лёгкая версия» означает без тестов и документации", ("лёгкая версия", "без тестов и документации")),
    ("「軽量版」とはテストなしという意味です", ("軽量版", "テストなし")),
    ("“轻量版”是指没有测试的版本", ("轻量版", "没有测试的版本")),
]
NOT_DEFINED = ["I don't know what 'foo' means here", "what does 'light version' mean?",
               "'light version' means what exactly?", "this means we are done", "the word means a lot to me"]


@pytest.mark.parametrize("text,expected", DEFINED)
def test_a_definition_in_the_interface_languages(text, expected):
    found = label_meanings.definition(text)
    assert found == expected


@pytest.mark.parametrize("text", NOT_DEFINED)
def test_an_ordinary_sentence_or_a_question_is_no_definition(text):
    assert label_meanings.definition(text) is None


def _turn(services, text: str, root=None, label=""):
    learner = cl.CorrectionLearner(services)
    jobs = []

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation(user_id=None)
    services.conversations.add_message(conversation["id"], "user", text)
    services.conversations.add_message(conversation["id"], "assistant", "Ok.")
    async def post_turn():                       # as agents/chat/post_turn.py runs them
        if await label_meanings.propose(learner, conversation["id"], text, emit, None, root, label):
            return True
        return await learner.after_turn(conversation["id"], text, "Ok.", emit, None, None, root, label, jobs.append)

    return asyncio.run(post_turn()), jobs


def test_off_nothing_on_a_proposal_in_the_project_without_a_model_call_and_a_revision(services, tmp_path: Path):
    text = "per «versione leggera» intendo senza test e senza documentazione"
    assert _turn(services, text) == (False, []) and pr.proposal_store(services).list(None) == []    # off: as before
    services.settings.memory.label_meanings = True
    found, jobs = _turn(services, text, tmp_path, "garden")
    (proposal,) = pr.proposal_store(services).list(None)
    assert found and jobs == []                                                 # no background model call
    assert proposal["text"] == 'In the project garden, "versione leggera" means: senza test e senza documentazione.'
    _turn(services, "no, per «versione leggera» intendo senza test ma con la documentazione", tmp_path, "garden")
    texts = [item["text"] for item in pr.proposal_store(services).list(None)]
    assert 'In the project garden, "versione leggera" means: senza test ma con la documentazione.' in texts
    services.settings.memory.implicit_corrections = "off"                       # the person turned proposals off
    assert _turn(services, "by 'quick fix' I mean a patch only") == (False, [])
    services.settings.memory.implicit_corrections = "propose"
    found, jobs = _turn(services, "From now on, by 'quick fix' I mean a patch only")   # strong: the learner's rule
    for job in jobs:
        job.close()
    assert not any('"quick fix" means' in item["text"] for item in pr.proposal_store(services).list(None))
