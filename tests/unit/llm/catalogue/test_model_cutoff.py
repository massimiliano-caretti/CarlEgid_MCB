"""
The model's knowledge cutoff from its own /api/show metadata (engine/llm/catalogue/model_cutoff.py) and its place in
cutoff.model_cutoff: a settings prefix overrides it, a stated cutoff beats the settings default, the model file's
date lowers the default; the registry notes it from the /api/show answer it already reads (fake client, no network).
"""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from engine.coding.knowledge.cutoff import model_cutoff
from engine.llm.catalogue import model_cutoff as mc

LLAMA_TEMPLATE = ("<|start_header_id|>system<|end_header_id|>\n\nCutting Knowledge Date: December 2023\n\n"
                  "{{ .System }}<|eot_id|>")


@pytest.fixture(autouse=True)
def fresh():
    mc.clear()
    yield
    mc.clear()


def test_stated_cutoff_patterns():
    assert mc.stated_cutoff(LLAMA_TEMPLATE) == "2023-12"
    assert mc.stated_cutoff("Your knowledge cutoff is 2024-06.") == "2024-06"
    assert mc.stated_cutoff("You were trained on data up to Oct. 2023") == "2023-10"
    assert mc.stated_cutoff("Training cutoff: Sept 2024") == "2024-09"
    assert mc.stated_cutoff("Released in December 2023 under Apache 2.0") == ""      # a date alone is no cutoff
    assert mc.stated_cutoff("") == ""


def test_cutoff_from_show_sources_and_upper_bound():
    shown = {"system": "", "template": LLAMA_TEMPLATE, "license": "LLAMA 3.1 COMMUNITY LICENSE, July 23, 2024",
             "modified_at": "2025-02-10T08:00:00Z", "model_info": {"general.architecture": "llama"}}
    assert mc.cutoff_from_show(shown) == ("2023-12", "template", "2025-02")
    assert mc.cutoff_from_show({"model_info": {"general.date": "2024-03-01"}, "modified_at": "2025-01-01"}) == \
        ("", "", "2024-03")
    assert mc.cutoff_from_show({}) == ("", "", "")
    assert mc.cutoff_from_show({"model_info": {"general.description": "knowledge cutoff: 2024-11"}})[:2] == \
        ("2024-11", "model_info.general.description")


def test_model_cutoff_order():
    settings = {"default": "2024-06", "llama3.1": "2023-11"}
    mc.note_model_metadata("llama3.1:8b", {"template": LLAMA_TEMPLATE})
    assert model_cutoff(settings, "llama3.1:8b") == date(2023, 12, 1)            # the settings prefix overrides
    mc.note_model_metadata("llama3.2:3b", {"template": LLAMA_TEMPLATE})
    assert model_cutoff(settings, "llama3.2:3b") == date(2024, 1, 1)             # stated beats the default
    mc.note_model_metadata("old:7b", {"modified_at": "2023-03-04T00:00:00Z"})
    assert model_cutoff(settings, "old:7b") == date(2023, 4, 1)                  # the default lowered to the file date
    mc.note_model_metadata("new:7b", {"modified_at": "2026-01-04T00:00:00Z"})
    assert model_cutoff(settings, "new:7b") == date(2024, 7, 1)
    assert model_cutoff(settings, "unknown") == date(2024, 7, 1)
    mc.note_model_metadata("qwen3", {"template": "Knowledge cutoff: 2024-10"})
    assert model_cutoff({}, "qwen3:latest") == date(2024, 11, 1)                 # the :latest tag is the same model
    assert model_cutoff({}, "nothing") is None


def test_the_registry_notes_the_show_answer(tmp_path):
    from engine.llm.catalogue.model_registry import ModelRegistry

    class FakeClient:
        async def show_model(self, name):
            return {"template": LLAMA_TEMPLATE, "capabilities": ["completion"], "model_info": {}}

    registry = ModelRegistry.__new__(ModelRegistry)
    registry._client = FakeClient()
    registry._template_warned = set()
    asyncio.run(registry._describe_ollama_model({"name": "llama3.1:8b", "details": {"family": "llama"}}))
    assert mc.metadata_of("llama3.1:8b")[:2] == ("2023-12", "template")
