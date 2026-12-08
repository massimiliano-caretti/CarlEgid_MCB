"""
Whose are the models Ollama holds (engine/llm/engines/ollama_owners.py), with a fake /api/ps and request tracker: a
model is CarlEgid's own only when CarlEgid's last request is the one its expires_at counts from (or the caller names
it); a model another program loaded or used afterwards, kept forever or not tracked is another program's; a model
leaving or wholly in RAM is neither waited for nor counted on the GPU.
"""

from __future__ import annotations

import asyncio

from engine.llm.engines.ollama_owners import Held, held, variants
from tests.support.ollama_owner_fakes import LoadedModels, iso


def look(ollama, mine=()):
    return asyncio.run(held(ollama, mine))


def test_carlegids_models_and_another_programs():
    ollama = LoadedModels()
    ollama.load("quill:q4")                                   # CarlEgid's request loaded it
    ollama.load("judge:7b", owner="other")                    # nobody in this CarlEgid asked for it
    ollama.load("shared:4b", owner="after")                   # another program used it after CarlEgid
    found = look(ollama)
    assert found.own == ["quill:q4"] and found.foreign == ["judge:7b", "shared:4b"]
    assert found.owns("quill:q4") and not found.owns("judge:7b")
    assert found.reason() == "another program's model judge:7b and 1 more is loaded on Ollama (CarlEgid never " \
                             "unloads it)"


def test_the_caller_names_its_own_and_a_leaving_model_is_nobodys():
    ollama = LoadedModels()
    ollama.load("quill:q4", owner="other")
    ollama.load("old:1b", owner="other")
    ollama.leaving("old:1b")
    found = look(ollama, mine={"quill:q4"})
    assert found.own == ["quill:q4"] and found.foreign == [] and found.reason() == ""


def test_another_programs_model_in_ram_is_not_on_the_gpu():
    ollama = LoadedModels()
    ollama.load("embed:small", owner="other", vram=False)
    assert look(ollama) == Held([], [])


def test_what_cannot_be_told_is_another_programs():
    ollama = LoadedModels()
    ollama.load("quill:q4")
    ollama._keep_alive = "-1"                                 # forever: the last use cannot be read back
    assert look(ollama).foreign == ["quill:q4"]
    ollama._keep_alive = "30m"
    ollama.ps["quill:q4"]["expires_at"] = iso(10 * 365 * 86400)   # kept forever by another program's request
    assert look(ollama).foreign == ["quill:q4"]
    del ollama.ps["quill:q4"]["expires_at"], ollama.ps["quill:q4"]["size_vram"]
    assert look(ollama).foreign == ["quill:q4"]
    ollama.warm = None
    ollama.ps["quill:q4"]["expires_at"] = iso(1800)
    assert look(ollama).foreign == ["quill:q4"]


def test_latest_is_the_same_model():
    ollama = LoadedModels()
    ollama.load("gemma3")
    ollama.ps["gemma3:latest"] = {**ollama.ps.pop("gemma3"), "name": "gemma3:latest", "model": "gemma3:latest"}
    found = look(ollama)
    assert found.own == ["gemma3:latest"] and found.owns("gemma3")
    assert variants("m") == {"m", "m:latest"} and variants("m:latest") == {"m", "m:latest"}
    assert variants("m:q4") == {"m:q4"} and variants("") == set()


def test_no_ollama_holds_nothing():
    assert look(None) == Held()
