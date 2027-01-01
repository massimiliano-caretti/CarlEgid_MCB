"""router.conversation_model: a turn the fast model would take goes to the conversation model, unless it has images
or asks for the camera or the microphone (the fast model sees images)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace


def _prep(name="lfm2.5:8b", installed=True, attachments=()):
    from engine.agents.chat import preparation

    cls = next(c for c in vars(preparation).values() if isinstance(c, type) and hasattr(c, "_conversation_model"))
    prep = cls.__new__(cls)

    async def get(model):
        return object() if installed else None

    prep._services = SimpleNamespace(
        settings=SimpleNamespace(router=SimpleNamespace(conversation_model=name, fast_model="qwen3.5:4b")),
        models=SimpleNamespace(get=get),
        conversations=SimpleNamespace(list_messages=lambda cid: [{"role": "user", "attachments": list(attachments)}]))
    return prep


def _model(prep, text):
    return asyncio.run(prep._conversation_model(text, "c1"))


def test_a_personal_turn_goes_to_the_conversation_model():
    assert _model(_prep(), "che fai adesso?") == "lfm2.5:8b"


def test_the_fast_model_keeps_images_and_the_senses():
    assert _model(_prep(), "cosa vedi dalla telecamera?") == ""
    assert _model(_prep(attachments=[{"kind": "image"}]), "ti piace?") == ""


def test_off_or_not_installed_keeps_the_fast_model():
    assert _model(_prep(name=""), "ciao") == ""
    assert _model(_prep(installed=False), "ciao") == ""


def test_work_never_goes_to_the_conversation_model():
    assert _model(_prep(), "fix the bug in `parse()` of parser.py") == ""
