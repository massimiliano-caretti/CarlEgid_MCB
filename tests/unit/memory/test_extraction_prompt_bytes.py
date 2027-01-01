"""The extraction prompt at the versioned defaults, byte for byte: a change of settings or code around it must never
change what the model reads by accident. The digest was taken on the code of before the retired settings went; whoever
changes the prompt on purpose measures it and takes the new digest."""

from __future__ import annotations

import hashlib

from tests.unit.memory.test_self_statements import consolidate

DEFAULT_PROMPT_SHA256 = "7b6b5b546d8ae52e254c997e05682ab440fff5889b9db308d60bbf19d5415902"


def test_the_default_extraction_prompt_is_byte_identical(services, isolated_settings, monkeypatch):
    from engine.memory import memory_extractor

    monkeypatch.setattr(memory_extractor, "today_line", lambda day: "TODAY")
    monkeypatch.setattr(memory_extractor, "calendar", lambda day: "CALENDAR")
    _, prompts = consolidate(services, [], user="USER WORDS", reply="ASSISTANT WORDS", settings=isolated_settings.memory)
    assert len(prompts) == 1
    assert hashlib.sha256(prompts[0].encode("utf-8")).hexdigest() == DEFAULT_PROMPT_SHA256
